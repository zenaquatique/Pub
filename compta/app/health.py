"""Santé financière : ratios mensuels de la boutique comparés aux repères e-commerce (en % du CA)."""
from . import fiscal, profit, treasury

# métrique : (libellé, sens, seuil « bon », seuil « moyen »)  — sens "min" : plus haut = mieux ; "max" : plus bas = mieux
BENCH = {
    "gross": ("Marge brute", "min", 55, 50, "repère 55–70 %"),
    "marketing": ("Marketing", "max", 25, 30, "repère 15–25 %"),
    "logistics": ("Logistique + paiement", "max", 20, 25, "repère 15–20 %"),
    "net": ("Marge nette", "min", 18, 10, "repère 18–26 %"),
}


def status(key: str, v: float) -> str:
    _, sens, good, mid, _ = BENCH[key]
    if sens == "min":
        return "good" if v >= good else "mid" if v >= mid else "bad"
    return "good" if v <= good else "mid" if v <= mid else "bad"


def month_ratios(con, year: int, month: int) -> dict | None:
    s = fiscal.month_summary(con, year, month, accrual_fees=True)   # frais de carte au taux réel, même pour les ventes pas encore versées
    ca = s["ca"]
    if ca <= 0:
        return None
    by = {"stock": 0, "pub": 0, "logistics": 0, "fixed": 0}
    for e in s["expenses"]:
        if e["category"] in fiscal.NON_OPERATING:      # réinvestissement, prélèvements sociaux… : pas des frais du mois
            continue
        env = treasury._env(e["category"])
        k = {"stock": "stock", "pub": "pub", "logistique": "logistics", "paiement": "logistics", "fixe": "fixed"}.get(env)
        if k:
            by[k] += e["cents"]
    st = fiscal.get_settings(con)
    ym = f"{year}-{month:02d}"
    ship_basis = "banque"
    frm = (st.get("ship_real_from") or "").strip()
    ship_why = ""
    if frm and ym >= frm:                      # expédition d'après les colis réels (Sendcloud) + carton, si TOUS les colis du mois sont importés
        a, b = fiscal.month_range(year, month)
        n_orders, n_missing = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(NOT EXISTS(SELECT 1 FROM shipments s WHERE s.order_name=o.name)),0) "
            "FROM orders o WHERE o.paid_date>=? AND o.paid_date<?", (a.isoformat(), b.isoformat())).fetchone()
        n_parcels = con.execute("SELECT COUNT(*) FROM shipments WHERE kind='colis' AND substr(COALESCE(date,''),1,7)=?", (ym,)).fetchone()[0]
        if not n_orders:
            ship_why = "aucune commande importée"
        elif n_missing and n_parcels < n_orders:
            ship_why = f"{n_missing} commande(s) sur {n_orders} sans colis importé"
        else:
            row = con.execute("SELECT COALESCE(SUM(s.cost_cents),0), COUNT(DISTINCT s.order_name) FROM shipments s LEFT JOIN orders o ON o.name=s.order_name "
                              "WHERE substr(COALESCE(s.date, o.paid_date,''),1,7)=?", (ym,)).fetchone()
            try:
                pack = round(float(st.get("packaging_per_order") or 0) * 100)
            except ValueError:
                pack = 0
            bank_ship = sum(e["cents"] for e in s["expenses"] if treasury._env(e["category"]) == "logistique")
            by["logistics"] += row[0] + pack * (row[1] if not n_missing else n_orders) - bank_ship
            ship_basis = "colis"
    pm = profit.month_profit(con, year, month)
    qty = sum(l["qty"] for o in pm["orders"] for l in o["lines"])
    unk_qty = sum(l["qty"] for o in pm["orders"] for l in o["lines"] if not l["known"])
    why = ""
    if pm["count"] == 0:
        why = "aucune commande importée"
    elif pm["no_lines"]:
        why = f"{pm['no_lines']} commande(s) sans détail d'articles"
    elif qty and unk_qty / qty > 0.10:                 # quelques articles sans coût sont tolérés (≤ 10 % des pièces)
        why = f"{unk_qty} article(s) sur {qty} sans coût connu"
    sold = not why
    cogs = pm["cogs_cents"] if sold else by["stock"]          # stock vendu si le détail des commandes est connu, sinon stock acheté
    tax = round(ca * float(fiscal.get_settings(con).get("tax_provision_pct", 3)) / 100)
    levies = s["prelevements_total"]
    if sold and ship_basis == "colis" and pm["count"]:
        # mois « vendu » + « colis » : on reprend les montants commande par commande (coût réel de chaque colis, frais de carte au taux réel…),
        # pour que ce tableau et le bloc « Commandes » de Rentabilité donnent exactement le même résultat
        o = pm["orders"]
        by["pub"] = sum(x["pub_cents"] for x in o)
        by["logistics"] = sum(x["card_cents"] + x["ship_cents"] for x in o)
        levies = sum(x["urssaf_cents"] for x in o)
        tax = sum(x["tax_cents"] for x in o)
        extra = ca - pm["revenue_cents"]                  # CA qui ne vient pas des commandes Shopify (ex. recette en espèces) : cotisations et impôt aussi
        if extra > 0:
            levies += round(extra * pm["urssaf_rate"])
            tax += round(extra * pm["tax_rate"])
        by["fixed"] = pm["fixed_cents"]
    net = ca - cogs - by["pub"] - by["logistics"] - by["fixed"] - levies - tax
    pct = lambda v: round(v / ca * 100, 1)
    parts = {"ca": ca, "cogs": cogs, "pub": by["pub"], "logistics": by["logistics"], "fixed": by["fixed"], "levies": levies, "tax": tax}
    r = {"month": f"{year}-{month:02d}", "ca_cents": ca, "basis": "vendu" if sold else "acheté", "ship_basis": ship_basis, "ship_why": ship_why, "why_not_sold": why, "cogs_cents": cogs,
         "gross_pct": pct(ca - cogs), "marketing_pct": pct(by["pub"]), "logistics_pct": pct(by["logistics"]),
         "fixed_pct": pct(by["fixed"]), "levies_pct": pct(levies + tax), "net_cents": net, "net_pct": pct(net), "parts_cents": parts}
    r["status"] = {"gross": status("gross", r["gross_pct"]), "marketing": status("marketing", r["marketing_pct"]),
                   "logistics": status("logistics", r["logistics_pct"]), "net": status("net", r["net_pct"])}
    return r


