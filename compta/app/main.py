"""API FastAPI + interface web (PWA) servie en statique."""
import uuid
import os
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware

from . import version, health, shipping, profit, products, treasury, bank, config, db, fiscal, jobs, receipts, reports, security, shopify, shopify_csv, push, stock, export

STATIC = config.BASE_DIR / "app" / "static"
MAX_BANK = 10 * 1024 * 1024
MAX_PDF = 20 * 1024 * 1024
KINDS = {"recette", "depense", "payout", "ignore", "settlement"}


@asynccontextmanager
async def lifespan(app):
    db.init()
    sch = jobs.start() if os.environ.get("NO_SCHEDULER") != "1" else None
    yield
    if sch:
        sch.shutdown(wait=False)


class Headers(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        else:  # pages et scripts : toujours revalider, pour que la web app installée reçoive chaque mise à jour
            resp.headers["Cache-Control"] = "no-cache"
        return resp


app = FastAPI(title="Compta ZenAquatique", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(Headers)
Auth = Depends(security.current_user)


def D(row):
    return dict(row) if row else None


# ---------- Auth ----------
class LoginIn(BaseModel):
    email: str
    password: str
    code: str


@app.post("/api/login")
def login(body: LoginIn, response: Response):
    token = security.login(body.email, body.password, body.code)
    response.set_cookie(security.COOKIE, token, max_age=security.SESSION_TTL, httponly=True,
                        secure=config.COOKIE_SECURE, samesite="strict")
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(security.COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(uid: int = Auth):
    with db.db() as con:
        u = con.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()
    return {"email": u["email"], "company": config.COMPANY_NAME, "version": version.VERSION,
            "shopify_configured": shopify.configured(),
            "gemini_configured": bool(config.GEMINI_API_KEY)}


# ---------- Tableau de bord ----------
@app.get("/api/dashboard")
def dashboard(year: int | None = None, uid: int = Auth):
    t = date.today()
    year = year or t.year
    with db.db() as con:
        return {"month": fiscal.month_summary(con, t.year, t.month),
                "year": fiscal.year_summary(con, year), "year_num": year,
                "alerts": fiscal.alerts(con, t),
                "today": t.isoformat(),
                "categories": receipts.CATEGORIES}


@app.get("/api/month")
def month_detail(ym: str, uid: int = Auth):
    import re
    if not re.fullmatch(r"\d{4}-\d{2}", ym):
        raise HTTPException(400, "Mois invalide")
    y, m = int(ym[:4]), int(ym[5:])
    a, b = fiscal.month_range(y, m)
    with db.db() as con:
        s = fiscal.month_summary(con, y, m)
        s["missing_receipts"] = len(fiscal.missing_receipts(con, a, b))
        s["urssaf_due_date"] = fiscal.urssaf_due_date(y, m, fiscal.get_settings(con)["urssaf_frequency"]).isoformat()
        s["declared"] = bool(con.execute("SELECT 1 FROM settings WHERE key=?", (f"declared:{ym}",)).fetchone())
        s["report_id"] = (con.execute("SELECT id FROM reports WHERE kind='mensuel' AND period=? ORDER BY id DESC", (ym,)).fetchone() or [None])[0]
        return s


@app.get("/api/month/category")
def month_category(ym: str, category: str, uid: int = Auth):
    """Détail d'une catégorie de dépenses d'un mois : chaque dépense individuelle."""
    import re
    if not re.fullmatch(r"\d{4}-\d{2}", ym):
        raise HTTPException(400, "Mois invalide")
    a, b = fiscal.month_range(int(ym[:4]), int(ym[5:]))
    a, b = a.isoformat(), b.isoformat()
    with db.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT id,date,label,account,kind,-amount_cents AS cents FROM transactions WHERE category=? AND date>=? AND date<? "
            "AND (kind='depense' OR (kind='settlement' AND amount_cents<0)) ORDER BY ABS(amount_cents) DESC", (category, a, b))]
        if category in ("Frais de paiement Shopify", "Litiges et ajustements Shopify"):
            col, lab = (("fees_cents", "Frais Shopify Payments - versement du ") if category.startswith("Frais")
                        else ("-adjustments_cents", "Ajustement / litige Shopify - versement du "))
            for r in con.execute(f"SELECT date,{col} AS c FROM shopify_fees WHERE date>=? AND date<? AND {col}<>0 ORDER BY date", (a, b)):
                rows.append({"id": None, "date": r["date"], "label": lab + r["date"], "account": "Shopify Payments", "kind": "shopify", "cents": r["c"]})
        return {"category": category, "rows": rows, "total": sum(r["cents"] for r in rows)}


class DeclaredAmount(BaseModel):
    month: str
    euros: float | None = None   # None = effacer (retour au calcul)


@app.put("/api/urssaf/declared")
def urssaf_declared(body: DeclaredAmount, uid: int = Auth):
    import re
    if not re.fullmatch(r"\d{4}-\d{2}", body.month):
        raise HTTPException(400, "Mois invalide")
    with db.db() as con:
        if body.euros is None:
            con.execute("DELETE FROM urssaf_declared WHERE month=?", (body.month,))
        else:
            con.execute("INSERT OR REPLACE INTO urssaf_declared(month,total_cents) VALUES(?,?)", (body.month, round(body.euros * 100)))
    return {"ok": True}


@app.get("/api/treasury")
def treasury_view(ym: str | None = None, uid: int = Auth):
    import re
    t = date.today()
    ym = ym or f"{t.year}-{t.month:02d}"
    if not re.fullmatch(r"\d{4}-\d{2}", ym):
        raise HTTPException(400, "Mois invalide")
    with db.db() as con:
        return treasury.month_budget(con, int(ym[:4]), int(ym[5:]), t)


class Planned(BaseModel):
    label: str
    euros: float
    order_date: str
    debit_date: str | None = None
    category: str = "Achats de marchandises"


@app.post("/api/planned")
def planned_add(body: Planned, uid: int = Auth):
    import re
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", body.order_date) or body.euros <= 0 or not body.label.strip():
        raise HTTPException(400, "Libellé, montant positif et date (AAAA-MM-JJ) requis")
    with db.db() as con:
        con.execute("INSERT INTO planned_expenses(label,amount_cents,order_date,debit_date,category) VALUES(?,?,?,?,?)",
                    (body.label.strip()[:120], round(body.euros * 100), body.order_date, body.debit_date or None, body.category))
    return {"ok": True}


@app.delete("/api/planned/{pid}")
def planned_delete(pid: int, uid: int = Auth):
    with db.db() as con:
        con.execute("DELETE FROM planned_expenses WHERE id=?", (pid,))
    return {"ok": True}


@app.get("/api/urssaf")
def urssaf_status(year: int | None = None, uid: int = Auth):
    with db.db() as con:
        return fiscal.urssaf_tracking(con, year or date.today().year)


class Declare(BaseModel):
    key: str
    done: bool = True


@app.post("/api/declare")
def declare(body: Declare, uid: int = Auth):
    import re
    if not re.fullmatch(r"declared:\d{4}-\d{2}", body.key):
        raise HTTPException(400, "Clé invalide")
    with db.db() as con:
        if body.done:
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (body.key, "1"))
        else:
            con.execute("DELETE FROM settings WHERE key=?", (body.key,))
    return {"ok": True}


