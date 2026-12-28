"""Import des exports CSV Shopify (Commandes, et Versements) : alternative sans API.

Export commandes : Admin Shopify → Commandes → Exporter → « Toutes les commandes » → CSV.
Les en-têtes sont en anglais ou en français selon la langue de l'admin ; les deux sont gérés.
Un export contient une ligne par article : les totaux ne figurent que sur la 1re ligne de la commande.
"""
import csv
import io
import re

from . import bank, config

ALIASES = {
    "name": ("name", "nom", "commande", "order"),
    "status": ("financial status", "statut du paiement", "statut financier", "payment status"),
    "paid": ("paid at", "paye le", "paye a", "date de paiement"),
    "created": ("created at", "cree le", "cree a", "date de creation"),
    "total": ("total",),
    "refunded": ("refunded amount", "montant rembourse"),
    "email": ("email", "e mail"),
    "item": ("lineitem name", "nom de l article", "nom de l'article", "nom de larticle"),
    "qty": ("lineitem quantity", "quantite de l article", "quantite de larticle", "quantite"),
    "price": ("lineitem price", "prix de l article", "prix de larticle"),
    "shipping": ("shipping", "expedition", "frais de port", "frais d expedition"),
    "discount": ("discount amount", "montant de la reduction", "reduction"),
    "customer": ("billing name", "nom de facturation", "shipping name", "nom de livraison"),
}


def _col(headers: dict, key: str):
    for alias in ALIASES[key]:
        for h, i in headers.items():
            if h == alias:
                return i
    return None


def parse_orders(text: str) -> list[dict]:
    delim = max((",", ";", "\t"), key=lambda d: text.split("\n", 1)[0].count(d))
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        return []
    headers = {bank._norm(h): i for i, h in enumerate(rows[0])}
    c = {k: _col(headers, k) for k in ALIASES}
    if c["name"] is None or c["total"] is None or (c["paid"] is None and c["created"] is None):
        raise ValueError("Format non reconnu : colonnes Name / Total / Paid at (ou Created at) introuvables. "
                         "Exportez « Toutes les commandes » au format CSV.")
    get = lambda r, k: r[c[k]].strip() if c[k] is not None and c[k] < len(r) else ""
    lines_by: dict[str, list] = {}
    for r in rows[1:]:      # une ligne de fichier = un article ; le nom de commande est répété
        nm, title = get(r, "name"), get(r, "item")
        if nm and title:
            q = get(r, "qty")
            lines_by.setdefault(nm, []).append({"title": title, "qty": int(float(q)) if q.replace(".", "", 1).isdigit() else 1,
                                                "price_cents": bank.parse_amount(get(r, "price")) or 0})
    out, seen = [], set()
    for r in rows[1:]:
        name = get(r, "name")
        total = bank.parse_amount(get(r, "total"))
        if not name or name in seen or total is None:  # lignes d'articles supplémentaires : ignorées
            continue
        seen.add(name)
        status = get(r, "status").lower()
        if status not in ("paid", "partially_refunded", "refunded", "partially refunded", "payé", "paye",
                          "partiellement remboursé", "partiellement rembourse", "remboursé", "rembourse"):
            continue  # en attente / annulée / non payée : pas d'encaissement
        d = bank.parse_date(get(r, "paid")[:10]) or bank.parse_date(get(r, "created")[:10])
        if not d:
            continue
        out.append({"name": name, "date": d, "gross_cents": total,
                    "refunded_cents": bank.parse_amount(get(r, "refunded")) or 0,
                    "customer": get(r, "customer")[:80],
                    "shipping_cents": bank.parse_amount(get(r, "shipping")) or 0,
                    "discount_cents": abs(bank.parse_amount(get(r, "discount")) or 0),
                    "lines": lines_by.get(name, [])})
    return out


def _store_lines(con, order_id: str, lines: list[dict]):
    if not lines:
        return
    con.execute("DELETE FROM order_lines WHERE order_id=?", (order_id,))
    for i, ln in enumerate(lines):
        con.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES(?,?,?,?,?)",
                    (order_id, i, ln["title"], ln["qty"], ln["price_cents"]))


def import_orders(con, orders: list[dict]) -> dict:
    added = updated = skipped = 0
    for o in orders:
        if o["date"] < config.HISTORY_START:
            skipped += 1
            continue
        oid = "csv:" + o["name"]
        exists = con.execute("SELECT 1 FROM orders WHERE id=?", (oid,)).fetchone()
        # Si la commande est déjà connue via l'API Shopify (même numéro), on ne la double pas (mais on complète ses lignes).
        api_row = con.execute("SELECT id FROM orders WHERE name=? AND id NOT LIKE 'csv:%'", (o["name"],)).fetchone()
        if api_row:
            _store_lines(con, api_row["id"], o.get("lines", []))
            con.execute("UPDATE orders SET shipping_cents=?, discount_cents=? WHERE id=?",
                        (o.get("shipping_cents", 0), o.get("discount_cents", 0), api_row["id"]))
            skipped += 1
            continue
        con.execute(
            "INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer,shipping_cents,discount_cents) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET paid_date=excluded.paid_date,"
            "gross_cents=excluded.gross_cents,refunded_cents=excluded.refunded_cents,"
            "shipping_cents=excluded.shipping_cents,discount_cents=excluded.discount_cents",
            (oid, o["name"], o["date"], o["date"], o["gross_cents"], o["refunded_cents"], "paid", o["customer"],
             o.get("shipping_cents", 0), o.get("discount_cents", 0)))
        _store_lines(con, oid, o.get("lines", []))
        con.execute("DELETE FROM refunds WHERE id=?", ("csv:r:" + o["name"],))
        if o["refunded_cents"]:
            # L'export ne donne pas la date du remboursement : imputé à la date de paiement (approximation).
            con.execute("INSERT INTO refunds(id,order_id,date,cents) VALUES(?,?,?,?)",
                        ("csv:r:" + o["name"], oid, o["date"], o["refunded_cents"]))
        updated += bool(exists)
        added += not exists
    return {"added": added, "updated": updated, "skipped": skipped, "orders_in_file": len(orders),
            "with_lines": sum(1 for o in orders if o.get("lines"))}


