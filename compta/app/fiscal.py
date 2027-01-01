"""Calculs micro-entreprise (vente de marchandises, BIC, franchise de TVA).

Principe : le chiffre d'affaires déclaré est le CA *encaissé* (brut, avant
frais Shopify/bancaires, car aucune charge n'est déductible en micro).
- Commandes Shopify : montant payé à la date de paiement, moins remboursements
  à leur date.
- Autres recettes : transactions bancaires de type « recette » (hors versements
  Shopify, qui ne sont que le virement de ces mêmes commandes).

Les taux sont des PARAMÈTRES (table settings) à vérifier chaque année sur
autoentrepreneur.urssaf.fr : ils changent par décret.
"""
import calendar
from datetime import date, timedelta

DEFAULTS = {
    "cotisation_rate": "12.3",      # % du CA - vente de marchandises
    "cfp_rate": "0.1",              # % contribution formation professionnelle
    "cci_rate": "0.015",            # % taxe pour frais de chambre (commerçant)
    "liberatoire_enabled": "0",     # Owen n'a PAS opté pour le versement libératoire (récap URSSAF nov. 2026)
    "liberatoire_rate": "1.0",      # % du CA - vente de marchandises
    "abattement": "71",             # % abattement forfaitaire BIC vente
    "plafond_ca": "188700",         # € plafond micro-BIC vente
    "seuil_tva": "85000",           # € seuil franchise de TVA (vente)
    "seuil_tva_majore": "93500",    # € seuil majoré
    "urssaf_frequency": "monthly",
    "card_fee_pct": "1.5",          # % frais de paiement carte (Shopify Payments), estimés sur le CA
    "card_fee_fixed": "0.25",       # € fixes par commande
    "count_shopify_adjustments": "0",  # 1 = compter les ajustements de versement Shopify en charge (0 : remboursements déjà dans le CA)
    "urssaf_rounding": "1",         # 1 = arrondi à l'euro comme l'URSSAF, 0 = au centime
    # Budget mensuel en % du CA du mois précédent (somme = 100)
    "budget_obligatoire": "15.5", "budget_stock": "30", "budget_logistique": "18", "budget_paiement": "2",
    "budget_pub": "20", "budget_fixe": "5", "budget_securite": "4.5", "budget_remuneration": "5", "tax_provision_pct": "3", "ship_cost_per_order": "", "packaging_per_order": "1.73", "ship_real_from": "2026-01", "cash_balance": "", "cash_balance_date": "",
    "acre_end": "2026-03-31",       # fin de l'ACRE (AAAA-MM-JJ, vide = pas d'ACRE)
    "acre_cotisation_rate": "6.15", # % cotisations pendant l'ACRE (50 % du taux normal)
}
COGS = {"Achats de marchandises", "Frais d'expedition", "Emballages"}  # coût direct des produits vendus
# catégories qui désignent un mouvement entre ses propres comptes : le type passe automatiquement en « ignore »
INTERNAL_CATEGORIES = {"Virement interne", "Prelevement personnel"}
# hors dépenses d'exploitation : « Reinvestissement » = achat de matériel payé sur la trésorerie (ne change ni frais fixes ni net, seulement l'argent disponible)
NON_OPERATING = {"Cotisations URSSAF", "Impots", "Prelevement personnel", "Virement interne", "Reinvestissement"}


def get_settings(con) -> dict:
    s = dict(DEFAULTS)
    for r in con.execute("SELECT key,value FROM settings"):
        s[r["key"]] = r["value"]
    return s


def month_range(year: int, month: int):
    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return start, end


def _sum(con, sql, args):
    return con.execute(sql, args).fetchone()[0] or 0


def _levies_month(con, ca: int, s: dict, month_start: date) -> dict:
    """Prélèvements d'un mois : montant réellement déclaré à l'URSSAF s'il est saisi, sinon calcul par les taux."""
    row = con.execute("SELECT total_cents FROM urssaf_declared WHERE month=?", (month_start.isoformat()[:7],)).fetchone()
    lev = _levies(ca, s)
    if row:
        t = row["total_cents"]
        lev = {**lev, "cotisations": t, "cfp": 0, "cci": 0, "urssaf_total": t, "prelevements_total": t + lev["liberatoire"]}
    return lev


def _settings_for(s: dict, month_start: date) -> dict:
    """Réglages applicables à un mois : taux de cotisations réduit pendant l'ACRE."""
    end = s.get("acre_end", "")
    if end and month_start.isoformat() <= end:
        return {**s, "cotisation_rate": s["acre_cotisation_rate"]}
    return s


def _half_up(x: float) -> int:
    return int(x + 0.5)