# ---------- Transactions ----------
@app.get("/api/transactions")
def transactions(month: str | None = None, q: str = "", only_unclassified: bool = False,
                 uid: int = Auth):
    sql, args = ("SELECT t.*, (SELECT COUNT(*) FROM receipts r WHERE r.tx_id=t.id) AS receipts "
                 "FROM transactions t WHERE 1=1"), []
    if month:
        y, m = int(month[:4]), int(month[5:7])
        s, e = fiscal.month_range(y, m)
        sql += " AND t.date>=? AND t.date<?"
        args += [s.isoformat(), e.isoformat()]
    if q:
        sql += " AND (t.label LIKE ? OR t.category LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    if only_unclassified:
        sql += " AND t.category='A classer'"
    with db.db() as con:
        rows = con.execute(sql + " ORDER BY t.date DESC, t.id DESC LIMIT 1000", args).fetchall()
    return [dict(r) for r in rows]


class TxPatch(BaseModel):
    category: str | None = None
    kind: str | None = None
    note: str | None = None
    learn: bool = False  # créer une règle à partir du libellé


@app.patch("/api/transactions/{tid}")
def patch_tx(tid: int, body: TxPatch, uid: int = Auth):
    if body.kind and body.kind not in KINDS:
        raise HTTPException(400, "Type invalide")
    with db.db() as con:
        t = con.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
        if not t:
            raise HTTPException(404)
        cat = body.category if body.category is not None else t["category"]
        kind = body.kind or t["kind"]
        if not body.kind and cat in fiscal.INTERNAL_CATEGORIES:      # virement vers soi-même : ni recette ni dépense
            kind = "ignore"
        note = body.note if body.note is not None else t["note"]
        con.execute("UPDATE transactions SET category=?,kind=?,note=? WHERE id=?", (cat[:60], kind, note[:300], tid))
        if body.learn and cat != "A classer":
            kw = " ".join(t["label"].upper().split()[:2])
            if len(kw) >= 4:
                con.execute("INSERT INTO category_rules(keyword,category,kind) VALUES(?,?,?)", (kw, cat[:60], kind))
                bank.reapply_rules(con)
    return {"ok": True}


