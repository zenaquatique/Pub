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
                    "customer": get(r, "customer")[:80]})
    return out


def import_orders(con, orders: list[dict]) -> dict:
    added = updated = skipped = 0
    for o in orders:
        if o["date"] < config.HISTORY_START:
            skipped += 1
            continue
        oid = "csv:" + o["name"]
        exists = con.execute("SELECT 1 FROM orders WHERE id=?", (oid,)).fetchone()
        # Si la commande est déjà connue via l'API Shopify (même numéro), on ne la double pas.
        if con.execute("SELECT 1 FROM orders WHERE name=? AND id NOT LIKE 'csv:%'", (o["name"],)).fetchone():
            skipped += 1
            continue
        con.execute(
            "INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET paid_date=excluded.paid_date,"
            "gross_cents=excluded.gross_cents,refunded_cents=excluded.refunded_cents",
            (oid, o["name"], o["date"], o["date"], o["gross_cents"], o["refunded_cents"], "paid", o["customer"]))
        con.execute("DELETE FROM refunds WHERE id=?", ("csv:r:" + o["name"],))
        if o["refunded_cents"]:
            # L'export ne donne pas la date du remboursement : imputé à la date de paiement (approximation).
            con.execute("INSERT INTO refunds(id,order_id,date,cents) VALUES(?,?,?,?)",
                        ("csv:r:" + o["name"], oid, o["date"], o["refunded_cents"]))
        updated += bool(exists)
        added += not exists
    return {"added": added, "updated": updated, "skipped": skipped, "orders_in_file": len(orders)}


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
