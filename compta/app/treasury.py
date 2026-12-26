"""Onglet Trésorerie : budget par enveloppe (% du CA du mois précédent), prélèvements faits et à venir.

Toute dépense compte au mois de son PRÉLÈVEMENT : une commande prélevée en janvier pèse sur le budget de janvier
(date saisie, ou supposée le mois suivant la commande pour un justificatif non encore prélevé)."""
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
FIXED_EUR = {"pub", "fixe"}
MOIS_FR = ["janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"]
VARIABLE = {"obligatoire", "logistique", "paiement"}
CAT_TO_ENV = {c: k for k, _, cats in ENVELOPES for c in cats}
EFF = ("COALESCE((SELECT MIN(r.doc_date) FROM receipts r WHERE r.tx_id=t.id AND r.doc_date IS NOT NULL "
       "AND r.doc_date<t.date AND julianday(t.date)-julianday(r.doc_date)<=45), t.date)")


def _next_ym(y: int, m: int) -> str:
    return f"{y + (m == 12)}-{(m % 12) + 1:02d}"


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
    ppy, ppm = (py, pm - 1) if pm > 1 else (py - 1, 12)
    pprev = fiscal.month_summary(con, ppy, ppm)      # l'URSSAF prélevée en M porte sur le CA de M-2 (déclaré en M-1)
    urssaf_due = pprev["urssaf_total"] + pprev["liberatoire"]
    # base du budget : moyenne du CA des 3 derniers mois (lisse les mois faibles ou forts) ; sans historique : CA du mois
    ys, ms_ = year, month
    last3 = []
    for _ in range(3):
        ms_ -= 1
        if ms_ == 0:
            ys, ms_ = ys - 1, 12
        last3.append(fiscal.month_summary(con, ys, ms_)["ca"])
    nz = [c for c in last3 if c > 0]
    avg = round(sum(nz) / len(nz)) if nz else cur["ca"]
    base = min(avg, last3[0]) if last3[0] > 0 else avg      # prudence : jamais plus que le dernier mois, pour ne pas finir dans le rouge
    if (year, month) < (today.year, today.month) and cur["ca"] > 0:
        base = cur["ca"]            # mois terminé : on compare au CA réellement fait ce mois-là
    spent: dict[str, dict[str, int]] = {k: {} for k, _, _ in ENVELOPES}
    add = lambda cat, cents: spent[_env(cat)].__setitem__(cat, spent[_env(cat)].get(cat, 0) + cents)
    # 1) dépenses bancaires, au mois du prélèvement
    for r in con.execute("SELECT t.category, SUM(-t.amount_cents) c FROM transactions t WHERE t.kind='depense' "
                         "AND t.date>=? AND t.date<? GROUP BY t.category", (a.isoformat(), b.isoformat())):
        if r["category"] not in CAT_TO_ENV or _env(r["category"]) != "paiement":
            add(r["category"], r["c"])
    # 2) frais Shopify (réels ou estimés), calculés par le moteur fiscal
    for e in cur["expenses"]:
        if _env(e["category"]) == "paiement":
            add(e["category"], e["cents"])
    # 3) commandes pas encore prélevées : comptées au mois de leur prélèvement (prévu ou supposé le mois suivant la commande)
    upcoming = []
    this_ym, today_ym = f"{year}-{month:02d}", f"{today.year}-{today.month:02d}"
    for r in con.execute("SELECT * FROM receipts WHERE tx_id IS NULL AND amount_cents>0 AND doc_date>=?",
                         ((today - timedelta(days=45)).isoformat(),)):
        dm = max(_next_ym(int(r["doc_date"][:4]), int(r["doc_date"][5:7])), today_ym)
        upcoming.append({"kind": "justificatif", "id": r["id"], "label": f"{r['supplier'] or r['filename']} (commande du {r['doc_date']})",
                         "amount_cents": r["amount_cents"], "date": None, "debit_month": dm, "category": r["category"] or "Autre"})
    for p in con.execute("SELECT * FROM planned_expenses WHERE tx_id IS NULL ORDER BY order_date").fetchall():
        dm = (p["debit_date"] or "")[:7] or _next_ym(int(p["order_date"][:4]), int(p["order_date"][5:7]))
        upcoming.append({"kind": "prevu", "id": p["id"], "label": p["label"], "amount_cents": p["amount_cents"],
                         "date": p["debit_date"], "debit_month": max(dm, today_ym), "category": p["category"]})
    for u in upcoming:
        if u["debit_month"] == this_ym:
            add(u["category"], u["amount_cents"])
    # 4) URSSAF du mois précédent encore à prélever
    is_cur = (today.year, today.month) == (year, month)
    if (year, month) >= (today.year, today.month):
        paid = -fiscal._sum(con, "SELECT SUM(amount_cents) FROM transactions WHERE category='Cotisations URSSAF' AND date>=? AND date<?",
                            (a.isoformat(), b.isoformat()))
        if urssaf_due - paid > 0:
            upcoming.append({"kind": "urssaf", "id": None, "label": f"URSSAF {ppm:02d}/{ppy} (prélevée début {MOIS_FR[month - 1]})",
                             "amount_cents": urssaf_due - paid, "date": date(year, month, 9).isoformat(),
                             "debit_month": f"{year}-{month:02d}", "category": "Cotisations URSSAF"})
    envs = []
    for k, label, _ in ENVELOPES:
        if k in FIXED_EUR:     # pub et frais fixes : montant stable en euros, indépendant du CA
            budget = round(float(st[f"budget_{k}_eur"]) * 100)
            pct = round(budget / base * 100, 1) if base else 0.0
        elif k == "obligatoire":   # URSSAF exacte (CA de M-2) + provision d'impôt en % du CA de référence
            budget = urssaf_due + round(base * float(st["budget_impot"]) / 100)
            pct = round(12.415 + float(st["budget_impot"]), 1)    # taux théorique affiché ; le budget réel suit le CA de M-2
        else:
            pct = float(st[f"budget_{k}"])
            budget = round(base * pct / 100)
        s = sum(spent[k].values())
        envs.append({"key": k, "label": label, "pct": pct, "budget_cents": budget, "spent_cents": s,
                     "upcoming_cents": 0, "remaining_cents": budget - s, "used_pct": round(s / budget * 100) if budget else 0, "fixed_eur": k in FIXED_EUR,
                     "categories": [{"category": c, "cents": v} for c, v in sorted(spent[k].items(), key=lambda kv: -kv[1])]})
    # l'enveloppe « obligatoire » consomme les cotisations dues sur le CA du mois (pas seulement le prélèvement du jour)
    ob = next(e for e in envs if e["key"] == "obligatoire")
    ob["upcoming_cents"] = sum(u["amount_cents"] for u in upcoming if u["kind"] == "urssaf")  # pas encore compté dans « dépensé »
    ob["remaining_cents"] -= ob["upcoming_cents"]
    # frais variables (URSSAF, expédition, paiement) : subis, pas pilotables → jamais « dépassés » ; leur dérive réduit le stock
    for e in envs:
        if e["key"] in VARIABLE:
            used = e["spent_cents"] + (e["upcoming_cents"] or 0)
            e["variable"] = True
            e["effective_cents"] = max(e["budget_cents"], used)     # ce que le stock doit réellement laisser à ce poste
            e["remaining_cents"] = e["budget_cents"] - used
            e["used_pct"] = round(used / e["budget_cents"] * 100) if e["budget_cents"] else 0
    stock = next(e for e in envs if e["key"] == "stock")
    rest = base - sum(e.get("effective_cents", e["budget_cents"]) for e in envs if e["key"] != "stock")
    floor = round(base * float(st["stock_min_pct"]) / 100)
    stock["budget_cents"] = max(rest, floor, 0)            # le stock = ce qu'il reste, jamais sous le minimum voulu
    shortfall = max(stock["budget_cents"] - rest, 0)       # ce qui manque pour tenir ce minimum avec les autres postes
    stock["pct"] = round(stock["budget_cents"] / base * 100, 1) if base else stock["pct"]
    stock["remaining_cents"] = stock["budget_cents"] - stock["spent_cents"]
    stock["used_pct"] = round(stock["spent_cents"] / stock["budget_cents"] * 100) if stock["budget_cents"] else 0
    levies = cur["prelevements_total"]
    operating = sum(e["spent_cents"] for e in envs if e["key"] in ("stock", "logistique", "paiement", "pub", "fixe"))
    next_ym = _next_ym(year, month)
    pay = [u for u in upcoming if u["kind"] != "urssaf"]    # l'URSSAF du mois d'avant n'est pas un coût de ce mois (cotisations déjà au calcul)
    up_this = sum(u["amount_cents"] for u in pay if u["debit_month"] == this_ym)
    up_next = sum(u["amount_cents"] for u in pay if u["debit_month"] == next_ym)
    up_later = sum(u["amount_cents"] for u in pay if u["debit_month"] > next_ym)
    ytd = fiscal.summary(con, date(today.year, 1, 1), date(today.year + 1, 1, 1))["indicative_result"]
    engaged_all = sum(u["amount_cents"] for u in pay)       # tout ce qui est commandé et pas encore prélevé, quel que soit le mois
    # --- argent réellement disponible : solde saisi − obligations − commandes engagées, réparti sur les enveloppes
    cash = None
    if str(st.get("cash_balance", "")).strip() != "":
        cash = round(float(st["cash_balance"]) * 100)
        owed = sum(u["amount_cents"] for u in upcoming if u["kind"] == "urssaf") + (levies if is_cur else 0)
        free = cash - owed - engaged_all
        free_pos = max(free, 0)
        flex = [e for e in envs if e["key"] != "obligatoire"]
        want = {e["key"]: max(e["remaining_cents"], 0) for e in flex}
        tot = sum(want.values())
        k = min(1.0, free_pos / tot) if tot else 0.0
        for e in envs:
            if e["key"] == "obligatoire":
                e["available_cents"] = max(min(cash, owed), 0)    # ce qu'il faut garder pour l'URSSAF et les cotisations
            else:
                e["available_cents"] = round(want[e["key"]] * k)
        cash = {"balance_cents": cash, "date": st.get("cash_balance_date", ""), "owed_cents": owed, "engaged_cents": engaged_all,
                "free_cents": free, "unassigned_cents": max(free_pos - sum(e["available_cents"] for e in flex), 0)}
    return {"month": f"{year}-{month:02d}", "next_month": next_ym, "base_ca": base, "cash": cash, "shortfall_cents": shortfall, "impot_pct": float(st["budget_impot"]),
            "general_year": today.year, "profit_year": ytd, "engaged_all_cents": engaged_all,
            "profit_general": ytd - engaged_all,                              # bénéfice de l'année une fois tout ce qui est engagé payé
            "profit_final_month": cur["indicative_result"] - up_this,        # une fois tout ce qui sera prélevé CE mois retiré
            "profit_next_start": -up_next,                                    # le mois prochain démarre avec ces prélèvements déjà engagés
            "upcoming_this_cents": up_this, "upcoming_next_cents": up_next, "upcoming_later_cents": up_later, "base_month": f"{py}-{pm:02d}", "ca_cur": cur["ca"],
            "levies_cur": levies, "envelopes": envs, "upcoming": upcoming,
            "upcoming_total": sum(u["amount_cents"] for u in upcoming),
            "profit_now": cur["ca"] - operating - levies,            # engagé : dépenses commandées + cotisations dues
            "profit_cash": cur["indicative_result"],                 # encaissé : dépenses déjà prélevées seulement
            "operating_cents": operating, "pct_total": round(sum(e["pct"] for e in envs), 1)}