@app.post("/api/bank/import")
async def bank_import(file: UploadFile = File(...), account: str = Form("Banque Populaire"), uid: int = Auth):
    raw = await file.read(MAX_BANK + 1)
    if len(raw) > MAX_BANK:
        raise HTTPException(413, "Fichier trop volumineux (10 Mo max).")
    try:
        rows, amex = bank.parse_statement(file.filename or "", raw)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if not rows:
        raise HTTPException(422, "Aucune transaction trouvée dans ce fichier.")
    if amex:
        account = "American Express"  # détecté automatiquement
    with db.db() as con:
        if amex:
            bank.save_amex_statement(con, amex)
        res = bank.import_rows(con, rows, account.strip()[:40] or "Banque Populaire")
        res["amex_settlements_covered"] = bank.cover_amex_settlements(con)
        res["internal_transfers_matched"] = bank.match_internal_transfers(con)
        res["account"] = account
        res["payouts_matched"] = shopify.match_payouts(con)["matched"]
        res["receipts_matched"] = receipts.match_all(con)
    res["rows_in_file"] = len(rows)
    return res


@app.get("/api/rules")
def rules(uid: int = Auth):
    with db.db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM category_rules ORDER BY category, keyword")]


class RuleIn(BaseModel):
    keyword: str
    category: str
    kind: str = "depense"


@app.post("/api/rules")
def add_rule(body: RuleIn, uid: int = Auth):
    if body.kind not in KINDS or len(body.keyword.strip()) < 3:
        raise HTTPException(400, "Règle invalide (mot-clé de 3 caractères minimum).")
    with db.db() as con:
        con.execute("INSERT INTO category_rules(keyword,category,kind) VALUES(?,?,?)",
                    (body.keyword.strip(), body.category.strip()[:60], body.kind))
        n = bank.reapply_rules(con)
    return {"reclassified": n}


@app.delete("/api/rules/{rid}")
def del_rule(rid: int, uid: int = Auth):
    with db.db() as con:
        con.execute("DELETE FROM category_rules WHERE id=?", (rid,))
    return {"ok": True}


# ---------- Justificatifs ----------
@app.get("/api/receipts")
def list_receipts(uid: int = Auth):
    with db.db() as con:
        rows = con.execute(
            "SELECT r.id,r.filename,r.uploaded_at,r.supplier,r.doc_date,r.amount_cents,r.category,r.parsed_by,r.tx_id,"
            "t.label AS tx_label, t.date AS tx_date FROM receipts r LEFT JOIN transactions t ON t.id=r.tx_id "
            "ORDER BY r.id DESC").fetchall()
    return [dict(r) for r in rows]


@app.post("/api/receipts")
async def upload_receipts(files: list[UploadFile] = File(...), uid: int = Auth):
    out = []
    for f in files:
        raw = await f.read(MAX_PDF + 1)
        if len(raw) > MAX_PDF:
            out.append({"filename": f.filename, "error": "Fichier trop volumineux (20 Mo max)."})
            continue
        try:
            with db.db() as con:
                out.append(receipts.store(con, f.filename or "justificatif.pdf", raw))
        except ValueError as e:
            out.append({"filename": f.filename, "error": str(e)})
    return out


class ReceiptPatch(BaseModel):
    supplier: str | None = None
    doc_date: str | None = None
    amount_cents: int | None = None
    category: str | None = None
    tx_id: int | None = None
    unlink: bool = False


@app.patch("/api/receipts/{rid}")
def patch_receipt(rid: int, body: ReceiptPatch, uid: int = Auth):
    with db.db() as con:
        r = con.execute("SELECT * FROM receipts WHERE id=?", (rid,)).fetchone()
        if not r:
            raise HTTPException(404)
        if body.doc_date:
            try:
                date.fromisoformat(body.doc_date)
            except ValueError:
                raise HTTPException(400, "Date invalide (AAAA-MM-JJ).")
        con.execute("UPDATE receipts SET supplier=?,doc_date=?,amount_cents=?,category=? WHERE id=?",
                    ((body.supplier if body.supplier is not None else r["supplier"])[:80],
                     body.doc_date or r["doc_date"],
                     body.amount_cents if body.amount_cents is not None else r["amount_cents"],
                     (body.category if body.category is not None else r["category"])[:60], rid))
        if body.unlink:
            con.execute("UPDATE receipts SET tx_id=NULL WHERE id=?", (rid,))
        elif body.tx_id:
            if not con.execute("SELECT 1 FROM transactions WHERE id=?", (body.tx_id,)).fetchone():
                raise HTTPException(404, "Transaction introuvable")
            con.execute("UPDATE receipts SET tx_id=? WHERE id=?", (body.tx_id, rid))
        else:
            receipts.match_receipt(con, rid)
    return {"ok": True}


