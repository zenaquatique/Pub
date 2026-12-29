"""Rentabilité de chaque commande : CA encaissé − coût des produits − frais de carte − URSSAF − provision impôt
− expédition/emballage moyens − part de publicité."""
from datetime import date

from . import fiscal, products

SHIP_CATS = ("Frais d'expedition", "Emballages")


def orders_in_month(con, ym: str) -> int:
    """Nombre de commandes d'un mois : rapport mensuel Shopify s'il existe (liste complète), sinon commandes importées."""
    a, b = fiscal.month_range(int(ym[:4]), int(ym[5:7]))
    n = fiscal._sum(con, "SELECT COUNT(*) FROM orders WHERE paid_date>=? AND paid_date<?", (a.isoformat(), b.isoformat()))
    row = con.execute("SELECT orders FROM monthly_sales WHERE month=?", (ym,)).fetchone()
    rep = row[0] if row else 0
    return max(n, rep)


def total_orders(con) -> int:
    months = {r[0] for r in con.execute("SELECT substr(paid_date,1,7) FROM orders WHERE paid_date IS NOT NULL")}
    months |= {r[0] for r in con.execute("SELECT month FROM monthly_sales")}
    return sum(orders_in_month(con, m) for m in months)


def ship_cost_per_order(con) -> tuple[int, str]:
    """Coût moyen d'envoi + emballage par commande : réglage manuel, sinon dépenses réelles ÷ commandes (depuis l'historique)."""
    st = fiscal.get_settings(con)
    if str(st.get("ship_cost_per_order", "")).strip() != "":
        return round(float(st["ship_cost_per_order"]) * 100), "réglage"
    spent = fiscal._sum(con, "SELECT SUM(-amount_cents) FROM transactions WHERE kind='depense' AND category IN (?,?)", SHIP_CATS)
    n = total_orders(con)
    return (round(spent / n), "moyenne réelle") if n and spent > 0 else (0, "inconnu")


def fixed_costs(con, year: int, month: int) -> int:
    """Frais fixes prélevés dans le mois (abonnements, assurance, frais bancaires…) : non répartis sur les commandes."""
    from . import treasury
    cats = [c for k, _, cs in treasury.ENVELOPES if k == "fixe" for c in cs]
    a, b = fiscal.month_range(year, month)
    q = ",".join("?" * len(cats))
    return fiscal._sum(con, f"SELECT SUM(-amount_cents) FROM transactions WHERE kind='depense' AND category IN ({q}) "
                            "AND date>=? AND date<?", (*cats, a.isoformat(), b.isoformat()))


