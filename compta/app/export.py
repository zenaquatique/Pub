"""Export quotidien (7 h, heure de Paris) : ventes, marges, coûts, prix et stocks vers un fichier Excel et un Google Sheet.

Le Google Sheet est écrit par un « compte de service » Google dont la clé reste sur le serveur (dossier de données, permissions 0600) :
elle n'est jamais renvoyée par l'API ni écrite dans le dépôt.
Ne sont exportés ni noms de clients, ni lignes bancaires : uniquement commandes (numéro), produits, coûts, prix, marges, stocks.
"""
import base64
import io
import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from . import config, fiscal, products, profit, stock

log = logging.getLogger("compta.export")
TZ = ZoneInfo("Europe/Paris")
KEY_FILE = config.DATA_DIR / "google_service_account.json"
EXPORT_DIR = config.DATA_DIR / "exports"
XLSX_FILE = EXPORT_DIR / "zenaquatique.xlsx"
SCOPE = "https://www.googleapis.com/auth/spreadsheets"
MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def eur(c):
    return None if c is None else round(c / 100, 2)


def sheet_id(s: str) -> str:
    """Accepte le lien complet d'un Google Sheet ou son identifiant."""
    s = (s or "").strip()
    m = re.search(r"/spreadsheets/d/([\w-]+)", s)
    if m:
        return m.group(1)
    return s if re.fullmatch(r"[\w-]{20,}", s) else ""


# ---------- Construction des onglets ----------
def _years(con) -> list[int]:
    r = con.execute("SELECT MIN(paid_date), MAX(paid_date) FROM orders WHERE paid_date IS NOT NULL").fetchone()
    if not r or not r[0]:
        return []
    return list(range(int(r[0][:4]), int(r[1][:4]) + 1))