@app.get("/api/receipts/{rid}/file")
def receipt_file(rid: int, uid: int = Auth):
    with db.db() as con:
        r = con.execute("SELECT * FROM receipts WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return FileResponse(r["stored_path"], media_type="application/pdf", filename=r["filename"],
                        content_disposition_type="inline")


@app.delete("/api/receipts/{rid}")
def del_receipt(rid: int, uid: int = Auth):
    with db.db() as con:
        r = con.execute("SELECT stored_path FROM receipts WHERE id=?", (rid,)).fetchone()
        if r:
            con.execute("DELETE FROM receipts WHERE id=?", (rid,))
            try:
                os.remove(r["stored_path"])
            except OSError:
                pass
    return {"ok": True}


@app.get("/api/missing-receipts")
def missing(uid: int = Auth):
    with db.db() as con:
        return fiscal.missing_receipts(con, date.fromisoformat(config.HISTORY_START),
                                       date.today() + timedelta(days=1))


# ---------- Shopify ----------
@app.get("/api/orders")
def orders(month: str | None = None, uid: int = Auth):
    sql, args = "SELECT * FROM orders WHERE 1=1", []
    if month:
        s, e = fiscal.month_range(int(month[:4]), int(month[5:7]))
        sql += " AND paid_date>=? AND paid_date<?"
        args += [s.isoformat(), e.isoformat()]
    with db.db() as con:
        rows = con.execute(sql + " ORDER BY paid_date DESC, id DESC LIMIT 1000", args).fetchall()
        pay = [dict(p) for p in con.execute("SELECT * FROM payouts ORDER BY date DESC LIMIT 100")]
    return {"orders": [dict(r) for r in rows], "payouts": pay}


@app.get("/api/profit")
def profit_month(month: str, uid: int = Auth):
    try:
        y, m = int(month[:4]), int(month[5:7])
        assert 1 <= m <= 12
    except (ValueError, AssertionError):
        raise HTTPException(400, "Mois invalide (AAAA-MM)")
    with db.db() as con:
        p = profit.month_profit(con, y, m)
        h = health.month_ratios(con, y, m)           # même mois vu par le tableau « mois par mois » : sert à expliquer l'écart
        if h and p["count"]:
            o = p["orders"]
            sm = lambda k: sum(x[k] for x in o)
            p["compare"] = {
                "table_net_cents": h["net_cents"], "table_net_pct": h["net_pct"], "table": h["parts_cents"],
                "orders": {"ca": p["revenue_cents"], "cogs": sm("cogs_cents"), "pub": sm("pub_cents"), "logistics": sm("card_cents") + sm("ship_cents"),
                           "fixed": p["fixed_cents"], "levies": sm("urssaf_cents"), "tax": sm("tax_cents")}}
        return p


@app.get("/api/health")
def health_year(year: int, uid: int = Auth):
    with db.db() as con:
        return health.year_health(con, year)


class ProductIn(BaseModel):
    name: str
    aliases: str = ""
    units_per_pot: int = 1
    pot_cost: float | None = None      # € le pot
    unit_cost: float | None = None     # € l'unité (si pas de pot)
    price: float | None = None         # € prix de vente unité


@app.get("/api/products")
def list_products(uid: int = Auth):
    with db.db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM products ORDER BY name COLLATE NOCASE")]
    for r in rows:
        r["unit_cost_calc_cents"] = round(products.unit_cost_cents(r))
    return rows


@app.post("/api/products")
def save_product(p: ProductIn, uid: int = Auth):
    name = p.name.strip()
    if not name or p.units_per_pot < 1:
        raise HTTPException(400, "Nom et unités par pot (≥ 1) requis")
    c = lambda v: round(v * 100) if v is not None else None
    with db.db() as con:
        con.execute("INSERT INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents,cost_confirmed) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(name) DO UPDATE SET aliases=excluded.aliases,units_per_pot=excluded.units_per_pot,"
                    "pot_cost_cents=excluded.pot_cost_cents,unit_cost_cents=excluded.unit_cost_cents,price_cents=excluded.price_cents,"
                    "cost_confirmed=excluded.cost_confirmed",
                    (name, p.aliases.strip(), p.units_per_pot, c(p.pot_cost), c(p.unit_cost) or 0, c(p.price),
                     int(p.pot_cost is not None or p.unit_cost is not None)))
    return {"ok": True}


class LinkIn(BaseModel):
    title: str
    product_id: int