def _levies(ca: int, s: dict) -> dict:
    """Prélèvements d'un mois. Comme sur le récapitulatif URSSAF : CA arrondi à l'euro, puis chaque
    composante (cotisations, CFP, CCI, libératoire) arrondie à l'euro. Réglage urssaf_rounding=0 : au centime."""
    rate = lambda k: float(s[k]) / 100
    if s.get("urssaf_rounding", "1") == "1":
        ca_e = _half_up(ca / 100)
        f = lambda k: _half_up(ca_e * rate(k)) * 100
    else:
        f = lambda k: round(ca * rate(k))
    cotis, cfp, cci = (f(k) for k in ("cotisation_rate", "cfp_rate", "cci_rate"))
    lib = f("liberatoire_rate") if s["liberatoire_enabled"] == "1" else 0
    return {"cotisations": cotis, "cfp": cfp, "cci": cci, "urssaf_total": cotis + cfp + cci,
            "liberatoire": lib, "prelevements_total": cotis + cfp + cci + lib}


def fee_rate(con) -> float | None:
    """Taux réel de frais Shopify Payments (frais retenus ÷ ventes encaissées), d'après les versements importés.
    None si l'historique est trop mince (moins de 1 000 € de ventes couvertes) : on garde alors l'estimation 1,5 % + 0,25 €."""
    r = con.execute("SELECT COALESCE(SUM(fees_cents),0), COALESCE(SUM(charges_cents),0) FROM shopify_fees "
                    "WHERE charges_cents>0 AND status NOT IN ('scheduled','in_transit')").fetchone()
    return r[0] / r[1] if r[1] >= 100000 and r[0] > 0 else None


def _month_core(con, start: date, end: date, accrual_fees: bool = False) -> dict:
    """Un mois : CA = commandes Shopify (brut) ; à défaut, estimation par les versements
    Stripe/PayPal reçus en banque (nets de frais, donc légèrement sous-évalués)."""
    a = (start.isoformat(), end.isoformat())
    shop_gross = _sum(con, "SELECT SUM(gross_cents) FROM orders WHERE paid_date>=? AND paid_date<?", a)
    shop_orders = _sum(con, "SELECT COUNT(*) FROM orders WHERE paid_date>=? AND paid_date<?", a)
    refunds = _sum(con, "SELECT SUM(cents) FROM refunds WHERE date>=? AND date<?", a)
    other = _sum(con, "SELECT SUM(amount_cents) FROM transactions WHERE kind='recette' AND amount_cents>0 AND date>=? AND date<?", a)
    proxy_src = _sum(con, "SELECT SUM(amount_cents) FROM transactions WHERE kind='payout' AND amount_cents>0 AND date>=? AND date<?", a)
    # Source du CA, par ordre de priorité : commandes importées > rapport mensuel Shopify > versements Stripe/PayPal.
    ms = None
    if end == month_range(start.year, start.month)[1]:  # le rapport n'a de sens que sur un mois complet
        ms = con.execute("SELECT total_cents, orders FROM monthly_sales WHERE month=?", (start.isoformat()[:7],)).fetchone()
    from_report = shop_orders == 0 and shop_gross == 0 and ms is not None
    use_proxy = shop_orders == 0 and shop_gross == 0 and ms is None and proxy_src > 0
    if from_report:
        sales, shop_orders = ms["total_cents"], ms["orders"]  # déjà net des annulations de ventes
    else:
        sales = proxy_src if use_proxy else shop_gross - refunds
    exp = {r["category"]: r["c"] for r in con.execute(
        "SELECT category, SUM(-amount_cents) c FROM transactions WHERE kind='depense' "
        "AND date>=? AND date<? GROUP BY category", a)}  # les remboursements (crédits « dépense ») viennent en déduction
    # Règlement Amex dont on n'a pas le détail : compté tel quel (estimation). Dès que le relevé détaillé
    # est importé, il est rapproché du prélèvement et celui-ci passe en « ignoré ».
    for r in con.execute("SELECT category, SUM(-amount_cents) c FROM transactions WHERE kind='settlement' "
                         "AND amount_cents<0 AND date>=? AND date<? GROUP BY category", a):
        exp[r["category"]] = exp.get(r["category"], 0) + r["c"]
    # Frais de paiement : retenus par Shopify Payments avant le virement, donc absents de la banque.
    # Frais RÉELS si l'export des versements est importé pour ce mois ; sinon estimation (1,5 % + 0,25 €).
    real = con.execute("SELECT COUNT(*) n, COALESCE(SUM(fees_cents),0) f, COALESCE(SUM(adjustments_cents),0) a "
                       "FROM shopify_fees WHERE date>=? AND date<?", a).fetchone()
    rate = fee_rate(con) if accrual_fees else None
    if rate is not None and sales > 0 and not use_proxy:
        # frais au prorata des ventes du mois (taux réel des versements), même pour les ventes pas encore versées par Shopify
        exp["Frais de paiement Shopify"] = exp.get("Frais de paiement Shopify", 0) + round(sales * rate)
        if real["a"] and get_settings(con)["count_shopify_adjustments"] == "1":
            exp["Litiges et ajustements Shopify"] = exp.get("Litiges et ajustements Shopify", 0) - real["a"]
    elif real["n"]:
        if real["f"]:
            exp["Frais de paiement Shopify"] = exp.get("Frais de paiement Shopify", 0) + real["f"]
        if real["a"] and get_settings(con)["count_shopify_adjustments"] == "1":  # litiges / contestations / ajustements débités par Shopify (négatifs)
            exp["Litiges et ajustements Shopify"] = exp.get("Litiges et ajustements Shopify", 0) - real["a"]
    elif sales > 0 and not use_proxy:  # inutile si le CA est estimé d'après les versements, déjà nets de frais
        st = get_settings(con)
        fee = round(sales * float(st["card_fee_pct"]) / 100) + round(shop_orders * float(st["card_fee_fixed"]) * 100)
        if fee:
            exp["Frais de paiement (estimes)"] = exp.get("Frais de paiement (estimes)", 0) + fee
    return {"shop_gross": shop_gross if not from_report else sales, "shop_orders": shop_orders, "refunds": refunds,
            "other_income": other, "bank_estimate": proxy_src if use_proxy else 0,
            "estimated_months": [start.isoformat()[:7]] if use_proxy else [],
            "sales": sales, "expenses": exp,
            "unclassified": _sum(con, "SELECT COUNT(*) FROM transactions WHERE category='A classer' AND date>=? AND date<?", a)}