def build_tables(con, today: date | None = None) -> list[dict]:
    today = today or datetime.now(TZ).date()
    cat = products.Catalog(con)
    prod_rows = {p["id"]: dict(p) for p in con.execute("SELECT * FROM products")}
    lines, orders_t, monthly = [], [], []
    agg: dict[str, dict] = {}                    # produit -> cumuls
    by_month: dict[str, dict[str, int]] = {}     # produit -> {AAAA-MM: unités}
    d30, d90, y0 = (today - timedelta(days=30)).isoformat(), (today - timedelta(days=90)).isoformat(), (today - timedelta(days=365)).isoformat()
    for y in _years(con):
        for m in range(1, 13):
            if date(y, m, 1) > today:
                break
            mp = profit.month_profit(con, y, m)
            if not mp["count"]:
                continue
            ms = fiscal.month_summary(con, y, m)
            monthly.append([mp["month"], mp["count"], eur(mp["revenue_cents"]), eur(mp["cogs_cents"]), eur(mp["gross_margin_cents"]),
                            round(mp["gross_margin_cents"] / mp["revenue_cents"] * 100, 1) if mp["revenue_cents"] else None,
                            eur(mp["pub_month_cents"]), eur(mp["fixed_cents"]), eur(ms["prelevements_total"]), eur(mp["net_cents"]),
                            eur(mp["full_net_cents"]), mp["full_net_pct"]])
            for o in mp["orders"]:
                orders_t.append([o["date"], o["name"], eur(o["revenue_cents"]), eur(o["shipping_paid_cents"]), eur(o["discount_cents"]),
                                 eur(o["cogs_cents"]), eur(o["gross_margin_cents"]), eur(o["card_cents"]), eur(o["urssaf_cents"]), eur(o["tax_cents"]),
                                 eur(o["ship_cents"]), eur(o["pub_cents"]), eur(o["net_cents"]), o["net_pct"]])
                for ln in o["lines"]:
                    rev = ln["price_cents"] * ln["qty"]
                    name = ln["product"] or f"(non reconnu) {ln['title']}"
                    lines.append([o["date"], o["name"], ln["title"], ln["product"] or "", ln["qty"], eur(ln["price_cents"]), eur(rev),
                                  eur(ln["unit_cost_cents"]), eur(ln["cost_cents"]), eur(rev - ln["cost_cents"]),
                                  round((rev - ln["cost_cents"]) / rev * 100, 1) if rev else None, "oui" if ln["known"] else "NON"])
                    a = agg.setdefault(name, {"u30": 0, "u90": 0, "uy": 0, "ut": 0, "rev": 0, "cost": 0, "revy": 0, "costy": 0})
                    a["ut"] += ln["qty"]; a["rev"] += rev; a["cost"] += ln["cost_cents"]
                    if o["date"] >= d30: a["u30"] += ln["qty"]
                    if o["date"] >= d90: a["u90"] += ln["qty"]
                    if o["date"] >= y0: a["uy"] += ln["qty"]; a["revy"] += rev; a["costy"] += ln["cost_cents"]
                    by_month.setdefault(name, {}).setdefault(o["date"][:7], 0)
                    by_month[name][o["date"][:7]] += ln["qty"]
    ov = stock.overview(con)
    qty_by_pid: dict[int, float] = {}
    for i in ov["items"]:
        if i["product_id"]:
            qty_by_pid[i["product_id"]] = qty_by_pid.get(i["product_id"], 0) + i["qty"]
    prod_t, seen = [], set()
    for pid, p in sorted(prod_rows.items(), key=lambda kv: kv[1]["name"].lower()):
        a = agg.get(p["name"], {})
        uc = products.unit_cost_cents(p)
        price = p["price_cents"]
        seen.add(p["name"])
        prod_t.append([p["name"], p["aliases"], eur(uc), eur(price), eur(price - uc) if price is not None else None,
                       round((price - uc) / price * 100, 1) if price else None, qty_by_pid.get(pid),
                       a.get("u30", 0), a.get("u90", 0), a.get("uy", 0), a.get("ut", 0), eur(a.get("revy", 0)), eur(a.get("costy", 0)),
                       eur(a.get("revy", 0) - a.get("costy", 0)), eur(a.get("rev", 0)), eur(a.get("rev", 0) - a.get("cost", 0))])
    for name, a in sorted(agg.items()):
        if name not in seen:
            prod_t.append([name, "", None, None, None, None, None, a["u30"], a["u90"], a["uy"], a["ut"], eur(a["revy"]), eur(a["costy"]),
                           eur(a["revy"] - a["costy"]), eur(a["rev"]), eur(a["rev"] - a["cost"])])
    months = sorted({mo for d in by_month.values() for mo in d})
    sales_t = [[n, *[d.get(mo, 0) for mo in months], sum(d.values())] for n, d in sorted(by_month.items())]
    sold = stock.sales_by_item(con, 90, today)
    stock_t = []
    for i in ov["items"]:
        q = sold.get(i["id"], 0)
        daily = q / 90
        stock_t.append([i["name"], dict(stock.CATEGORIES)[i["category"]] if isinstance(stock.CATEGORIES, dict) and False else stock.CATEGORIES[i["category"]],
                        i["qty"], i["min_qty"], i["target_qty"], eur(i["unit_cost_cents"]), eur(round(max(i["qty"], 0) * i["unit_cost_cents"])) if i["unit_cost_cents"] else None,
                        q, round(daily * 7, 2), round(max(i["qty"], 0) / daily) if daily else None, "oui" if i["to_reorder"] else "", i["suggested_qty"], i["supplier"], i["updated_at"]])
    names = {r["id"]: r["name"] for r in con.execute("SELECT id,name FROM stock_items")}
    moves, last = [], {}
    for r in con.execute("SELECT day,item_id,qty FROM stock_history ORDER BY day,item_id"):
        prev = last.get(r["item_id"])
        if prev is not None and prev != r["qty"] and r["item_id"] in names:
            moves.append([r["day"], names[r["item_id"]], stock._fmt(prev), stock._fmt(r["qty"]), stock._fmt(r["qty"] - prev)])
        last[r["item_id"]] = r["qty"]
    moves.reverse()
    cost = {i["id"]: i["unit_cost_cents"] or 0 for i in ov["items"]}
    perday: dict[str, list] = {}
    for r in con.execute("SELECT day,item_id,qty FROM stock_history ORDER BY day"):
        d = perday.setdefault(r["day"], [0, 0])
        d[0] += max(r["qty"], 0); d[1] += round(max(r["qty"], 0) * cost.get(r["item_id"], 0))
    hist_t = [[d, stock._fmt(v[0]), eur(v[1])] for d, v in sorted(perday.items())]
    info = [["Généré le", datetime.now(TZ).strftime("%Y-%m-%d %H:%M") + " (heure de Paris)"],
            ["Mise à jour", "automatique chaque jour à 7 h"],
            ["Montants", "en euros ; coût d'achat = coût renseigné dans « Coûts produits » (0 si inconnu : colonne « coût connu » = NON)"],
            ["Marge brute", "prix de vente − coût d'achat des produits vendus (avant expédition, pub, frais, URSSAF)"],
            ["Valeur du stock", "quantité × coût d'achat (jamais le prix de vente) ; quantités négatives comptées 0"],
            ["Ventes", "dates de paiement des commandes ; remboursements déduits du CA des commandes"],
            ["Exclus", "noms des clients et lignes bancaires"],
            ["Sections de cet onglet", " → ".join(n for n in ORDER if n != "Infos")],
            ["Packs", "vendus comme un seul produit : ils ne sont pas décomptés article par article dans le stock"]]
    H = lambda *c: list(c)
    return [
        {"name": "Infos", "header": H("Information", "Valeur"), "rows": info},
        {"name": "Produits", "header": H("Produit", "Alias", "Coût d'achat unité €", "Prix de vente €", "Marge unité €", "Marge unité %", "Stock actuel",
                                         "Vendus 30 j", "Vendus 90 j", "Vendus 12 mois", "Vendus total", "CA 12 mois €", "Coût 12 mois €",
                                         "Marge 12 mois €", "CA total €", "Marge totale €"), "rows": prod_t},
        {"name": "Ventes par mois", "header": H("Produit", *months, "Total"), "rows": sales_t},
        {"name": "Résumé mensuel", "header": H("Mois", "Commandes", "CA €", "Coût produits €", "Marge brute €", "Marge brute %", "Pub €", "Frais fixes €",
                                                 "URSSAF + impôt €", "Net des commandes €", "Net après frais fixes €", "Net %"), "rows": monthly},
        {"name": "Commandes", "header": H("Date", "Commande", "CA €", "Port payé €", "Remise €", "Coût produits €", "Marge brute €", "Frais carte €",
                                           "URSSAF €", "Impôt €", "Expédition €", "Pub alloué €", "Net €", "Net %"), "rows": orders_t},
        {"name": "Lignes de commandes", "header": H("Date", "Commande", "Titre Shopify", "Produit reconnu", "Quantité", "Prix unité €", "CA ligne €",
                                                      "Coût unité €", "Coût ligne €", "Marge ligne €", "Marge %", "Coût connu"), "rows": lines},
        {"name": "Stock", "header": H("Article", "Catégorie", "Stock", "Seuil", "Cible", "Coût d'achat unité €", "Valeur €", "Vendus 90 j", "Ventes / semaine",
                                       "Jours de stock", "À recommander", "Quantité conseillée", "Fournisseur", "Mis à jour"), "rows": stock_t},
        {"name": "Mouvements de stock", "header": H("Jour", "Article", "Avant", "Après", "Variation"), "rows": moves},
        {"name": "Stock par jour", "header": H("Jour", "Unités", "Valeur €"), "rows": hist_t},
    ]