@app.post("/api/products/link")
def link_product(b: LinkIn, uid: int = Auth):
    """Rattache un titre Shopify inconnu à un produit existant (ajout d'un alias)."""
    with db.db() as con:
        p = con.execute("SELECT aliases FROM products WHERE id=?", (b.product_id,)).fetchone()
        if not p:
            raise HTTPException(404, "Produit introuvable")
        al = [a.strip() for a in (p["aliases"] or "").split(",") if a.strip()]
        if b.title.strip() not in al:
            al.append(b.title.strip().replace(",", " "))
        con.execute("UPDATE products SET aliases=? WHERE id=?", (", ".join(al), b.product_id))
    return {"ok": True}


class CostIn(BaseModel):
    unit_cost: float


@app.post("/api/products/{pid}/cost")
def set_product_cost(pid: int, b: CostIn, uid: int = Auth):
    with db.db() as con:
        con.execute("UPDATE products SET pot_cost_cents=NULL, unit_cost_cents=?, cost_confirmed=1 WHERE id=?", (round(b.unit_cost * 100), pid))
    return {"ok": True}


@app.delete("/api/products/{pid}")
def delete_product(pid: int, uid: int = Auth):
    with db.db() as con:
        con.execute("DELETE FROM products WHERE id=?", (pid,))
    return {"ok": True}


@app.post("/api/shipping/import")
async def shipping_import(files: list[UploadFile] = File(...), uid: int = Auth):
    """Factures (PDF) ou exports (CSV) du transporteur : coût réel de chaque colis, rattaché à sa commande."""
    res = {"parcels": 0, "added": 0, "matched": 0, "unassigned": 0, "total_cents": 0, "errors": []}
    for f in files[:100]:
        raw = await f.read(MAX_BANK + 1)
        if len(raw) > MAX_BANK:
            res["errors"].append(f"{f.filename} : fichier trop volumineux"); continue
        try:
            rows, via = shipping.parse_file(f.filename or "", raw)
        except ValueError as e:
            res["errors"].append(f"{f.filename} : {e}"); continue
        if via == "sendcloud-export":
            with db.db() as con:
                x = shipping.import_sendcloud_export(con, rows)
            miss = " · ".join(f"{v} × {k}" for k, v in x["no_invoice"].items())
            res.setdefault("notes", []).append(
                f"{f.filename} : {x['read']} colis lus, {x['linked']} reliés à leur commande (prix de la facture Sendcloud), {x['already']} déjà reliés"
                + (f", {x['by_name']} colis La Poste retrouvés par le nom du destinataire" if x["by_name"] else "")
                + (f", {x['no_order']} sans commande reconnue" if x["no_order"] else "")
                + (f", {x['other_carrier']} d'un autre transporteur (La Poste/Chronopost : colle la liste « Mes commandes » de La Poste dans la zone 3 bis, puis redépose cet export)" if x["other_carrier"] else "")
                + (f". Sans facture correspondante pour l'instant : {miss} (dépose les factures Sendcloud manquantes, puis redépose cet export)" if miss else "") + ".")
            continue
        with db.db() as con:
            r = shipping.import_rows(con, rows, via, (f.filename or "")[:80])
        for k in ("parcels", "added", "matched", "unassigned", "total_cents"):
            res[k] += r[k]
    return res


@app.get("/api/shipping/missing")
def shipping_missing(month: str, uid: int = Auth):
    import re
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(400, "Mois invalide (AAAA-MM)")
    with db.db() as con:
        return shipping.orders_without_parcel(con, month)


@app.get("/api/shipping/summary")
def shipping_summary(uid: int = Auth):
    with db.db() as con:
        return shipping.summary(con)


@app.get("/api/shipping")
def shipping_list(month: str, uid: int = Auth):
    with db.db() as con:
        return shipping.month_view(con, month)


class ShipIn(BaseModel):
    order: str
    cost: float
    carrier: str = ""


@app.post("/api/shipping/manual")
def shipping_manual(b: ShipIn, uid: int = Auth):
    o = shipping.norm_order(b.order)
    if not o or b.cost <= 0:
        raise HTTPException(400, "Numéro de commande et coût (> 0) requis.")
    with db.db() as con:
        shipping.import_rows(con, [{"order": o, "date": None, "carrier": b.carrier[:40], "weight_g": None,
                                    "cost_cents": round(b.cost * 100), "ref": f"manuel-{o}-{round(b.cost*100)}-{uuid.uuid4().hex[:6]}"}], "manuel")
    return {"ok": True}


class LpListIn(BaseModel):
    text: str