def month_profit(con, year: int, month: int) -> dict:
    a, b = fiscal.month_range(year, month)
    rng = (a.isoformat(), b.isoformat())
    st = fiscal.get_settings(con)
    s = fiscal._settings_for(st, a)
    urssaf_rate = (float(s["cotisation_rate"]) + float(s["cfp_rate"]) + float(s["cci_rate"])) / 100
    tax_rate = float(st.get("tax_provision_pct", 3)) / 100
    fee_pct, fee_fix = float(st["card_fee_pct"]) / 100, round(float(st["card_fee_fixed"]) * 100)
    real_rate = fiscal.fee_rate(con)                      # taux réel des versements Shopify ; None = estimation 1,5 % + 0,25 €
    orders = [dict(r) for r in con.execute("SELECT * FROM orders WHERE paid_date>=? AND paid_date<? ORDER BY paid_date DESC, id DESC", rng)]
    ship, ship_src = ship_cost_per_order(con)
    real_ship = {r[0]: r[1] for r in con.execute("SELECT order_name, SUM(cost_cents) FROM shipments WHERE order_name IS NOT NULL GROUP BY order_name")}
    try:
        pack = round(float(st.get("packaging_per_order") or 0) * 100)
    except ValueError:
        pack = 0
    pub_month = fiscal._sum(con, "SELECT SUM(-amount_cents) FROM transactions WHERE kind='depense' AND category='Publicite' "
                                 "AND date>=? AND date<?", rng)
    n_month = orders_in_month(con, f"{year}-{month:02d}")
    pub_each = round(pub_month / n_month) if n_month else 0
    cat = products.Catalog(con)
    unknown: dict[str, int] = {}
    out = []
    for o in orders:
        lines, cogs, missing = [], 0.0, False
        rows = con.execute("SELECT * FROM order_lines WHERE order_id=? ORDER BY line_no", (o["id"],)).fetchall()
        if not rows:
            missing = True
        for ln in rows:
            p = cat.match(ln["title"])
            unit = products.unit_cost_cents(p) if p else 0.0
            known = bool(p) and (unit > 0 or bool(p["cost_confirmed"]))      # 0 € accepté si saisi volontairement (reproduction)
            if not known:
                u = unknown.setdefault(ln["title"], {"qty": 0, "pid": p["id"] if p else None,
                                                     "sug": (cat.suggest(ln["title"]) or {}).get("id") if not p else None})
                u["qty"] += ln["qty"]
            cost = unit * ln["qty"]
            cogs += cost
            lines.append({"title": ln["title"], "qty": ln["qty"], "price_cents": ln["price_cents"],
                          "product": p["name"] if p else None, "unit_cost_cents": round(unit), "cost_cents": round(cost), "known": known})
        revenue = o["gross_cents"] - o["refunded_cents"]
        card = round(revenue * real_rate) if real_rate is not None else round(revenue * fee_pct) + fee_fix
        urssaf, tax = round(revenue * urssaf_rate), round(revenue * tax_rate)
        o_ship = real_ship[o["name"]] + pack if o["name"] in real_ship else ship   # colis réel + carton ; sinon moyenne (déjà avec emballage)
        net = revenue - round(cogs) - card - urssaf - tax - o_ship - pub_each
        out.append({"id": o["id"], "name": o["name"], "date": o["paid_date"], "customer": o["customer"],
                    "revenue_cents": revenue, "shipping_paid_cents": o["shipping_cents"], "discount_cents": o["discount_cents"],
                    "cogs_cents": round(cogs), "card_cents": card, "urssaf_cents": urssaf, "tax_cents": tax,
                    "ship_cents": o_ship, "ship_real": o["name"] in real_ship, "pack_cents": pack if o["name"] in real_ship else 0, "pub_cents": pub_each, "gross_margin_cents": revenue - round(cogs),
                    "net_cents": net, "net_pct": round(net / revenue * 100, 1) if revenue > 0 else 0,
                    "lines_missing": missing, "unknown_lines": any(not l["known"] for l in lines), "lines": lines})
    tot = lambda k: sum(x[k] for x in out)
    rev = tot("revenue_cents")
    fixed = fixed_costs(con, year, month)
    return {"urssaf_rate": urssaf_rate, "tax_rate": tax_rate, "fixed_cents": fixed, "full_net_cents": tot("net_cents") - fixed,
            "full_net_pct": round((tot("net_cents") - fixed) / rev * 100, 1) if rev else 0,"month": f"{year}-{month:02d}", "orders": out, "count": len(out),
            "revenue_cents": rev, "cogs_cents": tot("cogs_cents"), "gross_margin_cents": tot("gross_margin_cents"),
            "net_cents": tot("net_cents"), "net_pct": round(tot("net_cents") / rev * 100, 1) if rev else 0,
            "avg_net_cents": round(tot("net_cents") / len(out)) if out else 0,
            "loss_count": sum(1 for x in out if x["net_cents"] < 0),
            "ship_cost_cents": ship, "orders_month": n_month, "ship_source": ship_src, "pub_month_cents": pub_month, "pub_each_cents": pub_each,
            "ship_real_count": sum(1 for x in out if x["ship_real"]), "ship_paid_cents": tot("shipping_paid_cents"),
            "ship_real_total_cents": tot("ship_cents"),
            "no_lines": sum(1 for x in out if x["lines_missing"]),
            "unknown_titles": [{"title": t, **u} for t, u in sorted(unknown.items(), key=lambda kv: -kv[1]["qty"])]}