# ---------- Excel ----------
def to_xlsx(tables: list[dict]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    for t in tables:
        ws = wb.create_sheet(t["name"][:31])
        ws.append(t["header"])
        for c in ws[1]:
            c.font = Font(bold=True)
        for row in t["rows"]:
            ws.append(row)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, str):
                    c.data_type = "s"            # un texte qui commence par « = » ne devient jamais une formule
                elif isinstance(c.value, (int, float)):
                    k = kind(t["header"][c.column - 1]) if c.column - 1 < len(t["header"]) else "num"
                    if k != "num":
                        c.number_format = EUR_FMT if k == "eur" else PCT_FMT
        ws.freeze_panes = "A2"
        for i, h in enumerate(t["header"], 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = 34 if i == 1 else min(max(len(str(h)) + 2, 13), 30)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- Google Sheets (compte de service) ----------
def save_key(text: str) -> str:
    try:
        k = json.loads(text)
    except ValueError:
        raise ValueError("Ce n'est pas un fichier JSON valide.")
    if not isinstance(k, dict) or k.get("type") != "service_account" or not k.get("client_email") or "BEGIN PRIVATE KEY" not in str(k.get("private_key", "")):
        raise ValueError("Ce n'est pas une clé de compte de service Google (il faut le fichier JSON téléchargé depuis Google Cloud).")
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(json.dumps(k))
    KEY_FILE.chmod(0o600)
    return k["client_email"]


def key_email() -> str:
    try:
        return json.loads(KEY_FILE.read_text()).get("client_email", "")
    except (OSError, ValueError):
        return ""


def delete_key() -> None:
    KEY_FILE.unlink(missing_ok=True)


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _token(client: httpx.Client, key: dict) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    now = int(time.time())
    uri = key.get("token_uri") or "https://oauth2.googleapis.com/token"
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": key["client_email"], "scope": SCOPE, "aud": uri, "iat": now, "exp": now + 3000}).encode())
    pk = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    sig = _b64(pk.sign(f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256()))
    r = client.post(uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{head}.{claims}.{sig}"})
    if r.status_code != 200:
        raise RuntimeError("Google a refusé la clé du compte de service (" + r.text[:120] + ")")
    return r.json()["access_token"]


def _explain(r: httpx.Response, email: str) -> str:
    t = r.text[:300]
    if r.status_code == 404:
        return "Google Sheet introuvable : vérifie le lien ou l'identifiant."
    if r.status_code == 403 and "SERVICE_DISABLED" in t:
        return "L'API Google Sheets n'est pas activée dans ton projet Google Cloud (Bibliothèque d'API › Google Sheets API › Activer)."
    if r.status_code == 403:
        return f"Accès refusé : partage le Google Sheet avec {email} en « Éditeur »."
    return f"Google a répondu {r.status_code} : {t[:120]}"


ORDER = ["Infos", "Résumé mensuel", "Produits", "Stock", "Ventes par mois", "Mouvements de stock", "Stock par jour", "Commandes", "Lignes de commandes"]
DEFAULT_TAB = "info marketing"


EUR_FMT, PCT_FMT = '#,##0.00" €"', '0.0"%"'


def kind(header) -> str:
    h = str(header)
    return "eur" if "€" in h else "pct" if "%" in h else "num"


def combine(tables: list[dict]) -> tuple[list[list], list[int], list[int]]:
    """Tous les tableaux empilés dans un seul onglet : titre, en-têtes, lignes, ligne vide (les plus courts d'abord)."""
    by = {t["name"]: t for t in tables}
    seq = [by[n] for n in ORDER if n in by] + [t for t in tables if t["name"] not in ORDER]
    grid, titles, heads = [], [], []
    for t in seq:
        titles.append(len(grid)); grid.append([f"=== {t['name'].upper()} ==="])
        heads.append(len(grid)); grid.append(t["header"])
        grid.extend(t["rows"])
        grid.append([])
    return grid, titles, heads


def format_requests(sh: int, tables: list[dict], grid: list, titles: list[int], heads: list[int]) -> list[dict]:
    """Mise en forme de l'onglet : titres de sections colorés, en-têtes en gras, euros et pourcentages lisibles, colonnes assez larges."""
    by = {t["name"]: t for t in tables}
    seq = [by[n] for n in ORDER if n in by] + [t for t in tables if t["name"] not in ORDER]
    rng = lambda r0, r1, c0=0, c1=26: {"sheetId": sh, "startRowIndex": r0, "endRowIndex": r1, "startColumnIndex": c0, "endColumnIndex": c1}
    req = [{"repeatCell": {"range": {"sheetId": sh}, "cell": {}, "fields": "userEnteredFormat"}}]           # repart d'une feuille propre
    for t, ti, hi in zip(seq, titles, heads):
        n = max(len(t["header"]), 6)
        req.append({"repeatCell": {"range": rng(ti, ti + 1, 0, n), "cell": {"userEnteredFormat": {
            "backgroundColor": {"red": 0.04, "green": 0.43, "blue": 0.54}, "textFormat": {"bold": True, "fontSize": 12, "foregroundColor": {"red": 1, "green": 1, "blue": 1}}}},
            "fields": "userEnteredFormat(backgroundColor,textFormat)"}})
        req.append({"repeatCell": {"range": rng(hi, hi + 1, 0, len(t["header"])), "cell": {"userEnteredFormat": {
            "backgroundColor": {"red": 0.88, "green": 0.93, "blue": 0.95}, "textFormat": {"bold": True}, "wrapStrategy": "WRAP", "verticalAlignment": "BOTTOM"}},
            "fields": "userEnteredFormat(backgroundColor,textFormat,wrapStrategy,verticalAlignment)"}})
        first, last = hi + 1, hi + len(t["rows"])
        if t["rows"]:
            for j, h in enumerate(t["header"]):
                k = kind(h)
                if k in ("eur", "pct"):
                    req.append({"repeatCell": {"range": rng(first, last + 1, j, j + 1), "cell": {"userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": EUR_FMT if k == "eur" else PCT_FMT}}}, "fields": "userEnteredFormat.numberFormat"}})
    req.append({"updateDimensionProperties": {"range": {"sheetId": sh, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1}, "properties": {"pixelSize": 270}, "fields": "pixelSize"}})
    req.append({"updateDimensionProperties": {"range": {"sheetId": sh, "dimension": "COLUMNS", "startIndex": 1, "endIndex": 20}, "properties": {"pixelSize": 125}, "fields": "pixelSize"}})
    return req