@app.post("/api/shipping/laposte-list")
def shipping_laposte_list(b: LpListIn, uid: int = Auth):
    """Texte copié depuis laposte.fr/pro → Mes commandes : nom du destinataire de chaque colis."""
    if len(b.text) > 2_000_000:
        raise HTTPException(413, "Texte trop long : colle la liste en plusieurs fois.")
    items = shipping.parse_laposte_list(b.text)
    if not items:
        raise HTTPException(400, "Aucun colis reconnu dans ce texte. Colle la page « Mes commandes » de La Poste (Ctrl+A puis Ctrl+C sur la page).")
    with db.db() as con:
        return shipping.import_laposte_list(con, items)


class AssignIn(BaseModel):
    order: str


@app.post("/api/shipping/{sid}/assign")
def shipping_assign(sid: int, b: AssignIn, uid: int = Auth):
    with db.db() as con:
        if not shipping.assign(con, sid, b.order):
            raise HTTPException(400, "Commande introuvable : vérifie le numéro (ex. 1977) et qu'elle est importée.")
    return {"ok": True}


@app.post("/api/shipping/auto-assign")
def shipping_auto_assign(uid: int = Auth):
    with db.db() as con:
        a = shipping.auto_assign(con)
        b = shipping.assign_by_name(con)          # colis nommés (liste La Poste) : par nom du client, dans l'ordre des commandes
        left = con.execute("SELECT COUNT(*) FROM shipments s LEFT JOIN orders o ON o.name=s.order_name WHERE o.name IS NULL").fetchone()[0]
        return {"assigned": a["assigned"] + b["attached"], "left": left, "why": b["why"]}


@app.post("/api/shipping/purge-old")
def shipping_purge_old(uid: int = Auth):
    with db.db() as con:
        return {"deleted": shipping.purge_old_unassigned(con)}


@app.delete("/api/shipping/{sid}")
def shipping_delete(sid: int, uid: int = Auth):
    with db.db() as con:
        con.execute("DELETE FROM shipments WHERE id=?", (sid,))
    return {"ok": True}


@app.post("/api/shopify/import-csv")
async def shopify_import_csv(file: UploadFile = File(...), uid: int = Auth):
    raw = await file.read(MAX_BANK + 1)
    if len(raw) > MAX_BANK:
        raise HTTPException(413, "Fichier trop volumineux (10 Mo max).")
    if raw.startswith(b"%PDF"):
        raise HTTPException(400, "C'est un PDF, pas un export Shopify. Les factures du transporteur (La Poste, Sendcloud) se déposent dans la zone « Frais de port », les factures et tickets dans « Justificatifs ».")
    text = bank.decode(raw)
    try:
        if shopify_csv.is_monthly_report(text):   # rapport Analyses « Ventes totales au fil du temps »
            months = shopify_csv.parse_monthly_report(text)
            with db.db() as con:
                return shopify_csv.import_monthly_report(con, months)
        if shopify_csv.is_payouts_export(text):   # export Finances > Versements (frais réels Shopify Payments)
            payouts = shopify_csv.parse_payouts(text)
            with db.db() as con:
                return shopify_csv.import_payouts(con, payouts)
        orders_ = shopify_csv.parse_orders(text)
    except ValueError as e:
        raise HTTPException(422, str(e))
    with db.db() as con:
        return {"kind": "commandes", **shopify_csv.import_orders(con, orders_)}


@app.post("/api/shopify/sync")
def shopify_sync(uid: int = Auth):
    try:
        with db.db() as con:
            res = shopify.sync_all(con)
            res["receipts_matched"] = receipts.match_all(con)
        return res
    except shopify.ShopifyError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Erreur Shopify : {e}")


# ---------- Rapports ----------
@app.get("/api/reports")
def list_reports(uid: int = Auth):
    with db.db() as con:
        return [dict(r) for r in con.execute(
            "SELECT id,kind,period,created_at FROM reports ORDER BY period DESC, kind")]


class GenIn(BaseModel):
    kind: str  # mensuel | annuel
    period: str  # AAAA-MM ou AAAA


@app.post("/api/reports/generate")
def gen_report(body: GenIn, uid: int = Auth):
    try:
        with db.db() as con:
            if body.kind == "mensuel":
                reports.monthly(con, int(body.period[:4]), int(body.period[5:7]))
            elif body.kind == "annuel":
                reports.annual(con, int(body.period[:4]))
            else:
                raise HTTPException(400, "Type inconnu")
    except (ValueError, IndexError):
        raise HTTPException(400, "Période invalide")
    return {"ok": True}