def summary(con, start: date, end: date, accrual_fees: bool = False) -> dict:
    """Synthèse sur [start, end[ (somme de mois civils complets)."""
    s = get_settings(con)
    cores, starts, cur = [], [], start
    while cur < end:
        nxt = month_range(cur.year, cur.month)[1]
        cores.append(_month_core(con, cur, min(nxt, end), accrual_fees))
        starts.append(cur)
        cur = nxt
    tot = {k: sum(c[k] for c in cores) for k in
           ("shop_gross", "shop_orders", "refunds", "other_income", "bank_estimate", "sales", "unclassified")}
    est = [m for c in cores for m in c["estimated_months"]]
    exp: dict[str, int] = {}
    for c in cores:
        for k, v in c["expenses"].items():
            exp[k] = exp.get(k, 0) + v
    expenses = [{"category": k, "cents": v} for k, v in sorted(exp.items(), key=lambda kv: -kv[1])]
    ca = tot["sales"] + tot["other_income"]
    levs = [_levies_month(con, c["sales"] + c["other_income"], _settings_for(s, d), d) for c, d in zip(cores, starts)]
    lev = {k: sum(l[k] for l in levs) for k in levs[0]} if levs else _levies(0, s)
    operating = sum(e["cents"] for e in expenses if e["category"] not in NON_OPERATING)
    cogs = sum(e["cents"] for e in expenses if e["category"] in COGS)
    return {
        "cogs": cogs, "gross_margin": ca - cogs,
        "start": start.isoformat(), "end": end.isoformat(), **tot, "ca": ca, **lev,
        "estimated_months": est, "ca_is_estimate": bool(est),
        "net_after_levies": ca - lev["urssaf_total"] - lev["liberatoire"],
        "expenses": expenses, "operating_expenses": operating,
        "indicative_result": ca - lev["prelevements_total"] - operating,
        "taxable_base": round(ca * (1 - float(s["abattement"]) / 100)),
    }


def month_summary(con, year: int, month: int, accrual_fees: bool = False) -> dict:
    return summary(con, *month_range(year, month), accrual_fees=accrual_fees)


def year_summary(con, year: int) -> dict:
    s = summary(con, date(year, 1, 1), date(year + 1, 1, 1))
    s["months"] = [month_summary(con, year, m) for m in range(1, 13)]
    st = get_settings(con)
    s["plafond"] = float(st["plafond_ca"]) * 100
    s["seuil_tva"] = float(st["seuil_tva"]) * 100
    s["seuil_tva_majore"] = float(st["seuil_tva_majore"]) * 100
    return s


