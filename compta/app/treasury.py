"""Onglet Trésorerie : budget par enveloppe (% du CA du mois précédent), dépenses engagées, prélèvements à venir.

Pour le budget, une dépense compte au mois de la COMMANDE (justificatif daté avant le prélèvement, ou dépense
prévue saisie), pas au mois du prélèvement : on sait ainsi dès la commande ce qu'il reste à dépenser."""
from datetime import date, timedelta

from . import fiscal

ENVELOPES = [  # clé, libellé, catégories
    ("obligatoire", "Charges obligatoires (URSSAF + provision impôt)", ["Cotisations URSSAF", "Impots"]),
    ("stock", "Achat de stock", ["Achats de marchandises"]),
    ("logistique", "Expédition et emballages", ["Frais d'expedition", "Emballages", "Remboursement"]),
    ("paiement", "Frais de paiement Shopify", ["Frais de paiement Shopify", "Frais de paiement (estimes)", "Litiges et ajustements Shopify"]),
    ("pub", "Publicité", ["Publicite"]),
    ("fixe", "Frais fixes et divers", ["Logiciels et abonnements", "Assurance", "Frais bancaires", "Prestations et services",
                                        "Achats de materiel", "Deplacements", "Fournitures", "Autre", "A classer"]),
    ("securite", "Trésorerie de sécurité (à mettre de côté)", []),
    ("remuneration", "Rémunération (bénéfice à te verser)", []),
]
CAT_TO_ENV = {c: k for k, _, cats in ENVELOPES for c in cats}
EFF = ("COALESCE((SELECT MIN(r.doc_date) FROM receipts r WHERE r.tx_id=t.id AND r.doc_date IS NOT NULL "
       "AND r.doc_date<t.date AND julianday(t.date)-julianday(r.doc_date)<=45), t.date)")


def _env(cat: str) -> str:
    return CAT_TO_ENV.get(cat, "fixe")


def match_planned(con):
    """Rattache une dépense prévue au prélèvement bancaire correspondant (même montant, après la commande)."""
    for p in con.execute("SELECT * FROM planned_expenses WHERE tx_id IS NULL").fetchall():
        end = (date.fromisoformat(p["order_date"]) + timedelta(days=60)).isoformat()
        t = con.execute(
            "SELECT id FROM transactions WHERE amount_cents=? AND date>=? AND date<=? AND id NOT IN "
            "(SELECT tx_id FROM planned_expenses WHERE tx_id IS NOT NULL) AND id NOT IN (SELECT tx_id FROM receipts WHERE tx_id IS NOT NULL) "
            "ORDER BY date LIMIT 1", (-p["amount_cents"], p["order_date"], end)).fetchone()
        if t:
            con.execute("UPDATE planned_expenses SET tx_id=? WHERE id=?", (t["id"], p["id"]))


