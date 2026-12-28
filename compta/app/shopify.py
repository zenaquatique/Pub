"""Synchronisation Shopify (Admin REST API, lecture seule) + rapprochement des versements."""
import re
import time
from datetime import date, datetime, timedelta

import httpx

from . import config

API_VERSION = "2025-01"


class ShopifyError(Exception):
    pass


_tok = {"value": None, "exp": 0.0}


def configured() -> bool:
    return bool(config.SHOPIFY_SHOP and (config.SHOPIFY_ACCESS_TOKEN or
                                         (config.SHOPIFY_CLIENT_ID and config.SHOPIFY_CLIENT_SECRET)))


def get_token() -> str:
    """Jeton fixe si fourni ; sinon jeton Dev Dashboard (client credentials, valable 24 h, renouvelé)."""
    if config.SHOPIFY_ACCESS_TOKEN:
        return config.SHOPIFY_ACCESS_TOKEN
    if not configured():
        raise ShopifyError("Shopify non configuré (SHOPIFY_SHOP + SHOPIFY_CLIENT_ID/SHOPIFY_CLIENT_SECRET).")
    if _tok["value"] and time.time() < _tok["exp"]:
        return _tok["value"]
    r = httpx.post(f"https://{config.SHOPIFY_SHOP}/admin/oauth/access_token", timeout=30,
                   data={"grant_type": "client_credentials", "client_id": config.SHOPIFY_CLIENT_ID,
                         "client_secret": config.SHOPIFY_CLIENT_SECRET})
    if r.status_code != 200:
        raise ShopifyError(f"Shopify a refusé l'identifiant/secret ({r.status_code}) : app non installée sur la boutique ?")
    j = r.json()
    _tok["value"], _tok["exp"] = j["access_token"], time.time() + int(j.get("expires_in", 86400)) - 600
    return _tok["value"]


def _client() -> httpx.Client:
    return httpx.Client(headers={"X-Shopify-Access-Token": get_token()}, timeout=60)


def _base() -> str:
    if not configured():
        raise ShopifyError("Shopify non configuré.")
    return f"https://{config.SHOPIFY_SHOP}/admin/api/{API_VERSION}"


def _paginate(client: httpx.Client, url: str, params: dict, key: str):
    while url:
        r = client.get(url, params=params)
        if r.status_code == 403:
            raise ShopifyError("Accès refusé (403) : vérifiez les scopes de l'app Shopify "
                               "(read_orders, read_all_orders, read_shopify_payments_payouts).")
        if r.status_code == 401:
            raise ShopifyError("Jeton Shopify invalide (401).")
        r.raise_for_status()
        yield from r.json().get(key, [])
        m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("link", ""))
        url, params = (m.group(1), None) if m else (None, None)


def _d(iso: str | None) -> str | None:
    """Date locale (Europe/Paris) d'un horodatage Shopify, sans dépendance tz externe."""
    if not iso:
        return None
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(
            ZoneInfo(config.TZ)).date().isoformat()
    except Exception:
        return iso[:10]