def year_health(con, year: int) -> dict:
    months = [r for m in range(1, 13) if (r := month_ratios(con, year, m))]
    ca = sum(m["ca_cents"] for m in months)
    if not ca:
        return {"year": year, "months": [], "total": None, "bench": {k: {"label": v[0], "note": v[4]} for k, v in BENCH.items()}}
    w = lambda k: round(sum(m[k] * m["ca_cents"] for m in months) / ca, 1)     # moyenne pondérée par le CA
    tot = {"ca_cents": ca, "gross_pct": w("gross_pct"), "marketing_pct": w("marketing_pct"), "logistics_pct": w("logistics_pct"),
           "fixed_pct": w("fixed_pct"), "levies_pct": w("levies_pct"), "net_cents": sum(m["net_cents"] for m in months),
           "net_pct": round(sum(m["net_cents"] for m in months) / ca * 100, 1)}
    tot["status"] = {k: status(k, tot[f"{k}_pct"] if k != "marketing" else tot["marketing_pct"]) for k in ("gross", "marketing", "logistics", "net")}
    # gain annuel si la métrique revenait au repère haut
    tips = []
    for k, key in (("logistics", "logistics_pct"), ("marketing", "marketing_pct")):
        over = tot[key] - BENCH[k][2]
        if over > 0:
            tips.append({"metric": k, "label": BENCH[k][0], "pct": tot[key], "target": BENCH[k][2], "gain_cents": round(ca * over / 100)})
    return {"year": year, "months": months, "total": tot, "tips": tips,
            "bench": {k: {"label": v[0], "note": v[4]} for k, v in BENCH.items()}}