def missing_receipts(con, start: date, end: date):
    """Dépenses bancaires sans justificatif rattaché (hors prélèvements sociaux/fiscaux)."""
    rows = con.execute(
        """SELECT t.* FROM transactions t WHERE t.kind='depense' AND t.amount_cents<0
           AND t.date>=? AND t.date<? AND t.category NOT IN ('Cotisations URSSAF','Impots','Frais bancaires','Prelevement personnel','Virement interne','Assurance')
           AND NOT EXISTS (SELECT 1 FROM receipts r WHERE r.tx_id=t.id)
           ORDER BY t.date""", (start.isoformat(), end.isoformat())).fetchall()
    return [dict(r) for r in rows]


def urssaf_due_date(year: int, month: int, frequency: str = "monthly") -> date:
    """Mensuel : fin du mois suivant. Trimestriel : fin du mois suivant le trimestre."""
    if frequency == "quarterly":
        q_end = ((month - 1) // 3 + 1) * 3
        y, m = (year, q_end + 1) if q_end < 12 else (year + 1, 1)
    else:
        y, m = (year, month + 1) if month < 12 else (year + 1, 1)
    return date(y, m, calendar.monthrange(y, m)[1])


def alerts(con, today: date) -> list[dict]:
    """Alertes affichées sur le tableau de bord."""
    out = []
    st = get_settings(con)
    py, pm = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    due = urssaf_due_date(py, pm, st["urssaf_frequency"])
    key = f"declared:{py}-{pm:02d}"
    declared = con.execute("SELECT 1 FROM settings WHERE key=?", (key,)).fetchone()
    if not declared and st["urssaf_frequency"] == "monthly":
        days = (due - today).days
        ms = month_summary(con, py, pm)
        lvl = "danger" if days < 0 else "warning" if days <= 7 else "info"
        out.append({"level": lvl, "key": "urssaf",
                    "text": f"Déclaration URSSAF {pm:02d}/{py} à faire avant le {due:%d/%m/%Y} "
                            f"(CA {ms['ca']/100:.2f} €, à payer {ms['prelevements_total']/100:.2f} €).",
                    "declare_key": key})
    ys = summary(con, date(today.year, 1, 1), date(today.year + 1, 1, 1))
    for name, k in (("plafond micro-BIC", "plafond_ca"), ("seuil de franchise de TVA", "seuil_tva")):
        limit = float(st[k]) * 100
        pct = ys["ca"] / limit * 100 if limit else 0
        if pct >= 90:
            out.append({"level": "danger", "text": f"CA {today.year} à {pct:.0f} % du {name}."})
        elif pct >= 70:
            out.append({"level": "warning", "text": f"CA {today.year} à {pct:.0f} % du {name}."})
    if ys["estimated_months"]:
        out.append({"level": "info", "text": "CA estimé d'après les versements Stripe/PayPal (nets de frais) pour : "
                    + ", ".join(ys["estimated_months"]) + ". Importez l'export des commandes Shopify pour le CA exact."})
    miss = missing_receipts(con, date(today.year, 1, 1), today + timedelta(days=1))
    if miss:
        out.append({"level": "warning", "text": f"{len(miss)} dépense(s) sans justificatif."})
    unc = _sum(con, "SELECT COUNT(*) FROM transactions WHERE category='A classer'", ())
    if unc:
        out.append({"level": "info", "text": f"{unc} transaction(s) à classer."})
    return out


def urssaf_tracking(con, year: int) -> dict:
    """Dû (CA du mois) contre payé (débits 'Cotisations URSSAF' vus en banque), mois par mois."""
    st = get_settings(con)
    rows, due_cum, paid_cum = [], 0, 0
    for m in range(1, 13):
        ms = month_summary(con, year, m)
        a, b = month_range(year, m)
        paid = -_sum(con, "SELECT SUM(amount_cents) FROM transactions WHERE category='Cotisations URSSAF' AND date>=? AND date<?",
                     (a.isoformat(), b.isoformat()))
        due_cum += ms["prelevements_total"]
        paid_cum += paid
        dec = con.execute("SELECT total_cents FROM urssaf_declared WHERE month=?", (f"{year}-{m:02d}",)).fetchone()
        rows.append({"month": f"{year}-{m:02d}", "ca": ms["ca"], "due": ms["prelevements_total"],
                     "declared_cents": dec["total_cents"] if dec else None,
                     "due_date": urssaf_due_date(year, m, st["urssaf_frequency"]).isoformat(),
                     "declared": bool(con.execute("SELECT 1 FROM settings WHERE key=?", (f"declared:{year}-{m:02d}",)).fetchone()),
                     "paid": paid, "due_cum": due_cum, "paid_cum": paid_cum})
    pays = [dict(r) for r in con.execute(
        "SELECT date,label,account,amount_cents FROM transactions WHERE category='Cotisations URSSAF' AND date>=? AND date<? ORDER BY date",
        (f"{year}-01-01", f"{year + 1}-01-01"))]
    return {"year": year, "months": rows, "payments": pays}