@app.get("/api/reports/{rid}/download")
def download_report(rid: int, inline: bool = False, uid: int = Auth):
    with db.db() as con:
        r = con.execute("SELECT * FROM reports WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404)
    return FileResponse(r["path"], media_type="application/pdf",
                        filename=os.path.basename(r["path"]),
                        content_disposition_type="inline" if inline else "attachment")


# ---------- Jetons d'accès en lecture seule (pour qu'un assistant puisse consulter les chiffres sans le mot de passe) ----------
SessionAuth = Depends(security.session_user)


class TokenIn(BaseModel):
    label: str = ""


@app.post("/api/tokens")
def token_create(body: TokenIn, uid: int = SessionAuth):
    return security.new_token(uid, body.label or "Lecture seule")


@app.get("/api/tokens")
def token_list(uid: int = SessionAuth):
    with db.db() as con:
        return [dict(r) for r in con.execute("SELECT id,label,created_at,expires_at,last_used_at FROM api_tokens WHERE uid=? ORDER BY id DESC", (uid,))]


@app.delete("/api/tokens/{tid}")
def token_revoke(tid: int, uid: int = SessionAuth):
    with db.db() as con:
        con.execute("DELETE FROM api_tokens WHERE id=? AND uid=?", (tid, uid))
        con.commit()
    return {"ok": True}


# ---------- Gestion des stocks ----------
class StockIn(BaseModel):
    id: int | None = None
    name: str
    category: str = "plantes"
    qty: float = 0
    min_qty: float = 0
    target_qty: float = 0
    unit: str = ""
    supplier: str = ""
    note: str = ""


class StockConf(BaseModel):
    url: str = ""
    col_name: str = ""
    col_qty: str = ""


class StockText(BaseModel):
    text: str


@app.get("/api/stock")
def stock_overview(uid: int = Auth):
    with db.db() as con:
        return stock.overview(con)


@app.post("/api/stock")
def stock_save(body: StockIn, uid: int = Auth):
    name = body.name.strip()
    if not name or body.category not in stock.CATEGORIES or min(body.qty, body.min_qty, body.target_qty) < 0:
        raise HTTPException(400, "Nom, catégorie ou quantités invalides")
    from datetime import datetime
    now = datetime.now().isoformat(timespec="seconds")
    with db.db() as con:
        key = stock.norm(name)
        clash = con.execute("SELECT id FROM stock_items WHERE key=?", (key,)).fetchone()
        if body.id:
            if clash and clash["id"] != body.id:
                raise HTTPException(400, "Un article porte déjà ce nom")
            con.execute("UPDATE stock_items SET key=?,name=?,category=?,qty=?,min_qty=?,target_qty=?,unit=?,supplier=?,note=?,updated_at=?,source='manuel' WHERE id=?",
                        (key, name, body.category, body.qty, body.min_qty, body.target_qty, body.unit.strip(), body.supplier.strip(), body.note.strip(), now, body.id))
        else:
            if clash:
                raise HTTPException(400, "Un article porte déjà ce nom")
            con.execute("INSERT INTO stock_items(key,name,category,qty,min_qty,target_qty,unit,supplier,note,updated_at,source) VALUES(?,?,?,?,?,?,?,?,?,?,'manuel')",
                        (key, name, body.category, body.qty, body.min_qty, body.target_qty, body.unit.strip(), body.supplier.strip(), body.note.strip(), now))
        stock.snapshot(con)
    push.check_job()
    return {"ok": True}


@app.delete("/api/stock/{item_id}")
def stock_delete(item_id: int, uid: int = Auth):
    with db.db() as con:
        row = con.execute("SELECT key,name FROM stock_items WHERE id=?", (item_id,)).fetchone()
        if row:                              # masqué pour que la synchro du tableur ne le recrée pas
            con.execute("INSERT OR REPLACE INTO stock_ignored(key,name) VALUES(?,?)", (row["key"], row["name"]))
        con.execute("DELETE FROM stock_items WHERE id=?", (item_id,))
        con.execute("DELETE FROM stock_history WHERE item_id=?", (item_id,))
        con.execute("DELETE FROM stock_alerts WHERE item_id=?", (item_id,))
    return {"ok": True}


@app.put("/api/stock/settings")
def stock_settings(body: StockConf, uid: int = Auth):
    with db.db() as con:
        try:
            stock.save_conf(con, body.url, body.col_name, body.col_qty)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/stock/sync")
def stock_sync(uid: int = Auth):
    with db.db() as con:
        try:
            res = stock.sync(con)
        except Exception as e:  # lien injoignable, colonnes absentes…
            raise HTTPException(400, str(e))
    push.check_job()
    return res


class ThresholdsIn(BaseModel):
    items: list[dict]


@app.get("/api/stock/dashboard")
def stock_dashboard(uid: int = Auth):
    with db.db() as con:
        stock.snapshot(con)          # photo du jour : le graphique démarre dès la première ouverture
        return stock.dashboard(con)


@app.get("/api/stock/{item_id}/history")
def stock_item_history(item_id: int, uid: int = Auth):
    with db.db() as con:
        h = stock.item_history(con, item_id)
    if h is None:
        raise HTTPException(404, "Article introuvable")
    return h


@app.delete("/api/stock/ignored/{key}")
def stock_unignore(key: str, uid: int = Auth):
    with db.db() as con:
        con.execute("DELETE FROM stock_ignored WHERE key=?", (key,))
    return {"ok": True}


@app.get("/api/push/key")
def push_key(uid: int = Auth):
    return {"key": push.public_key()}


@app.post("/api/push/subscribe")
def push_subscribe(body: dict, uid: int = Auth):
    try:
        with db.db() as con:
            push.subscribe(con, body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/push/unsubscribe")
def push_unsubscribe(body: dict, uid: int = Auth):
    with db.db() as con:
        push.unsubscribe(con, str(body.get("endpoint", "")))
    return {"ok": True}


@app.post("/api/push/test")
def push_test(uid: int = Auth):
    with db.db() as con:
        if not con.execute("SELECT 1 FROM push_subscriptions LIMIT 1").fetchone():
            raise HTTPException(400, "Aucun appareil n'a activé les notifications")
        return push.send_all(con, "Notification de test", "Si tu lis ceci, les rappels de stock arriveront bien sur ce téléphone.")


@app.get("/api/stock/suggest")
def stock_suggest(weeks: float = 3, ratio: float = 1.5, uid: int = Auth):
    with db.db() as con:
        return stock.suggest(con, weeks, ratio=max(1.0, min(ratio, 4.0)))


@app.post("/api/stock/apply")
def stock_apply(body: ThresholdsIn, uid: int = Auth):
    with db.db() as con:
        n = stock.apply_thresholds(con, body.items)
    push.check_job()
    return {"updated": n}


@app.post("/api/stock/import")
def stock_import(body: StockText, uid: int = Auth):
    with db.db() as con:
        try:
            res = stock.import_text(con, body.text)
        except ValueError as e:
            raise HTTPException(400, str(e))
    push.check_job()
    return res


# ---------- Export Excel / Google Sheet ----------
class ExportSheet(BaseModel):
    sheet: str = ""
    tab: str = "info marketing"


class ExportKey(BaseModel):
    json_key: str


@app.get("/api/export")
def export_conf(uid: int = Auth):
    with db.db() as con:
        return export.get_conf(con)


@app.put("/api/export/settings")
def export_settings(body: ExportSheet, uid: int = Auth):
    s = body.sheet.strip()
    if s and not export.sheet_id(s):
        raise HTTPException(400, "Lien ou identifiant de Google Sheet invalide")
    with db.db() as con:
        export._set(con, "export_sheet", export.sheet_id(s))
        export._set(con, "export_tab", (body.tab or export.DEFAULT_TAB).strip()[:90].replace("'", ""))
    return {"ok": True}


@app.put("/api/export/key")
def export_key(body: ExportKey, uid: int = Auth):
    try:
        return {"email": export.save_key(body.json_key)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/export/key")
def export_key_delete(uid: int = Auth):
    export.delete_key()
    return {"ok": True}


@app.post("/api/export/run")
def export_run(uid: int = Auth):
    with db.db() as con:
        return export.run(con)


@app.get("/api/export/download")
def export_download(uid: int = Auth):
    with db.db() as con:
        data = export.to_xlsx(export.build_tables(con))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="zenaquatique.xlsx"'})


# ---------- Réglages ----------
@app.get("/api/settings")
def get_settings(uid: int = Auth):
    with db.db() as con:
        s = fiscal.get_settings(con)
    return {k: s[k] for k in fiscal.DEFAULTS}


@app.put("/api/settings")
def put_settings(body: dict, uid: int = Auth):
    with db.db() as con:
        for k, v in body.items():
            if k not in fiscal.DEFAULTS:
                raise HTTPException(400, f"Réglage inconnu : {k}")
            v = str(v).replace(",", ".")
            if k == "acre_end":
                import re as _re
                if v != "" and not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                    raise HTTPException(400, "Date ACRE : AAAA-MM-JJ (ou vide)")
            elif k == "cash_balance_date":
                pass
            elif k == "ship_real_from":
                import re as _re
                if v != "" and not _re.fullmatch(r"\d{4}-\d{2}", v):
                    raise HTTPException(400, "Mois : AAAA-MM (ou vide)")
            elif k in ("cash_balance", "ship_cost_per_order", "packaging_per_order"):
                try:
                    if v != "":
                        float(v)
                except ValueError:
                    raise HTTPException(400, "Solde : un montant en euros")
            elif k == "urssaf_frequency":
                if v not in ("monthly", "quarterly"):
                    raise HTTPException(400, "Fréquence invalide")
            else:
                try:
                    float(v)
                except ValueError:
                    raise HTTPException(400, f"Valeur numérique attendue pour {k}")
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
    return {"ok": True}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