def is_monthly_report(text: str) -> bool:
    """Rapport Shopify Analyses « Ventes totales au fil du temps » par mois (colonnes Mois / Ventes totales)."""
    first = bank._norm(text.split("\n", 1)[0].replace('"', ","))
    return ("ventes totales" in first and ("mois" in first.split()[:3] or "month" in first.split()[:3])) or \
           ("total sales" in first and "month" in first.split()[:3])


def parse_monthly_report(text: str) -> list[dict]:
    """Une ligne par mois : CA = « Ventes totales » (ventes brutes − réductions − annulations + frais
    d'expédition + taxes). En franchise de TVA les taxes sont à 0 : c'est bien ce que les clients ont payé."""
    delim = max((",", ";", "\t"), key=lambda d: text.split("\n", 1)[0].count(d))
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    headers = {bank._norm(h): i for i, h in enumerate(rows[0])}
    pick = lambda *names: next((headers[n] for n in names if n in headers), None)
    i_m, i_o = pick("mois", "month"), pick("commandes", "orders")
    i_t, i_g = pick("ventes totales", "total sales"), pick("ventes brutes", "gross sales")
    if i_m is None or i_t is None:
        raise ValueError("Rapport non reconnu : colonnes Mois / Ventes totales introuvables.")
    out = []
    for r in rows[1:]:
        if len(r) <= max(i_m, i_t) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[i_m].strip()):
            continue
        tot = bank.parse_amount(r[i_t])
        if tot is None:
            continue
        out.append({"month": r[i_m].strip()[:7], "total_cents": tot,
                    "orders": int(float(r[i_o])) if i_o is not None and i_o < len(r) and r[i_o].strip() else 0,
                    "gross_cents": bank.parse_amount(r[i_g]) if i_g is not None and i_g < len(r) else None})
    if not out:
        raise ValueError("Rapport vide ou illisible.")
    return out


def import_monthly_report(con, months: list[dict]) -> dict:
    added = updated = skipped = 0
    for m in months:
        if m["month"] < config.HISTORY_START[:7]:
            skipped += 1
            continue
        exists = con.execute("SELECT 1 FROM monthly_sales WHERE month=?", (m["month"],)).fetchone()
        con.execute("INSERT OR REPLACE INTO monthly_sales(month,orders,total_cents,gross_cents) VALUES(?,?,?,?)",
                    (m["month"], m["orders"], m["total_cents"], m["gross_cents"]))
        added += not exists
        updated += bool(exists)
    return {"kind": "rapport mensuel", "added": added, "updated": updated, "skipped": skipped,
            "months": len(months), "total_cents": sum(m["total_cents"] for m in months)}


# ---------- Export « Versements » Shopify Payments : frais réels ----------
def is_payouts_export(text: str) -> bool:
    first = bank._norm(text.split("\n", 1)[0])
    return "payout date" in first and "fees" in first and "charges" in first


def parse_payouts(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or "Payout Date" not in rows[0] or "Fees" not in rows[0]:
        raise ValueError("Export de versements Shopify Payments non reconnu (colonnes Payout Date / Fees).")
    cents = lambda v: round(float((v or "0").replace(",", ".")) * 100)
    out, seen = [], {}
    for r in rows:
        st = (r.get("Status") or "").strip().lower()
        if st == "failed":
            continue
        d = (r["Payout Date"] or "").strip()[:10]
        base = f"{d}|{(r.get('Bank Reference') or '').strip()}|{r.get('Total')}"
        seen[base] = seen.get(base, 0) + 1
        out.append({"key": f"{base}|{seen[base]}", "date": d, "status": st,
                    "charges": cents(r.get("Charges")), "refunds": cents(r.get("Refunds")),
                    "adjustments": cents(r.get("Adjustments")), "fees": cents(r.get("Fees")),
                    "total": cents(r.get("Total"))})
    return out


def import_payouts(con, payouts: list[dict]) -> dict:
    con.execute("DELETE FROM shopify_fees WHERE status IN ('scheduled','in_transit')")  # remplacés par le statut final
    n = 0
    for p in payouts:
        if p["date"] < config.HISTORY_START:
            continue
        con.execute("INSERT OR REPLACE INTO shopify_fees(key,date,status,charges_cents,refunds_cents,adjustments_cents,fees_cents,total_cents) "
                    "VALUES(?,?,?,?,?,?,?,?)", (p["key"], p["date"], p["status"], p["charges"], p["refunds"],
                                                  p["adjustments"], p["fees"], p["total"]))
        n += 1
    tot = con.execute("SELECT COALESCE(SUM(fees_cents),0), COALESCE(SUM(adjustments_cents),0) FROM shopify_fees").fetchone()
    return {"kind": "frais shopify", "payouts": n, "fees_cents": tot[0], "adjustments_cents": tot[1]}