def store_order(con, o: dict):
    """Enregistre une commande payée + ses remboursements."""
    status = o.get("financial_status")
    if o.get("test") or status in ("pending", "voided", "authorized", None):
        return
    # Date d'encaissement : première transaction réussie, sinon date de traitement/création.
    paid = None
    for t in o.get("transactions", []) or []:
        if t.get("status") == "success" and t.get("kind") in ("sale", "capture"):
            paid = _d(t.get("processed_at") or t.get("created_at")); break
    paid = paid or _d(o.get("processed_at") or o.get("created_at"))
    gross = round(float(o.get("total_price") or 0) * 100)
    cust = (o.get("customer") or {})
    # Une commande déjà importée par CSV est remplacée par sa version API (pas de doublon).
    con.execute("DELETE FROM orders WHERE id=? ", ("csv:" + str(o.get("name")),))
    con.execute("DELETE FROM refunds WHERE id=?", ("csv:r:" + str(o.get("name")),))
    con.execute(
        "INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) "
        "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,"
        "paid_date=excluded.paid_date,gross_cents=excluded.gross_cents,"
        "refunded_cents=excluded.refunded_cents,status=excluded.status",
        (str(o["id"]), o.get("name"), paid, _d(o.get("created_at")), gross, 0, status,
         f"{cust.get('first_name','')} {cust.get('last_name','')}".strip()))
    ship = sum(round(float(x.get("price") or 0) * 100) for x in o.get("shipping_lines", []) or [])
    con.execute("UPDATE orders SET shipping_cents=?, discount_cents=? WHERE id=?",
                (ship, round(float(o.get("total_discounts") or 0) * 100), str(o["id"])))
    lines = [{"title": li.get("name") or li.get("title") or "", "qty": int(li.get("quantity") or 1),
              "price_cents": round(float(li.get("price") or 0) * 100)} for li in o.get("line_items", []) or []]
    if lines:
        con.execute("DELETE FROM order_lines WHERE order_id=?", (str(o["id"]),))
        for i, ln in enumerate(lines):
            con.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES(?,?,?,?,?)",
                        (str(o["id"]), i, ln["title"], ln["qty"], ln["price_cents"]))
    total_ref = 0
    for rf in o.get("refunds", []) or []:
        cents = sum(round(float(t.get("amount") or 0) * 100)
                    for t in rf.get("transactions", []) or []
                    if t.get("kind") == "refund" and t.get("status") == "success")
        if cents:
            total_ref += cents
            con.execute("INSERT OR REPLACE INTO refunds(id,order_id,date,cents) VALUES(?,?,?,?)",
                        (str(rf["id"]), str(o["id"]), _d(rf.get("created_at")), cents))
    con.execute("UPDATE orders SET refunded_cents=? WHERE id=?", (total_ref, str(o["id"])))


def sync_orders(con, since: str | None = None) -> int:
    since = since or config.HISTORY_START
    n = 0
    with _client() as c:
        params = {"status": "any", "limit": 250, "updated_at_min": f"{since}T00:00:00+01:00",
                  "fields": "id,name,created_at,processed_at,total_price,financial_status,"
                            "cancelled_at,test,customer,refunds,transactions,line_items,total_discounts,shipping_lines"}
        for o in _paginate(c, _base() + "/orders.json", params, "orders"):
            store_order(con, o)
            n += 1
    return n


def sync_payouts(con, since: str | None = None) -> int:
    since = since or config.HISTORY_START
    n = 0
    with _client() as c:
        for p in _paginate(c, _base() + "/shopify_payments/payouts.json",
                           {"date_min": since, "limit": 250}, "payouts"):
            con.execute(
                "INSERT INTO payouts(id,date,amount_cents,status) VALUES(?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status",
                (str(p["id"]), p["date"], round(float(p["amount"]) * 100), p.get("status")))
            n += 1
    return n


def match_payouts(con, tolerance_days: int = 6) -> dict:
    """Associe chaque versement Shopify à un crédit bancaire de même montant, quelques jours après."""
    matched = 0
    for p in con.execute("SELECT * FROM payouts WHERE tx_id IS NULL").fetchall():
        d0 = date.fromisoformat(p["date"])
        row = con.execute(
            "SELECT id FROM transactions WHERE amount_cents=? AND date>=? AND date<=? "
            "AND id NOT IN (SELECT tx_id FROM payouts WHERE tx_id IS NOT NULL) ORDER BY date LIMIT 1",
            (p["amount_cents"], d0.isoformat(), (d0 + timedelta(days=tolerance_days)).isoformat())).fetchone()
        if row:
            con.execute("UPDATE payouts SET tx_id=? WHERE id=?", (row["id"], p["id"]))
            con.execute("UPDATE transactions SET kind='payout',category='Versement Shopify' WHERE id=?", (row["id"],))
            matched += 1
    unmatched = con.execute("SELECT COUNT(*) FROM payouts WHERE tx_id IS NULL").fetchone()[0]
    orphan_credits = con.execute(
        "SELECT COUNT(*) FROM transactions WHERE kind='payout' AND id NOT IN "
        "(SELECT tx_id FROM payouts WHERE tx_id IS NOT NULL)").fetchone()[0]
    return {"matched": matched, "payouts_unmatched": unmatched, "bank_payouts_without_shopify": orphan_credits}


def sync_all(con) -> dict:
    res = {"orders": sync_orders(con)}
    try:
        res["payouts"] = sync_payouts(con)
    except (ShopifyError, httpx.HTTPError) as e:
        res["payouts_error"] = str(e)
    res.update(match_payouts(con))
    return res