def push_google(tables: list[dict], spreadsheet: str, client: httpx.Client | None = None, tab: str = DEFAULT_TAB) -> dict:
    """Écrit dans UN seul onglet (« info marketing » par défaut) ; les autres onglets du Google Sheet ne sont jamais touchés."""
    sid = sheet_id(spreadsheet)
    tab = (tab or DEFAULT_TAB).strip()
    if not sid:
        raise ValueError("Lien ou identifiant du Google Sheet manquant ou invalide.")
    if not tab or "'" in tab or len(tab) > 90:
        raise ValueError("Nom d'onglet invalide.")
    try:
        key = json.loads(KEY_FILE.read_text())
    except (OSError, ValueError):
        raise ValueError("Aucune clé de compte de service enregistrée.")
    own = client is None
    client = client or httpx.Client(timeout=60)
    try:
        hdr = {"Authorization": "Bearer " + _token(client, key)}
        base = f"https://sheets.googleapis.com/v4/spreadsheets/{sid}"
        r = client.get(base, params={"fields": "sheets.properties(sheetId,title)"}, headers=hdr)
        if r.status_code != 200:
            raise RuntimeError(_explain(r, key["client_email"]))
        have = {x["properties"]["title"]: x["properties"]["sheetId"] for x in r.json().get("sheets", [])}
        if tab not in have:
            r = client.post(base + ":batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": tab}}}]}, headers=hdr)
            if r.status_code != 200:
                raise RuntimeError(_explain(r, key["client_email"]))
            have[tab] = r.json()["replies"][0]["addSheet"]["properties"]["sheetId"]
        grid, titles, heads = combine(tables)
        cols = max(len(row) for row in grid)
        r = client.post(base + ":batchUpdate", headers=hdr, json={"requests": [{"updateSheetProperties": {      # agrandit l'onglet : il n'a que 1 000 lignes au départ
            "properties": {"sheetId": have[tab], "gridProperties": {"rowCount": len(grid) + 50, "columnCount": max(cols, 20)}},
            "fields": "gridProperties(rowCount,columnCount)"}}]})
        if r.status_code != 200:
            raise RuntimeError(_explain(r, key["client_email"]))
        r = client.post(base + "/values:batchClear", json={"ranges": [f"'{tab}'"]}, headers=hdr)      # uniquement cet onglet
        if r.status_code != 200:
            raise RuntimeError(_explain(r, key["client_email"]))
        for i in range(0, len(grid), 4000):
            r = client.post(base + "/values:batchUpdate", headers=hdr,
                            json={"valueInputOption": "RAW", "data": [{"range": f"'{tab}'!A{i + 1}", "values": grid[i:i + 4000]}]})
            if r.status_code != 200:
                raise RuntimeError(_explain(r, key["client_email"]))
        sh = have[tab]
        fmt = format_requests(sh, tables, grid, titles, heads)
        client.post(base + ":batchUpdate", json={"requests": fmt}, headers=hdr)      # mise en forme : facultative
        return {"tab": tab, "tables": len(tables), "cells": sum(len(x) for x in grid)}
    finally:
        if own:
            client.close()