def month_budget(con, year: int, month: int, today: date | None = None) -> dict:
    today = today or date.today()
    match_planned(con)
    st = fiscal.get_settings(con)
    a, b = fiscal.month_range(year, month)
    py, pm = (year, month - 1) if month > 1 else (year - 1, 12)
    cur = fiscal.month_summary(con, year, month)
    prev = fiscal.month_summary(con, py, pm)
    base = prev["ca"] or cur["ca"]            # sans CA le mois d'avant (début d'historique) : CA du mois
    spent: dict[str, dict[str, int]] = {k: {} for k, _, _ in ENVELOPES}
    add = lambda cat, cents: spent[_env(cat)].__setitem__(cat, spent[_env(cat)].get(cat, 0) + cents)
    # 1) dépenses bancaires, au mois de la commande
    for r in con.execute(f"SELECT t.category, SUM(-t.amount_cents) c FROM transactions t WHERE t.kind='depense' "
                         f"AND {EFF}>=? AND {EFF}<? GROUP BY t.category", (a.isoformat(), b.isoformat())):
        if r["category"] not in CAT_TO_ENV or _env(r["category"]) != "paiement":
            add(r["category"], r["c"])
    # 2) frais Shopify (réels ou estimés), calculés par le moteur fiscal
    for e in cur["expenses"]:
        if _env(e["category"]) == "paiement":
            add(e["category"], e["cents"])
    # 3) commandes pas encore prélevées : justificatifs non rattachés et dépenses prévues
    upcoming = []
    for r in con.execute("SELECT * FROM receipts WHERE tx_id IS NULL AND amount_cents>0 AND doc_date>=? AND doc_date<?",
                         (a.isoformat(), b.isoformat())):
        add(r["category"] or "Autre", r["amount_cents"])
    for r in con.execute("SELECT * FROM receipts WHERE tx_id IS NULL AND amount_cents>0 AND doc_date>=?",
                         ((today - timedelta(days=45)).isoformat(),)):
        upcoming.append({"kind": "justificatif", "id": r["id"], "label": f"{r['supplier'] or r['filename']} (commande du {r['doc_date']})",
                         "amount_cents": r["amount_cents"], "date": None, "category": r["category"] or "Autre"})
    for p in con.execute("SELECT * FROM planned_expenses WHERE tx_id IS NULL ORDER BY order_date").fetchall():
        if a.isoformat() <= p["order_date"] < b.isoformat():
            add(p["category"], p["amount_cents"])
        upcoming.append({"kind": "prevu", "id": p["id"], "label": p["label"], "amount_cents": p["amount_cents"],
                         "date": p["debit_date"], "category": p["category"]})
    # 4) URSSAF du mois précédent encore à prélever
    is_cur = (today.year, today.month) == (year, month)
    if is_cur:
        due = prev["urssaf_total"] + prev["liberatoire"]
        paid = -fiscal._sum(con, "SELECT SUM(amount_cents) FROM transactions WHERE category='Cotisations URSSAF' AND date>=? AND date<?",
                            (a.isoformat(), b.isoformat()))
        if due - paid > 0:
            upcoming.append({"kind": "urssaf", "id": None, "label": f"URSSAF {pm:02d}/{py} (à déclarer / prélever)",
                             "amount_cents": due - paid,
                             "date": fiscal.urssaf_due_date(py, pm, st["urssaf_frequency"]).isoformat(), "category": "Cotisations URSSAF"})
    envs = []
    for k, label, _ in ENVELOPES:
        pct = float(st[f"budget_{k}"])
        budget = round(base * pct / 100)
        s = sum(spent[k].values())
        envs.append({"key": k, "label": label, "pct": pct, "budget_cents": budget, "spent_cents": s,
                     "upcoming_cents": 0, "remaining_cents": budget - s, "used_pct": round(s / budget * 100) if budget else 0,
                     "categories": [{"category": c, "cents": v} for c, v in sorted(spent[k].items(), key=lambda kv: -kv[1])]})
    # l'enveloppe « obligatoire » consomme les cotisations dues sur le CA du mois (pas seulement le prélèvement du jour)
    ob = next(e for e in envs if e["key"] == "obligatoire")
    ob["upcoming_cents"] = sum(u["amount_cents"] for u in upcoming if u["kind"] == "urssaf")  # pas encore compté dans « dépensé »
    ob["remaining_cents"] -= ob["upcoming_cents"]
    levies = cur["prelevements_total"]
    operating = sum(e["spent_cents"] for e in envs if e["key"] in ("stock", "logistique", "paiement", "pub", "fixe"))
    return {"month": f"{year}-{month:02d}", "base_ca": base, "base_month": f"{py}-{pm:02d}", "ca_cur": cur["ca"],
            "levies_cur": levies, "envelopes": envs, "upcoming": upcoming,
            "upcoming_total": sum(u["amount_cents"] for u in upcoming),
            "profit_now": cur["ca"] - operating - levies,            # engagé : dépenses commandées + cotisations dues
            "profit_cash": cur["indicative_result"],                 # encaissé : dépenses déjà prélevées seulement
            "operating_cents": operating, "pct_total": sum(e["pct"] for e in envs)}
