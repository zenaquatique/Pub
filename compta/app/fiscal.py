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
    "liberatoire_enabled": "1",
    "liberatoire_rate": "1.0",      # % du CA - vente de marchandises
    "abattement": "71",             # % abattement forfaitaire BIC vente
    "plafond_ca": "188700",         # € plafond micro-BIC vente
    "seuil_tva": "85000",           # € seuil franchise de TVA (vente)
    "seuil_tva_majore": "93500",    # € seuil majoré
    "urssaf_frequency": "monthly",
}
NON_OPERATING = {"Cotisations URSSAF", "Impots", "Prelevement personnel"}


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


def summary(con, start: date, end: date) -> dict:
    """Synthèse sur [start, end[."""
    a = (start.isoformat(), end.isoformat())
    s = get_settings(con)
    shop_gross = _sum(con, "SELECT SUM(gross_cents) FROM orders WHERE paid_date>=? AND paid_date<?", a)
    shop_orders = _sum(con, "SELECT COUNT(*) FROM orders WHERE paid_date>=? AND paid_date<?", a)
    refunds = _sum(con, "SELECT SUM(cents) FROM refunds WHERE date>=? AND date<?", a)
    other = _sum(con, "SELECT SUM(amount_cents) FROM transactions WHERE kind='recette' AND amount_cents>0 AND date>=? AND date<?", a)
    ca = shop_gross - refunds + other

    rate = lambda k: float(s[k]) / 100
    cotis = round(ca * rate("cotisation_rate"))
    cfp = round(ca * rate("cfp_rate"))
    cci = round(ca * rate("cci_rate"))
    lib = round(ca * rate("liberatoire_rate")) if s["liberatoire_enabled"] == "1" else 0
    urssaf_total = cotis + cfp + cci

    exp_rows = con.execute(
        "SELECT category, SUM(-amount_cents) c FROM transactions WHERE kind='depense' "
        "AND amount_cents<0 AND date>=? AND date<? GROUP BY category ORDER BY c DESC", a).fetchall()
    expenses = [{"category": r["category"], "cents": r["c"]} for r in exp_rows]
    operating = sum(e["cents"] for e in expenses if e["category"] not in NON_OPERATING)
    unclassified = _sum(con, "SELECT COUNT(*) FROM transactions WHERE category='A classer' AND date>=? AND date<?", a)
    return {
        "start": a[0], "end": a[1],
        "shop_gross": shop_gross, "shop_orders": shop_orders, "refunds": refunds,
        "other_income": other, "ca": ca,
        "cotisations": cotis, "cfp": cfp, "cci": cci, "urssaf_total": urssaf_total,
        "liberatoire": lib, "prelevements_total": urssaf_total + lib,
        "net_after_levies": ca - urssaf_total - lib,
        "expenses": expenses, "operating_expenses": operating,
        "indicative_result": ca - urssaf_total - lib - operating,
        "taxable_base": round(ca * (1 - float(s["abattement"]) / 100)),
        "unclassified": unclassified,
    }


def month_summary(con, year: int, month: int) -> dict:
    return summary(con, *month_range(year, month))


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
           AND t.date>=? AND t.date<? AND t.category NOT IN ('Cotisations URSSAF','Impots','Frais bancaires','Prelevement personnel')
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
    miss = missing_receipts(con, date(today.year, 1, 1), today + timedelta(days=1))
    if miss:
        out.append({"level": "warning", "text": f"{len(miss)} dépense(s) sans justificatif."})
    unc = _sum(con, "SELECT COUNT(*) FROM transactions WHERE category='A classer'", ())
    if unc:
        out.append({"level": "info", "text": f"{unc} transaction(s) à classer."})
    return out