# ---------- Exécution ----------
def _set(con, k, v):
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, str(v)))


def get_conf(con) -> dict:
    g = lambda k, d="": (con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or [d])[0]
    return {"sheet": g("export_sheet"), "tab": g("export_tab", DEFAULT_TAB) or DEFAULT_TAB, "stock_sheet": sheet_id(g("stock_sheet_url")), "email": key_email(), "has_key": KEY_FILE.exists(), "last_at": g("export_last_at"), "last_ok": g("export_last_ok") == "1",
            "last_msg": g("export_last_msg")}


def run(con, push: bool = True) -> dict:
    """Construit les onglets, écrit le fichier Excel du serveur et met à jour le Google Sheet s'il est configuré."""
    tables = build_tables(con)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    XLSX_FILE.write_bytes(to_xlsx(tables))
    msg, ok = f"Excel prêt ({sum(len(t['rows']) for t in tables)} lignes) — aucun lien de Google Sheet enregistré : colle le lien, touche « Enregistrer », puis relance.", True
    conf = get_conf(con)
    if push and conf["sheet"] and conf["has_key"]:
        try:
            res = push_google(tables, conf["sheet"], tab=conf["tab"])
            msg = f"Google Sheet à jour : onglet « {res['tab']} » ({res['tables']} tableaux, {res['cells']} cellules)"
        except Exception as e:
            ok, msg = False, str(e)[:250]
    elif push and conf["sheet"]:
        ok, msg = False, "Google Sheet renseigné mais aucune clé de compte de service enregistrée."
    _set(con, "export_last_at", datetime.now(TZ).isoformat(timespec="seconds"))
    _set(con, "export_last_ok", "1" if ok else "0")
    _set(con, "export_last_msg", msg)
    return {"ok": ok, "message": msg}


def daily_job():
    from . import db
    try:
        with db.db() as con:
            res = run(con)
            log.info("Export quotidien : %s", res)
    except Exception as e:
        log.warning("Export quotidien impossible : %s", e)
