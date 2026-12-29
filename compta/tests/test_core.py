import io
from datetime import date

import pyotp
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app import bank, db, fiscal, main, products, profit, receipts, reports, security, shopify, shopify_csv

BP_CSV = """Compte;12345
Date de comptabilisation;Libelle simplifie;Libelle operation;Reference;Informations complementaires;Type operation;Categorie;Sous categorie;Debit;Credit;Date operation;Date de valeur;Pointage operation
05/01/2026;VIR SHOPIFY;VIR SHOPIFY PAYMENTS PAYOUT;REF1;;Virement;;;;1 234,56;05/01/2026;05/01/2026;0
07/01/2026;CB OVH;CB OVH SAS FACTURE;REF2;;Carte;;;-24,00;;07/01/2026;07/01/2026;0
08/01/2026;CB INCONNU;CB MACHIN TRUC;REF3;;Carte;;;13,50;;08/01/2026;08/01/2026;0
08/01/2026;CB INCONNU;CB MACHIN TRUC;REF3;;Carte;;;13,50;;08/01/2026;08/01/2026;0
"""


@pytest.fixture()
def con():
    db.init()
    with db.db() as c:
        for t in ("transactions", "orders", "refunds", "payouts", "receipts", "settings", "reports", "monthly_sales", "amex_statements", "shopify_fees", "urssaf_declared", "planned_expenses", "order_lines", "shipments"):
            c.execute(f"DELETE FROM {t}")
        c.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                      [("acre_end", ""), ("liberatoire_enabled", "1"), ("card_fee_pct", "0"), ("card_fee_fixed", "0"), ("urssaf_rounding", "0")])  # sauf tests dédiés  # pas d'ACRE sauf test dédié
        yield c


def test_parse_bp_csv():
    rows = bank.parse_csv(BP_CSV)
    assert len(rows) == 4
    assert rows[0]["amount_cents"] == 123456 and rows[0]["date"] == "2026-01-05"
    assert rows[1]["amount_cents"] == -2400 and rows[2]["amount_cents"] == -1350


def test_import_dedupe_and_categorize(con):
    rows = bank.parse_csv(BP_CSV)
    r = bank.import_rows(con, rows)
    assert r["added"] == 4  # deux lignes identiques le même jour = deux opérations réelles
    assert bank.import_rows(con, rows)["added"] == 0  # réimport = aucun doublon
    kinds = {t["label"][:12]: (t["category"], t["kind"]) for t in con.execute("SELECT * FROM transactions")}
    assert kinds["VIR SHOPIFY "] == ("Versement Shopify", "payout")
    assert any(v == ("Logiciels et abonnements", "depense") for v in kinds.values())


def test_history_start_filter(con):
    r = bank.import_rows(con, [{"date": "2025-12-31", "label": "X", "amount_cents": -100}])
    assert r["before_history_start"] == 1


def test_ofx():
    ofx = "<OFX><STMTTRN><TRNAMT>-12.50<DTPOSTED>20260110<NAME>CB TEST<MEMO>abc</STMTTRN></OFX>"
    assert bank.parse_ofx(ofx) == [{"date": "2026-01-10", "label": "CB TEST abc", "amount_cents": -1250}]


def _order(i, price, paid, refunds=()):
    return {"id": i, "name": f"#{i}", "total_price": price, "financial_status": "paid",
            "created_at": paid + "T10:00:00+01:00", "processed_at": paid + "T10:00:00+01:00",
            "transactions": [{"kind": "sale", "status": "success", "processed_at": paid + "T10:00:00+01:00"}],
            "refunds": list(refunds), "customer": {"first_name": "A", "last_name": "B"}}


def test_revenue_and_levies(con):
    shopify.store_order(con, _order(1, "100.00", "2026-01-10"))
    shopify.store_order(con, _order(2, "50.00", "2026-01-20", [
        {"id": 9, "created_at": "2026-02-02T09:00:00+01:00",
         "transactions": [{"kind": "refund", "status": "success", "amount": "20.00"}]}]))
    shopify.store_order(con, {**_order(3, "10.00", "2026-01-21"), "financial_status": "pending"})
    jan = fiscal.month_summary(con, 2026, 1)
    assert jan["ca"] == 15000 and jan["shop_orders"] == 2
    assert jan["cotisations"] == 1845  # 12,3 % de 150 €
    assert jan["liberatoire"] == 150
    assert fiscal.month_summary(con, 2026, 2)["ca"] == -2000  # remboursement imputé à son mois


def test_payout_not_double_counted_and_matched(con):
    bank.import_rows(con, bank.parse_csv(BP_CSV))
    con.execute("INSERT INTO payouts(id,date,amount_cents,status) VALUES('p1','2026-01-03',123456,'paid')")
    res = shopify.match_payouts(con)
    assert res["matched"] == 1 and res["payouts_unmatched"] == 0
    assert fiscal.month_summary(con, 2026, 1)["other_income"] == 0


def _pdf(text):
    b = io.BytesIO()
    c = canvas.Canvas(b)
    for i, line in enumerate(text.split("\n")):
        c.drawString(50, 780 - 16 * i, line)
    c.save()
    return b.getvalue()


def test_receipt_heuristic_and_match(con):
    bank.import_rows(con, bank.parse_csv(BP_CSV))
    raw = _pdf("OVH SAS\nFacture du 07/01/2026\nTotal TTC 24,00 EUR")
    r = receipts.store(con, "ovh.pdf", raw)
    assert r["amount_cents"] == 2400 and r["doc_date"] == "2026-01-07" and r["tx_id"]
    with pytest.raises(ValueError):
        receipts.store(con, "ovh.pdf", raw)  # doublon
    with pytest.raises(ValueError):
        receipts.store(con, "x.pdf", b"not a pdf")
    miss = fiscal.missing_receipts(con, date(2026, 1, 1), date(2026, 2, 1))
    assert all(m["label"] != "CB OVH CB OVH SAS FACTURE" for m in miss)


def test_reports_generated(con):
    shopify.store_order(con, _order(1, "100.00", "2026-01-10"))
    p = reports.monthly(con, 2026, 1)
    assert p.read_bytes().startswith(b"%PDF")
    assert reports.annual(con, 2026).exists()


def test_due_dates():
    assert fiscal.urssaf_due_date(2026, 1) == date(2026, 2, 28)
    assert fiscal.urssaf_due_date(2026, 12) == date(2027, 1, 31)
    assert fiscal.urssaf_due_date(2026, 2, "quarterly") == date(2026, 4, 30)


# ---------- API / sécurité ----------
@pytest.fixture()
def client():
    db.init()
    with db.db() as c:
        c.execute("DELETE FROM users")
    uri = security.create_user("owen@example.com", "un-mot-de-passe-solide")
    secret = uri.split("secret=")[1].split("&")[0]
    return TestClient(main.app), secret


def test_requires_auth(client):
    c, _ = client
    for path in ("/api/dashboard", "/api/transactions", "/api/receipts", "/api/reports", "/api/settings"):
        assert c.get(path).status_code == 401


def test_login_flow(client):
    c, secret = client
    bad = c.post("/api/login", json={"email": "owen@example.com", "password": "un-mot-de-passe-solide", "code": "000000"})
    assert bad.status_code == 401
    ok = c.post("/api/login", json={"email": "owen@example.com", "password": "un-mot-de-passe-solide",
                                    "code": pyotp.TOTP(secret).now()})
    assert ok.status_code == 200
    assert c.get("/api/dashboard").status_code == 200
    r = c.post("/api/bank/import", files={"file": ("e.csv", BP_CSV.encode(), "text/csv")})
    assert r.status_code == 200 and r.json()["rows_in_file"] == 4
    assert c.post("/api/bank/import", files={"file": ("e.csv", b"n'importe quoi", "text/csv")}).status_code == 422
    assert c.put("/api/settings", json={"evil": 1}).status_code == 400
    assert c.get("/").status_code == 200


SHOPIFY_CSV = """Name,Email,Financial Status,Paid at,Fulfillment Status,Total,Refunded Amount,Created at,Lineitem name,Billing Name
#1001,a@x.fr,paid,2026-01-10 14:32:11 +0100,fulfilled,120.00,0.00,2026-01-10 14:30:00 +0100,Filtre,Léa M
#1001,,,,,,,,Pompe,
#1002,b@x.fr,pending,,unfulfilled,50.00,0.00,2026-01-12 10:00:00 +0100,Plante,Paul
#1003,c@x.fr,partially_refunded,2026-02-03 09:00:00 +0100,fulfilled,80.50,20.00,2026-02-03 08:59:00 +0100,Bocal,Sam
#0999,d@x.fr,paid,2025-12-30 09:00:00 +0100,fulfilled,10.00,0.00,2025-12-30 08:59:00 +0100,Vieux,Zoe
"""


def test_shopify_csv_import(con):
    from app import shopify_csv
    orders = shopify_csv.parse_orders(SHOPIFY_CSV)
    assert [o["name"] for o in orders] == ["#1001", "#1003", "#0999"]  # pending exclu, lignes d'articles fusionnées
    res = shopify_csv.import_orders(con, orders)
    assert res["added"] == 2 and res["skipped"] == 1  # 2025 ignoré
    assert shopify_csv.import_orders(con, orders)["added"] == 0  # réimport : pas de doublon
    assert fiscal.month_summary(con, 2026, 1)["ca"] == 12000
    assert fiscal.month_summary(con, 2026, 2)["ca"] == 6050  # 80,50 - 20 remboursés


def test_csv_then_api_no_double_count(con):
    from app import shopify_csv
    shopify_csv.import_orders(con, shopify_csv.parse_orders(SHOPIFY_CSV))
    shopify.store_order(con, _order_api("#1001", "120.00", "2026-01-10"))
    assert fiscal.month_summary(con, 2026, 1)["ca"] == 12000


def _order_api(name, price, d):
    return {"id": 555, "name": name, "total_price": price, "financial_status": "paid",
            "created_at": d + "T10:00:00+01:00", "refunds": [], "customer": {}}


def test_french_headers_and_bad_file():
    from app import shopify_csv
    fr = "Nom;Statut du paiement;Payé à;Total;Montant remboursé\n#5;paid;2026-03-01 10:00:00 +0100;42,50;0,00\n"
    assert shopify_csv.parse_orders(fr)[0]["gross_cents"] == 4250
    with pytest.raises(ValueError):
        shopify_csv.parse_orders("a,b\n1,2\n")


def _bp_pdf(rows):
    """PDF imitant un relevé Banque Populaire (mêmes colonnes x : date / libellé / débit / crédit)."""
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=(595.3, 842))
    c.drawString(20, 800, "Date comptable"); c.drawString(114, 800, "Libellé")
    y = 770
    for d, label, cents, extra in rows:
        c.drawString(20, y, d); c.drawString(114, y, label)
        x = 523 if cents > 0 else 401
        c.drawString(x, y, f"{abs(cents) / 100:.2f}".replace(".", ",") + " EUR")
        if extra:
            c.drawString(114, y - 13.8, extra)
            y -= 14
        y -= 30
    c.drawString(100, 40, "Sauf erreur ou omission et sous réserve des opérations en cours.")
    c.save()
    return b.getvalue()


def test_parse_bp_pdf_debit_credit_and_wrapped_label():
    pdf = _bp_pdf([("30/11/2026", "STRIPE", 22822, None), ("30/11/2026", "Owen Gury", -31774, None),
                   ("26/05/2026", "RETRAIT D'ESPECES GAB SAINTE FOY FR", -6000, "PINEUILH"),
                   ("27/08/2026", "SP ZENAQUATIQUE DONT FRAIS:0,00", 2599, None)])
    rows = bank.parse_file("releve.pdf", pdf)
    assert [(r["date"], r["amount_cents"]) for r in rows] == [
        ("2026-11-30", 22822), ("2026-11-30", -31774), ("2026-05-26", -6000), ("2026-08-27", 2599)]
    assert rows[2]["label"].endswith("FOY FR PINEUILH")  # suite du libellé rattachée
    assert not any("Sauf erreur" in r["label"] for r in rows)


def test_real_world_categorisation(con):
    rows = [{"date": "2026-11-30", "label": "STRIPE", "amount_cents": 22822},
            {"date": "2026-11-30", "label": "PayPal Europe S.a.r.l. e", "amount_cents": 3015},
            {"date": "2026-11-30", "label": "Owen Gury", "amount_cents": -31774},
            {"date": "2026-11-08", "label": "GURY OWEN", "amount_cents": 17154},
            {"date": "2026-11-03", "label": "SHOPIFY* IE DUBLIN", "amount_cents": -4959},
            {"date": "2026-11-03", "label": "FACEBK *ABC fb.me/ads", "amount_cents": -5000},
            {"date": "2026-11-03", "label": "Sendcloud SAS FR Paris", "amount_cents": -14269},
            {"date": "2026-11-03", "label": "URSSAF AQUITAINE", "amount_cents": -17300},
            {"date": "2026-11-18", "label": "Virement vers Dennerle Plants", "amount_cents": -21000}]
    bank.import_rows(con, rows)
    got = {r["label"]: (r["category"], r["kind"]) for r in con.execute("SELECT * FROM transactions")}
    assert got["STRIPE"] == ("Versement Stripe", "payout")
    assert got["PayPal Europe S.a.r.l. e"] == ("Versement PayPal", "payout")
    assert got["Owen Gury"] == ("Virement interne", "ignore")
    assert got["GURY OWEN"] == ("Virement interne", "ignore")
    assert got["SHOPIFY* IE DUBLIN"] == ("Logiciels et abonnements", "depense")  # abonnement, pas un versement
    assert got["FACEBK *ABC fb.me/ads"][0] == "Publicite"
    assert got["Sendcloud SAS FR Paris"][0] == "Frais d'expedition"
    assert got["URSSAF AQUITAINE"][0] == "Cotisations URSSAF"
    assert got["Virement vers Dennerle Plants"][0] == "Achats de marchandises"


def test_ca_from_orders_else_estimated_from_payouts(con):
    bank.import_rows(con, [{"date": "2026-10-05", "label": "STRIPE", "amount_cents": 10000},
                           {"date": "2026-11-05", "label": "STRIPE", "amount_cents": 20000},
                           {"date": "2026-11-06", "label": "Owen Gury", "amount_cents": -50000}])
    shopify.store_order(con, _order_api("#1", "300.00", "2026-11-04"))
    nov = fiscal.month_summary(con, 2026, 11)
    assert nov["ca"] == 30000 and not nov["ca_is_estimate"]  # commandes (brut) prioritaires
    octo = fiscal.month_summary(con, 2026, 10)
    assert octo["ca"] == 10000 and octo["ca_is_estimate"]  # pas de commandes : estimation banque
    year = fiscal.year_summary(con, 2026)
    assert year["ca"] == 40000 and year["estimated_months"] == ["2026-10"]
    assert fiscal.month_summary(con, 2026, 11)["indicative_result"] == 30000 - round(30000 * 0.13415)  # virement interne exclu


def test_accounts_do_not_collide(con):
    r = [{"date": "2026-05-01", "label": "ACHAT X", "amount_cents": -1000}]
    assert bank.import_rows(con, r, "Banque Populaire")["added"] == 1
    assert bank.import_rows(con, r, "Fortuneo")["added"] == 1
    assert bank.import_rows(con, r, "Fortuneo")["added"] == 0


def test_overlapping_exports_do_not_double_count(con):
    mois1 = [{"date": "2026-04-02", "label": "STRIPE", "amount_cents": 5000},
             {"date": "2026-04-02", "label": "CB X", "amount_cents": -1350},
             {"date": "2026-04-02", "label": "CB X", "amount_cents": -1350}]
    assert bank.import_rows(con, mois1)["added"] == 3
    # Même période réexportée avec d'autres libellés (PDF puis CSV) + une nouvelle ligne : seule la nouvelle est ajoutée.
    mois1b = [{"date": "2026-04-02", "label": "VIR STRIPE PAYOUT", "amount_cents": 5000},
              {"date": "2026-04-02", "label": "CARTE X FR", "amount_cents": -1350},
              {"date": "2026-04-02", "label": "CARTE X FR", "amount_cents": -1350},
              {"date": "2026-04-03", "label": "NOUVEAU", "amount_cents": -100}]
    res = bank.import_rows(con, mois1b)
    assert res["added"] == 1 and res["duplicates"] == 3
    # Un 3e achat identique le même jour (vraie opération en plus) est bien ajouté.
    assert bank.import_rows(con, mois1b + [{"date": "2026-04-02", "label": "CARTE X FR", "amount_cents": -1350}])["added"] == 1


def test_internal_transfer_does_not_swallow_the_real_payment(con):
    bp = [{"date": "2026-05-07", "label": "VIREMENT SORTANT", "amount_cents": -23400},
          {"date": "2026-05-09", "label": "ACHAT AMBIGU", "amount_cents": -5000}]
    fo = [{"date": "2026-05-07", "label": "VIREMENT ENTRANT", "amount_cents": 23400},
          {"date": "2026-05-07", "label": "Prlv Urssaf D'aquitaine", "amount_cents": -23400},
          {"date": "2026-05-04", "label": "Prlv American Express Carte-Fran", "amount_cents": -95558}]
    bank.import_rows(con, bp, "Banque Populaire")
    bank.import_rows(con, fo, "Fortuneo")
    # Le prélèvement URSSAF est déjà classé : seul le couple virement sortant/entrant de 234 € est interne.
    assert bank.match_internal_transfers(con) == 1
    got = {r["label"]: (r["category"], r["kind"]) for r in con.execute("SELECT * FROM transactions")}
    assert got["VIREMENT SORTANT"] == ("Virement interne", "ignore") == got["VIREMENT ENTRANT"]
    assert got["ACHAT AMBIGU"] == ("A classer", "depense")
    assert got["Prlv Urssaf D'aquitaine"] == ("Cotisations URSSAF", "depense")
    assert got["Prlv American Express Carte-Fran"] == ("Carte American Express", "settlement")


def test_unambiguous_transfer_pair_detected(con):
    bank.import_rows(con, [{"date": "2026-10-29", "label": "VIREMENT X", "amount_cents": -17300}], "Banque Populaire")
    bank.import_rows(con, [{"date": "2026-10-29", "label": "VIREMENT Y", "amount_cents": 17300}], "Fortuneo")
    assert bank.match_internal_transfers(con) == 1
    assert fiscal.month_summary(con, 2026, 10)["other_income"] == 0  # le crédit n'est plus compté comme recette


def _amex_pdf(period_end_text, header_totals, rows):
    """Relevé Amex factice : date x=14, détail x=101, montant x≈490 ; « CR » imprimé à part sous le montant."""
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=(595.2, 841.7))
    c.drawString(72, 799, "La Gold Card American Express")
    c.drawString(84, 650, header_totals)
    c.drawString(14, 629, period_end_text)
    c.drawString(14, 531, "Opérations pour OWEN GURY")
    y = 505
    for d, label, cents, credit in rows:
        c.drawString(14, y, f"{d} {d}"); c.drawString(101, y - 1, label)
        c.drawRightString(520, y, f"{abs(cents) / 100:.2f}".replace(".", ","))
        if credit:
            c.drawString(511, y - 10, "CR")
            y -= 10
        y -= 17
    c.save()
    return b.getvalue()


AMEX = _amex_pdf("Le relevé du 26 mars au 25 avril 2026 comprend tous les frais",
                 "1 039,65 - 1 049,65 + 965,58 = 955,58",
                 [("30 mars", "PRELEVEMENT AUTOMATIQUE ENREGISTRE-MERCI", 103965, True),
                  ("27 mars", "FACEBK *AB12 DUBLIN", 5000, False),
                  ("3 avr", "SHOPIFY* 504 DUBLIN", 5888, False),
                  ("10 avr", "GOOGLE*ADS123 GOOGLE.COM", 1000, True),
                  ("15 avr", "AIRBNB * HM123 LONDON", 89480, False),
                  ("16 avr", "FACEBK *CD34 DUBLIN", 22900, False),
                  ("18 avr", "ANTHROPIC CLAUDE SUB", 4320, False)] )


def test_amex_pdf_parsed_with_abbreviated_months_and_cr():
    # La somme fabriquée ne colle pas au bandeau : l'extraction doit alors être REFUSÉE (garde-fou).
    with pytest.raises(ValueError, match="incohérente"):
        bank.parse_file("amex.pdf", AMEX)
    ok = _amex_pdf("Le relevé du 26 mars au 25 avril 2026 comprend tous les frais",
                   "0,00 - 1 049,65 + 1 275,88 = 226,23",
                   [("30 mars", "PRELEVEMENT AUTOMATIQUE ENREGISTRE-MERCI", 103965, True),
                    ("10 avr", "GOOGLE*ADS123 GOOGLE.COM", 1000, True),
                    ("27 mars", "FACEBK *AB12 DUBLIN", 5000, False),
                    ("3 avr", "SHOPIFY* 504 DUBLIN", 5888, False),
                    ("15 avr", "AIRBNB * HM123 LONDON", 89480, False),
                    ("16 avr", "FACEBK *CD34 DUBLIN", 22900, False),
                    ("18 avr", "ANTHROPIC CLAUDE SUB", 4320, False)])
    rows, meta = bank.parse_statement("amex.pdf", ok)
    assert meta == {"end_date": "2026-04-25", "due": 22623, "debit": 127588, "credit": 104965}
    by = {r["label"][:8]: r["amount_cents"] for r in rows}
    assert by["PRELEVEM"] == 103965 and by["GOOGLE*A"] == 1000  # CR -> crédit
    assert by["FACEBK *"] in (-5000, -22900) and by["SHOPIFY*"] == -5888
    assert all(r["date"].startswith("2026-") for r in rows) and len(rows) == 7


def test_amex_statement_covers_settlement_without_double_count(con):
    # 1) Prélèvement Amex vu sur Fortuneo, relevé détaillé pas encore importé : compté (estimation).
    bank.import_rows(con, [{"date": "2026-05-04", "label": "Prlv American Express Carte-Fran", "amount_cents": -95558}], "Fortuneo")
    assert fiscal.month_summary(con, 2026, 5)["operating_expenses"] == 95558
    # 2) Import du relevé détaillé : achats comptés, règlement rapproché et ignoré.
    detail = [{"date": "2026-04-03", "label": "FACEBK *AB", "amount_cents": -50000},
              {"date": "2026-04-15", "label": "AIRBNB * HM LONDON", "amount_cents": -45558},
              {"date": "2026-04-10", "label": "GOOGLE*ADS refund", "amount_cents": 1000},
              {"date": "2026-04-29", "label": "PRELEVEMENT AUTOMATIQUE ENREGISTRE-MERCI", "amount_cents": 99999}]
    bank.save_amex_statement(con, {"end_date": "2026-04-25", "due": 95558, "debit": 95558, "credit": 99999})
    bank.import_rows(con, detail, "American Express")
    assert bank.cover_amex_settlements(con) == 1
    apr, may = fiscal.month_summary(con, 2026, 4), fiscal.month_summary(con, 2026, 5)
    assert may["operating_expenses"] == 0                       # plus de double emploi
    assert apr["operating_expenses"] == 50000 - 1000            # Airbnb = personnel (ignoré), remboursement déduit
    assert apr["other_income"] == 0 and may["other_income"] == 0  # un crédit de carte n'est jamais du CA


def test_owner_answers_rules(con):
    rows = [{"date": "2026-07-24", "label": "Vir Inst Mme Sophie Achard", "amount_cents": 26429},
            {"date": "2026-11-06", "label": "TELE FAUBOURG", "amount_cents": 13503},
            {"date": "2026-11-30", "label": "Plantes", "amount_cents": -44690},
            {"date": "2026-04-04", "label": "Ludivine Gosse", "amount_cents": -35000},
            {"date": "2026-05-24", "label": "EPC*EPIC GAMES STORE", "amount_cents": -639},
            {"date": "2026-09-22", "label": "ALIBABA.COM SINGAPORE", "amount_cents": -1686},
            {"date": "2026-04-03", "label": "DEPOT D'ESPECES", "amount_cents": 55000}]
    bank.import_rows(con, rows)
    got = {r["label"][:10]: (r["category"], r["kind"]) for r in con.execute("SELECT * FROM transactions")}
    assert got["Vir Inst M"][1] == "ignore" and got["TELE FAUBO"][1] == "ignore"   # ni vente ni CA
    assert got["Plantes"] == ("Achats de marchandises", "depense")
    assert got["Ludivine G"] == ("Prestations et services", "depense")
    assert got["EPC*EPIC G"][1] == "ignore"
    assert got["ALIBABA.CO"][0] == "Achats de marchandises"
    assert got["DEPOT D'ES"] == ("Depot d'especes (non CA)", "ignore")  # pas de vente hors Shopify
    assert fiscal.month_summary(con, 2026, 7)["other_income"] == 0


SHOP_REPORT = '''"Mois","Commandes","Ventes brutes","Réductions","Annulations de ventes","Ventes nettes","Frais d'expédition","Droits de douane","Frais supplémentaires","Taxes","Ventes totales","Month (previous_period)","Orders (previous_period)"
"2026-01-01",128,2668.53,-229.84,-66.79,2371.9,783.69,0,0,0,3155.59,"2025-02-01",0
"2026-02-01",106,3357.98,-220.78,-34.21,3102.99,676.71,0,0,0,3779.7,"2025-03-01",0
"2025-12-01",35,668.39,-29.96,-63.42,575.01,267.94,0,0,0,842.95,"2025-12-01",1
'''


def test_shopify_monthly_report_is_ca_source(con):
    from app import shopify_csv
    assert shopify_csv.is_monthly_report(SHOP_REPORT) and not shopify_csv.is_monthly_report(SHOPIFY_CSV)
    res = shopify_csv.import_monthly_report(con, shopify_csv.parse_monthly_report(SHOP_REPORT))
    assert res["added"] == 2 and res["skipped"] == 1 and res["total_cents"] == 3155.59e2 + 3779.7e2 + 842.95e2
    bank.import_rows(con, [{"date": "2026-01-10", "label": "STRIPE", "amount_cents": 99900}])
    jan = fiscal.month_summary(con, 2026, 1)
    assert jan["ca"] == 315559 and not jan["ca_is_estimate"] and jan["shop_orders"] == 128   # rapport > estimation bancaire
    assert jan["cotisations"] == round(315559 * 0.123)
    # Si les commandes détaillées sont importées ensuite, elles prennent le pas sur le rapport.
    shopify.store_order(con, _order_api("#1", "100.00", "2026-01-10"))
    assert fiscal.month_summary(con, 2026, 1)["ca"] == 10000
    assert shopify_csv.import_monthly_report(con, shopify_csv.parse_monthly_report(SHOP_REPORT))["updated"] == 2  # réimport sans doublon


def test_small_credits_never_become_revenue(con):
    bank.import_rows(con, [{"date": "2026-02-05", "label": "LE GROUPE LA POSTE", "amount_cents": 9223},
                           {"date": "2026-02-10", "label": "LA POSTE.FR DONT FRAIS:0,00E", "amount_cents": 1740},
                           {"date": "2026-02-11", "label": "LA POSTE.FR FR PARIS CEDEX", "amount_cents": -1098},
                           {"date": "2026-08-25", "label": "SP ZENAQUATIQUE FR THENAC", "amount_cents": -2599},
                           {"date": "2026-08-27", "label": "SP ZENAQUATIQUE DONT FRAIS:0,00", "amount_cents": 2599},
                           {"date": "2026-10-29", "label": "iPiD Europe B V", "amount_cents": 1}])
    feb = fiscal.month_summary(con, 2026, 2)
    assert feb["other_income"] == 0
    assert feb["operating_expenses"] == 1098 - 9223 - 1740   # frais d'expédition nets des remboursements
    assert fiscal.month_summary(con, 2026, 8)["other_income"] == 0 and fiscal.month_summary(con, 2026, 8)["operating_expenses"] == 0


def test_urssaf_tracking(con):
    bank.import_rows(con, [{"date": "2026-02-20", "label": "PRLV URSSAF COTISATIONS", "amount_cents": -10000},
                           {"date": "2026-03-20", "label": "PRLV URSSAF COTISATIONS", "amount_cents": -5000}])
    t = fiscal.urssaf_tracking(con, 2026)
    assert len(t["months"]) == 12 and t["months"][1]["paid"] == 10000
    assert t["months"][11]["paid_cum"] == 15000 and len(t["payments"]) == 2


def test_acre_reduces_levies_until_end_date(con):
    bank.import_rows(con, [{"date": "2026-03-10", "label": "SHOPIFY PAYOUT", "amount_cents": 100000}])
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('acre_end','2026-03-31')")
    con.execute("INSERT OR REPLACE INTO monthly_sales(month,total_cents) VALUES('2026-03',100000),('2026-04',100000)")
    con.commit()
    mar, apr = fiscal.month_summary(con, 2026, 3), fiscal.month_summary(con, 2026, 4)
    assert mar["cotisations"] == 6150 and apr["cotisations"] == 12300
    assert fiscal.summary(con, __import__("datetime").date(2026, 3, 1), __import__("datetime").date(2026, 5, 1))["cotisations"] == 18450


def test_cash_deposit_is_not_revenue(con):
    bank.import_rows(con, [{"date": "2026-04-03", "label": "DEPOT D'ESPECES", "amount_cents": 55000}])
    assert fiscal.month_summary(con, 2026, 4)["other_income"] == 0


def test_card_fees_estimated(con):
    con.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", [("card_fee_pct", "1.5"), ("card_fee_fixed", "0.25")])
    con.execute("INSERT OR REPLACE INTO monthly_sales(month,orders,total_cents) VALUES('2026-05',38,102590)")
    con.commit()
    m = fiscal.month_summary(con, 2026, 5)
    fee = {e["category"]: e["cents"] for e in m["expenses"]}["Frais de paiement (estimes)"]
    assert fee == round(102590 * 0.015) + 38 * 25      # 1,5 % + 0,25 € par commande
    assert m["operating_expenses"] == fee


PAYOUTS_CSV = """Payout Date,Status,Charges,Refunds,Adjustments,Marketplace Sales Tax,Advances,Reserved Funds,Fees,Retried Amount,Total,Currency,Bank Reference
2026-05-10,paid,100.00,-10.00,-5.00,0.00,0.00,0.00,3.00,0.00,82.00,EUR,REF1
2026-05-20,paid,50.00,0.00,0.00,0.00,0.00,0.00,1.50,0.00,48.50,EUR,REF2
2026-05-21,failed,50.00,0.00,0.00,0.00,0.00,0.00,1.50,0.00,48.50,EUR,
2026-06-01,scheduled,20.00,0.00,0.00,0.00,0.00,0.00,0.80,0.00,19.20,EUR,
"""


def test_real_shopify_fees_replace_estimate(con):
    con.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", [("card_fee_pct", "1.5"), ("card_fee_fixed", "0.25")])
    con.execute("INSERT OR REPLACE INTO monthly_sales(month,orders,total_cents) VALUES('2026-05',10,100000)")
    con.commit()
    assert shopify_csv.is_payouts_export(PAYOUTS_CSV) and not shopify_csv.is_monthly_report(PAYOUTS_CSV)
    r = shopify_csv.import_payouts(con, shopify_csv.parse_payouts(PAYOUTS_CSV))
    assert r["payouts"] == 3                      # le versement « failed » est ignoré
    e = {x["category"]: x["cents"] for x in fiscal.month_summary(con, 2026, 5)["expenses"]}
    assert e["Frais de paiement Shopify"] == 450 and "Litiges et ajustements Shopify" not in e   # par défaut : pas comptés
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('count_shopify_adjustments','1')")
    e = {x["category"]: x["cents"] for x in fiscal.month_summary(con, 2026, 5)["expenses"]}
    assert e["Litiges et ajustements Shopify"] == 500
    assert "Frais de paiement (estimes)" not in e  # frais réels : plus d'estimation
    shopify_csv.import_payouts(con, shopify_csv.parse_payouts(PAYOUTS_CSV))   # ré-import : pas de doublon
    assert con.execute("SELECT COUNT(*) FROM shopify_fees").fetchone()[0] == 3


def test_declared_urssaf_amount_overrides_calculation(con):
    con.execute("INSERT OR REPLACE INTO monthly_sales(month,orders,total_cents) VALUES('2026-11',10,123490)")
    con.commit()
    assert fiscal.month_summary(con, 2026, 11)["urssaf_total"] == 15331                 # calcul : 12,415 %
    con.execute("INSERT INTO urssaf_declared(month,total_cents) VALUES('2026-11',15300)")
    m = fiscal.month_summary(con, 2026, 11)
    assert m["urssaf_total"] == 15300 and m["prelevements_total"] == 15300 + m["liberatoire"]   # montant réel URSSAF
    assert fiscal.urssaf_tracking(con, 2026)["months"][10]["declared_cents"] == 15300


def test_urssaf_rounding_matches_declarations(con):
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('urssaf_rounding','1')")
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('liberatoire_enabled','0')")
    con.executemany("INSERT OR REPLACE INTO monthly_sales(month,orders,total_cents) VALUES(?,?,?)",
                    [("2026-10", 27, 180697), ("2026-11", 23, 123490)])
    con.commit()
    oct_, nov = fiscal.month_summary(con, 2026, 10), fiscal.month_summary(con, 2026, 11)
    # récapitulatifs URSSAF réels : octobre 1 807 € -> 222 + 2 = 224 € ; novembre 1 235 € -> 152 + 1 = 153 €
    assert (oct_["cotisations"], oct_["cfp"], oct_["urssaf_total"]) == (22200, 200, 22400)
    assert (nov["cotisations"], nov["cfp"], nov["cci"], nov["urssaf_total"]) == (15200, 100, 0, 15300)


def test_treasury_budget_and_commitments(con):
    from datetime import date as D
    from app import treasury
    con.executemany("INSERT OR REPLACE INTO monthly_sales(month,orders,total_cents) VALUES(?,?,?)",
                    [("2026-10", 20, 150000), ("2026-11", 20, 100000)])
    # commande du 12/11 (justificatif) prélevée le 03/12 : compte dans le budget de NOVEMBRE
    bank.import_rows(con, [{"date": "2026-12-03", "label": "DENERLE", "amount_cents": -30000}])
    tid = con.execute("SELECT id FROM transactions").fetchone()[0]
    con.execute("INSERT INTO receipts(filename,stored_path,supplier,doc_date,amount_cents,category,parsed_by,sha256,tx_id) "
                "VALUES('c.pdf','/x','Denerle','2026-11-12',30000,'Achats de marchandises','h','h1',?)", (tid,))
    con.execute("INSERT INTO planned_expenses(label,amount_cents,order_date,debit_date,category) "
                "VALUES('Commande Aquadistri',10000,'2026-12-05','2027-01-03','Achats de marchandises')")
    con.commit()
    nov = treasury.month_budget(con, 2026, 11, D(2026, 11, 8))
    dec = treasury.month_budget(con, 2026, 12, D(2026, 12, 8))
    jan = treasury.month_budget(con, 2027, 1, D(2026, 12, 8))
    stock = lambda m: next(e for e in m["envelopes"] if e["key"] == "stock")
    assert nov["base_ca"] == 150000 and stock(nov)["budget_cents"] == 45000      # 30 % du CA = CA − (URSSAF M-2 + impôt 3 %) − expédition − paiement − pub − fixes
    assert stock(nov)["spent_cents"] == 0                                        # le prélèvement du 03/12 n'est pas en novembre
    assert dec["base_ca"] == 125000 and stock(dec)["spent_cents"] == 30000       # prélevé le 03/12 : budget de décembre
    assert stock(jan)["spent_cents"] == 10000                                    # commande prévue prélevée le 03/01 : budget de janvier
    assert any(u["kind"] == "prevu" for u in dec["upcoming"])
    # la commande prévue (prélevée le 03/01) ne retire rien au bénéfice de décembre mais fait démarrer janvier à -100 €
    assert dec["upcoming_this_cents"] == 0 and dec["upcoming_next_cents"] == 10000 and dec["profit_next_start"] == -10000
    assert dec["profit_final_month"] == dec["profit_cash"]
    assert dec["cash"] is None
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('cash_balance','1000')")
    c = treasury.month_budget(con, 2026, 12, D(2026, 12, 8))["cash"]
    assert c["balance_cents"] == 100000 and c["engaged_cents"] == 10000
    assert c["free_cents"] == 100000 - c["owed_cents"] - 10000
    assert dec["profit_general"] == dec["profit_year"] - 10000 and nov["profit_general"] == dec["profit_general"]   # indépendant du mois affiché


ORDERS_CSV = (
    "Name,Email,Financial Status,Paid at,Total,Shipping,Discount Amount,Lineitem quantity,Lineitem name,Lineitem price\n"
    "#1977,a@b.c,paid,2026-12-20 10:00:00 +0100,32.90,5.99,0.99,5,Egeria Densa,0.99\n"
    "#1977,,,,,,,1,Egeria Densa,0.99\n"
    "#1977,,,,,,,1,Engrais Liquide+ 300ml,9.00\n"
    "#1977,,,,,,,4,Rotala Rotundifolia,1.50\n"
    "#1977,,,,,,,3,Hygrophila Corymbosa,1.99\n"
    "#1978,a@b.c,paid,2026-12-21 10:00:00 +0100,10.00,4.00,0,1,Plante Inconnue,6.00\n")


def test_product_matching():
    con = db.connect()
    cat = products.Catalog(con)
    assert cat.match("Egeria Densa")["name"] == "Egeria densa"
    assert cat.match("Engrais Liquide+ 300ml")["name"] == "Engrais liquide"
    assert cat.match("Hygrophila Corymbosa")["name"] == "Hygrophila corymbosa"
    assert cat.match("Hygrophila corymbosa Compact")["name"] == "Hygrophila corymbosa Compact"
    assert cat.match("Rotala Rotundifolia - Pot de 7")["name"] == "Rotala rotundifolia"
    assert cat.match("Valisnéria spiralis")["name"] == "Vallisneria spiralis"
    assert cat.match("Microsorium pteroptus:")["name"] == "Microsorium pteropus"
    assert cat.match("Microsorium Pteropus Trident")["name"] == "Microsorium pteropus Trident"
    assert abs(products.unit_cost_cents(cat.match("Microsorium pteropus Trident")) - 346 / 3) < 1e-6
    assert products.unit_cost_cents(cat.match("Mayaca fluviatilis")) == 30 and cat.match("mayaca fuvialtilis")["name"] == "Mayaca fluviatilis"
    assert cat.match("Hygrophila disformis")["name"] == "Hygrophila difformis"
    assert cat.match("Ciseaux ondulés inox")["name"] == "Ciseaux ondulés"      # mots du produit dans le titre, pluriels
    assert cat.match("Pinces courbées")["name"] == "Pince courbée"
    assert cat.match("Spatule en inox 30 cm")["name"] == "Spatule"
    assert cat.suggest("Kit pince coudée")["name"] == "Pince courbée"
    assert cat.match("Ciseaux Aquascaping")["name"] == "Ciseaux ondulés" and cat.match("Pince Aquascaping")["name"] == "Pince courbée"
    assert cat.match("Spatule Aquarium")["name"] == "Spatule"
    assert cat.match("[Mousse de java] Taxiphyllum barbieri 'Bogor'")["name"] == "Taxiphyllum barbieri Bogor"
    assert cat.match("Taxiphyllum Taïwan Moss")["name"] == "Taxiphyllum Taiwan Moss"
    assert abs(products.unit_cost_cents(cat.match("Micranthemum Umbrosum")) - 90) < 1e-6
    assert abs(products.unit_cost_cents(cat.match("Echinodorus bleheri")) - 60) < 1e-6
    assert cat.match("Micranthemum Monte Carlo")["name"] == "Micranthemum Monte Carlo" and cat.match("Micranthemum Umbrosum")["name"] == "Micranthemum umbrosum"
    assert products.unit_cost_cents(cat.match("Épuisette à Crevettes Rigide")) == 179
    assert cat.match("Article totalement inconnu") is None


def test_order_profitability(con):
    r = shopify_csv.import_orders(con, shopify_csv.parse_orders(ORDERS_CSV))
    assert r["added"] == 2 and r["with_lines"] == 2
    assert con.execute("SELECT COUNT(*) FROM order_lines WHERE order_id='csv:#1977'").fetchone()[0] == 5
    con.execute("DELETE FROM transactions")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('t1','2026-12-05','FACEBK',-60000,'Publicite','depense','x')")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('t2','2026-12-06','MR',-20000,'Frais d''expedition','depense','x')")
    p = profit.month_profit(con, 2026, 12)
    o = next(x for x in p["orders"] if x["name"] == "#1977")
    assert o["revenue_cents"] == 3290 and o["shipping_paid_cents"] == 599 and o["discount_cents"] == 99
    assert o["cogs_cents"] == 914                       # egeria 6×0,24 + engrais 5,30 + rotala 4×0,28 + hygro 3×0,4267
    assert not o["unknown_lines"] and o["gross_margin_cents"] == 3290 - 914
    assert p["pub_each_cents"] == 30000 and o["ship_cents"] == 10000      # 600 € / 2 commandes ; 200 € / 2 commandes
    assert o["net_cents"] == 3290 - 914 - o["card_cents"] - o["urssaf_cents"] - o["tax_cents"] - 10000 - 30000
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('t3','2026-12-07','SHOPIFY',-4000,'Logiciels et abonnements','depense','x')")
    p2 = profit.month_profit(con, 2026, 12)
    assert p2["fixed_cents"] == 4000 and p2["full_net_cents"] == p2["net_cents"] - 4000
    other = next(x for x in p["orders"] if x["name"] == "#1978")
    assert other["unknown_lines"] and p["unknown_titles"][0]["title"] == "Plante Inconnue" and p["unknown_titles"][0]["pid"] is None


def test_health_ratios(con):
    from app import health
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('o1','#1','2026-12-05','2026-12-05',100000,0,'paid','')")
    for i, (cat, amt) in enumerate((("Publicite", 20000), ("Frais d'expedition", 15000), ("Achats de marchandises", 30000), ("Logiciels et abonnements", 10000))):
        con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES(?,?,?,?,?,?,?)", (f"h{i}", "2026-12-10", "x", -amt, cat, "depense", "x"))
    r = health.month_ratios(con, 2026, 12)
    assert r["marketing_pct"] == 20 and r["logistics_pct"] == 15 and r["fixed_pct"] == 10 and r["gross_pct"] == 70
    assert r["basis"] == "acheté" and r["status"]["marketing"] == "good" and r["status"]["gross"] == "good"
    y = health.year_health(con, 2026)
    assert y["total"]["ca_cents"] == 100000 and y["months"][0]["month"] == "2026-12"


def test_shipping_import_and_profit(con):
    from app import shipping, profit
    csv_ = ("Numero de commande;Transporteur;Poids;Prix;Date\n#1977;Mondial Relay;0,575;4,20;2026-12-05\n"
            "1978;Colissimo;1,2 kg;7,90;2026-12-06\n#9999;Mondial Relay;0.3;3,10;2026-12-06\n")
    rows = shipping.parse_csv(csv_)
    assert [r["order"] for r in rows] == ["#1977", "#1978", "#9999"] and rows[0]["weight_g"] == 575 and rows[1]["weight_g"] == 1200
    for i, n in ((1, "#1977"), (2, "#1978")):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,'2026-12-05','2026-12-05',3290,0,'paid','')", (f"s{i}", n))
    r = shipping.import_rows(con, rows, "csv")
    assert r["added"] == 3 and r["matched"] == 2 and r["unassigned"] == 1
    assert shipping.import_rows(con, rows, "csv")["added"] == 0     # pas de doublon
    p = profit.month_profit(con, 2026, 12)
    o = next(x for x in p["orders"] if x["name"] == "#1977")
    assert o["ship_cents"] == 420 + 173 and o["ship_real"] is True and o["pack_cents"] == 173
    v = shipping.month_view(con, "2026-12")
    assert v["cost_cents"] == 420 + 790 + 310
    assert shipping.parse_pdf_text("Commande #1977 Mondial Relay 0,575 kg 04/12/2026 4,20 €")[0]["cost_cents"] == 420


def test_sendcloud_export(con):
    from app import shipping
    raw = ("Description,Date,Reference,Amount,Type,Order number,Integration\n"
           "Mondial Relay Point Relais 0.25-0.5kg,2026-08-24,70449937,3.9100,Shipments,#1826,shopify_v2_importer\n"
           "Mondial Relay Locker Delivery 7-10kg,2026-08-24,70449938,12.3400,Shipments,#1825,shopify_v2_importer\n"
           "Cr\u00e9dit requis pour le colis,2026-08-24,70449938,-12.3400,Shipments cancelled,#1825,shopify_v2_importer\n"
           "Abonnement,2026-08-01,555,9.9000,Subscription,,x\n").encode("utf-8-sig")
    rows, via = shipping.parse_file("sc.csv", raw)
    assert via == "csv" and len(rows) == 3                               # l'abonnement est ignoré
    assert rows[0]["weight_g"] == 500 and rows[0]["carrier"] == "Mondial Relay Point Relais"
    r = shipping.import_rows(con, rows, "csv")
    assert r["added"] == 3                                               # le crédit n'écrase pas le colis annulé
    assert con.execute("SELECT SUM(cost_cents) FROM shipments WHERE order_name='#1825'").fetchone()[0] == 0


def test_health_ship_from_parcels(con):
    from app import health, shipping
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('o9','#1900','2026-12-05','2026-12-05',100000,0,'paid','')")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('h9','2026-12-10','x',-30000,\"Frais d'expedition\",'depense','x')")
    r = health.month_ratios(con, 2026, 12)
    assert r["ship_basis"] == "banque" and r["logistics_pct"] == 30          # pas de colis importé : banque
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('o10','#1901','2026-12-06','2026-12-06',1000,0,'paid','')")
    shipping.import_rows(con, [{"order": "#1900", "date": "2026-12-05", "carrier": "x", "weight_g": None, "cost_cents": 5000, "ref": "a"}], "csv")
    r = health.month_ratios(con, 2026, 12)
    assert r["ship_basis"] == "banque" and "1 commande(s) sur 2" in r["ship_why"]     # il manque le colis de #1901
    con.execute("INSERT INTO shipments(ref,order_name,date,cost_cents) VALUES('csv:b','#1901','2026-12-06',0)")   # colis gratuit / annulé : présent
    r = health.month_ratios(con, 2026, 12)
    assert r["ship_basis"] == "colis" and r["logistics_pct"] == 5.3           # (50 € de colis + 2 cartons de 1,73 €) / 1 010 € de CA
    con.execute("UPDATE settings SET value='2027-01' WHERE key='ship_real_from'") if con.execute("SELECT 1 FROM settings WHERE key='ship_real_from'").fetchone() else con.execute("INSERT INTO settings(key,value) VALUES('ship_real_from','2027-01')")
    assert health.month_ratios(con, 2026, 12)["ship_basis"] == "banque"       # avant la date de bascule


def test_zero_cost_product_is_known(con):
    from app import profit, products
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('z1','#2000','2026-12-05','2026-12-05',1000,0,'paid','')")
    con.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES('z1',1,'Crevette maison',3,500)")
    con.execute("INSERT INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents) VALUES('Crevette maison','',1,NULL,0,500)")
    assert profit.month_profit(con, 2026, 12)["unknown_titles"]                       # coût vide = inconnu
    con.execute("UPDATE products SET cost_confirmed=1 WHERE name='Crevette maison'")  # 0 € saisi volontairement (reproduction)
    p = profit.month_profit(con, 2026, 12)
    assert not p["unknown_titles"] and p["orders"][0]["cogs_cents"] == 0


def test_laposte_invoice(con):
    from app import shipping
    text = ("La Poste société anonyme\nFACTURE n° L000000136405809 du 08/09/2025\nDétail de vos consommations\n"
            "Colissimo France - Nº8J02082507040 1 5,25 0% 5,25\nColissimo France - Nº8J02082507041 1 6,10 0% 6,10\n")
    rows, letters = shipping.parse_laposte(text)
    assert not letters and [(r["ref"], r["cost_cents"], r["date"], r["order"]) for r in rows] == [("8J02082507040", 525, "2025-09-08", None), ("8J02082507041", 610, "2025-09-08", None)]
    r = shipping.import_rows(con, rows, "La Poste")
    assert r["added"] == 2 and r["unassigned"] == 2
    assert shipping.import_rows(con, rows, "La Poste")["added"] == 0                 # même facture : pas de doublon
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('l1','#1800','2025-09-07','2025-09-07',2000,0,'paid','Client')")
    sid = con.execute("SELECT id FROM shipments WHERE ref LIKE '%8J02082507040'").fetchone()[0]
    v = shipping.month_view(con, "2025-09")
    assert any(c["name"] == "#1800" for u in v["unassigned"] if u["id"] == sid for c in u["candidates"])
    assert shipping.assign(con, sid, "1800") and not shipping.assign(con, sid, "9999")
    assert con.execute("SELECT order_name FROM shipments WHERE id=?", (sid,)).fetchone()[0] == "#1800"


def test_auto_assign_parcels(con):
    from app import shipping
    for i, (n, d) in enumerate((("#2001", "2026-03-01"), ("#2002", "2026-03-10"), ("#2003", "2026-03-10"))):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,1000,0,'paid','')", (f"a{i}", n, d, d))
    rows = [{"order": None, "date": d, "carrier": "Colissimo", "weight_g": None, "cost_cents": 500 + i, "ref": f"T{i}"} for i, d in enumerate(("2026-03-02", "2026-03-11"))]
    shipping.import_rows(con, rows, "La Poste")
    r = shipping.auto_assign(con)
    # le colis du 02/03 n'a qu'une commande possible (#2001) ; celui du 11/03 hésite entre #2002 et #2003 : laissé à la main
    assert r["assigned"] == 1 and r["left"] == 1
    assert con.execute("SELECT order_name FROM shipments WHERE ref='La Poste:T0'").fetchone()[0] == "#2001"


def test_laposte_letters_ignored():
    from app import shipping
    text = ("La Poste\nFACTURE n° L1 du 02/03/2025\nDétail de vos consommations\nLettre verte en ligne 2 3,81 0% 7,62\n"
            "Colissimo France - Nº8J99999999999 1 6,00 20% 6,00\n")
    rows, letters = shipping.parse_laposte(text)
    assert len(rows) == 1 and rows[0]["cost_cents"] == 720 and rows[0]["ref"] == "8J99999999999"    # TVA 20 % ajoutée (franchise)
    assert letters and letters[0]["cost_cents"] == 762
    rows2, letters2 = shipping.parse_laposte("La Poste\nFACTURE n° L2 du 02/03/2025\nDétail de vos consommations\nLettre recommandée en ligne 1 5,50 0% 5,50\n")
    assert rows2 == [] and letters2[0]["cost_cents"] == 550              # facture de courrier seul : aucun colis


def test_laposte_list_paste(con):
    from app import shipping
    for i, (n, d, c) in enumerate((("#4001", "2026-02-01", "Jean Dupont"), ("#4002", "2026-02-02", "Marie Martin"), ("#4003", "2026-02-02", "Marie Durand"))):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,1000,0,'paid',?)", (f"c{i}", n, d, d, c))
    # facture importée avant : 3 colis, un à 5,49 € x2 et un à 9,29 €
    inv = "La Poste\nN° commande : Z0100000001\nFACTURE n° L1 du 03/02/2026\nDétail de vos consommations\nColissimo France - Nº8J00000000001 1 5,49 0% 5,49\nColissimo France - Nº8J00000000002 1 5,49 0% 5,49\nColissimo France - Nº8J00000000003 1 9,29 0% 9,29\n"
    rows, _ = shipping.parse_laposte(inv)
    shipping.import_rows(con, rows, "La Poste")
    page = ("Commande du 03/02/2026\nN°Z0100000001 | 3 articles | Montant total NET : 20,27 € (non soumis à la TVA) | Payée\n"
            "Colissimo - Jean Dupont\nPoids max : 0.25 kg\nFrance\n1\n5,49 € NET\nNon soumis à la TVA\nVotre Colissimo a été livré\nLivré : 06/02/2026\n"
            "Colissimo - Marie Martin\nPoids max : 0.66 kg\nFrance\n1\n9,29 € NET\nNon soumis à la TVA\nLivré : 07/02/2026\n"
            "Colissimo - Marie Inconnue\nPoids max : 0.20 kg\nFrance\n1\n5,49 € NET\nNon soumis à la TVA\nLivré : 07/02/2026\n")
    items = shipping.parse_laposte_list(page)
    assert [(i["name"], i["cost_cents"], i["lp_order"]) for i in items] == [("Jean Dupont", 549, "Z0100000001"), ("Marie Martin", 929, "Z0100000001"), ("Marie Inconnue", 549, "Z0100000001")]
    r = shipping.import_laposte_list(con, items)
    assert r["matched_invoice"] == 3 and r["created"] == 0 and r["attached"] == 2 and r["named_only"] == 1
    got = dict(con.execute("SELECT recipient, order_name FROM shipments").fetchall())
    assert got["Jean Dupont"] == "#4001" and got["Marie Martin"] == "#4002" and not got["Marie Inconnue"]   # « Marie » seule est ambiguë, pas rattachée
    r2 = shipping.import_laposte_list(con, items)                                                          # re-collage : rien de doublé, on retente seulement le non rattaché
    assert r2["skipped"] == 2 and r2["attached"] == 0 and r2["why"] == {"aucun client ne porte ce nom": 1}
    assert con.execute("SELECT COUNT(*) FROM shipments").fetchone()[0] == 3


def test_purge_old_unassigned(con):
    from app import shipping
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('p1','#5001','2026-02-01','2026-02-01',1000,0,'paid','')")
    for ref, o, d in (("a", None, "2025-09-08"), ("b", "#5001", "2025-12-30"), ("c", None, "2026-02-03")):
        con.execute("INSERT INTO shipments(ref,order_name,date,cost_cents) VALUES(?,?,?,500)", (ref, o, d))
    assert shipping.purge_old_unassigned(con) == 1                       # seul « a » : ancien et sans commande
    assert con.execute("SELECT COUNT(*) FROM shipments").fetchone()[0] == 2


def test_repeat_customer_in_order(con):
    from app import shipping
    for i, (n, d) in enumerate((("#6001", "2026-04-01"), ("#6002", "2026-04-09"))):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,1000,0,'paid','Léa Moreau')", (f"r{i}", n, d, d))
    page = ("Commande du 10/04/2026\nN°Z0100000010 | 2 articles | Payée\n"
            "Colissimo - lea MOREAU\nPoids max : 0.30 kg\nFrance\n1\n7,59 € NET\nLivré : 12/04/2026\n"
            "Commande du 02/04/2026\nN°Z0100000009 | 1 article | Payée\n"
            "Colissimo - Lea Moreau\nPoids max : 0.10 kg\nFrance\n1\n5,49 € NET\nLivré : 04/04/2026\n")
    r = shipping.import_laposte_list(con, shipping.parse_laposte_list(page))
    assert r["attached"] == 2 and r["created"] == 2
    got = dict(con.execute("SELECT cost_cents, order_name FROM shipments").fetchall())
    assert got == {549: "#6001", 759: "#6002"}          # le colis le plus ancien va à la commande la plus ancienne


def test_suggest_orders(con):
    from app import shipping
    for i, (n, d, c) in enumerate((("#7001", "2026-05-02", "Jeanne Lefèvre-Roy"), ("#7002", "2026-05-03", "Paul Martin"))):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,1000,0,'paid',?)", (f"s{i}", n, d, d, c))
    sg = shipping.suggest_orders(con, "Jeanne Lefevre", "2026-05-06")      # nom du destinataire un peu différent de celui du client
    assert sg and sg[0]["name"] == "#7001"
    assert shipping.suggest_orders(con, "Zoé Inconnue", "2026-05-06") == []


def test_pdf_text_sendcloud_lines():
    from app import shipping
    t = ("Mondial Relay Point Relais 0-0.25kg 2026-08-19 70204534 3.44 Shipments #1822\n"
         "Mondial Relay Locker Delivery 7-10kg 2026-08-24 70449938 12.34 Shipments #1825\n"
         "Crédit requis pour le colis 2026-08-24 70449938 -12.34 Shipments cancelled #1825\n"
         "Total 3.44\n")
    rows = shipping.parse_pdf_text(t)
    assert [(r["order"], r["cost_cents"], r["date"]) for r in rows] == [("#1822", 344, "2026-08-19"), ("#1825", 1234, "2026-08-24"), ("#1825", -1234, "2026-08-24")]


def test_sendcloud_invoice_pdf_lines():
    from app import shipping
    t = ("Numéro(s) de facture 3-25-FR0000001\nPériode de facturation: 20-10-2025 - 20-10-2025 \n"
         "Description TVA Prix unitaire Quantité Total\nMondial Relay\nMes Envois \n"
         "Mondial Relay Locker Delivery 0-0.25kg (FR) 20% € 3,15 2 € 6,30\n"
         "Mondial Relay Point Relais 0-0.25kg (FR) 20% € 3,25 4 € 13,00\nMontant total € 23,16\n")
    rows = shipping.parse_sendcloud_invoice(t)
    assert len(rows) == 6 and sum(r["cost_cents"] for r in rows) == 2316        # 19,30 € HT + 20 % = 23,16 € TTC
    assert rows[0]["date"] == "2025-10-20" and rows[0]["weight_g"] == 250 and len({r["ref"] for r in rows}) == 6
    assert shipping.parse_sendcloud_invoice("Numéro(s) de facture X\nPériode de facturation: 14-10-2025 - 14-10-2025\nBank account verification\nPaiement initial pour vérifier votre compte bancaire. 0% € 0,02 1 € 0,02") == []


def test_sendcloud_export_links_invoice_parcels(con):
    from app import shipping
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('x1','#8001','2026-03-03','2026-03-03',1000,0,'paid','')")
    inv = ("Numéro(s) de facture 3-26-FR0000002\nPériode de facturation: 02-03-2026 - 02-03-2026\n"
           "Mondial Relay Point Relais 0-0.25kg (FR) 20% € 3,25 2 € 6,50\nEco and security fee 20% € 0,13 2 € 0,26\n")
    rows = shipping.parse_sendcloud_invoice(inv)
    assert [r["kind"] for r in rows] == ["colis", "colis", "frais"] and rows[2]["cost_cents"] == 31      # 0,26 € HT = 0,31 € TTC, une seule ligne
    shipping.import_rows(con, rows, "sendcloud", "f.pdf")
    csv_text = ("to name,order number,tracking number,created at,weight,carrier\n"
                "Jean Dupont,#8001,111,2026-03-04 10:00:00+01:00,0.120,Mondial Relay\n"
                "Marie Martin,#9999,222,2026-03-04 10:00:00+01:00,0.120,Mondial Relay\n"
                "Paul Durand,#8001,333,2026-03-04 10:00:00+01:00,0.120,Chronopost\n")
    assert shipping.is_sendcloud_export(csv_text)
    x = shipping.import_sendcloud_export(con, shipping.parse_sendcloud_export(csv_text))
    assert x["linked"] == 1 and x["no_order"] == 1 and x["no_invoice"] == {"Chronopost 2026-03": 1}
    assert con.execute("SELECT cost_cents, date FROM shipments WHERE order_name='#8001'").fetchone()[:] == (390, "2026-03-04")   # prix de la facture : 3,25 € HT = 3,90 € TTC
    assert shipping.import_sendcloud_export(con, shipping.parse_sendcloud_export(csv_text))["linked"] == 0                          # idempotent
    assert shipping.summary(con)[0]["parcels"] == 2                                                                               # la ligne de frais n'est pas un colis


def test_export_links_laposte_parcel_by_shipping_name(con):
    from app import shipping
    for i, (n, d) in enumerate((("#8101", "2026-11-02"), ("#8102", "2026-11-09"))):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,1000,0,'paid','Facturation Autre')", (f"n{i}", n, d, d))
    for ref, d in (("lp1", "2026-11-02"), ("lp2", "2026-11-09")):
        con.execute("INSERT INTO shipments(ref,order_name,date,carrier,cost_cents,source,recipient,kind) VALUES(?,NULL,?,'Chronopost',549,'La Poste','Jean Dupont','colis')", (ref, d))
    csv_text = ("to name,order number,tracking number,created at,weight,carrier\n"
                "Jean Dupont,#8102,1,2026-11-09 10:00:00+01:00,0.2,Chronopost\n"
                "jean DUPONT,#8101,2,2026-11-02 10:00:00+01:00,0.2,Chronopost\n")
    x = shipping.import_sendcloud_export(con, shipping.parse_sendcloud_export(csv_text))
    assert x["by_name"] == 2 and x["other_carrier"] == 0
    got = dict(con.execute("SELECT date, order_name FROM shipments").fetchall())
    assert got == {"2026-11-02": "#8101", "2026-11-09": "#8102"}          # le client qui recommande : chaque colis à sa commande, par la date


def test_sendcloud_chrono_lines_and_export(con):
    from app import shipping
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('c1','#8201','2026-10-01','2026-10-01',1000,0,'paid','')")
    inv = ("Numéro(s) de facture 3-26-FR0000003\nPériode de facturation: 05-10-2026 - 05-10-2026\n"
           "Chrono Shop2Shop 0-0.5kg (FR) 20% € 4,00 3 € 12,00\n")
    rows = shipping.parse_sendcloud_invoice(inv)
    assert len(rows) == 3 and rows[0]["carrier"] == "chronopost" and rows[0]["weight_g"] == 500 and rows[0]["cost_cents"] == 480
    shipping.import_rows(con, rows, "sendcloud", "f.pdf")
    csv_text = "to name,order number,tracking number,created at,weight,carrier\nA B,#8201,1,2026-10-04 10:00:00+01:00,0.3,Chronopost\n"
    x = shipping.import_sendcloud_export(con, shipping.parse_sendcloud_export(csv_text))
    assert x["linked"] == 1 and con.execute("SELECT cost_cents FROM shipments WHERE order_name='#8201'").fetchone()[0] == 480
    y = shipping.import_sendcloud_export(con, shipping.parse_sendcloud_export(csv_text.replace("#8201", "#8201").replace("1,2026", "9,2026")))
    assert y["already"] == 1


def test_sendcloud_invoice_euro_after_amounts():
    from app import shipping
    t = ("Numéro(s) de facture 3-26-FR0000009\nPériode de facturation: 11-05-2026 - 11-05-2026\n"
         "Mondial Relay Locker Delivery 0-0.25kg (FR) 20% 3,34 € 8 26,72 €\n"
         "Mondial Relay Point Relais 0.25-0.5kg (FR) 20% 3,91 € 1 3,91 €\nMontant total 36,76 €\n")
    rows = shipping.parse_sendcloud_invoice(t)
    assert len(rows) == 9 and sum(r["cost_cents"] for r in rows) == 8 * 401 + 469 and rows[0]["date"] == "2026-05-11"      # 3,34 € HT = 4,01 € TTC


def test_orders_without_parcel(con):
    from app import shipping
    for n, d in (("#9001", "2026-02-03"), ("#9002", "2026-02-10"), ("#9003", "2026-03-01")):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,1000,0,'paid','X')", (n, n, d, d))
    con.execute("INSERT INTO shipments(ref,order_name,date,cost_cents) VALUES('z','#9001','2026-02-04',500)")
    assert [o["name"] for o in shipping.orders_without_parcel(con, "2026-02")] == ["#9002"]


def test_treasury_reports_last_bank_date(con):
    from datetime import date
    from app import treasury
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind) VALUES('u-last','2026-12-18','X',-1000,'Autre','depense')")
    b = treasury.month_budget(con, 2026, 12, today=date(2026, 12, 29))
    assert b["last_tx_date"] == "2026-12-18" and b["today"] == "2026-12-29"


def test_budget_base_is_three_month_average(con):
    from datetime import date
    from app import treasury
    for i, (d, c) in enumerate([("2026-09-10", 100000), ("2026-10-10", 200000), ("2026-11-10", 300000), ("2026-12-10", 999999)]):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,status) VALUES(?,?,?,?,?,'paid')", (f"o{i}", f"#{i}", d, d, c))
    b = treasury.month_budget(con, 2026, 12, today=date(2026, 12, 29))
    assert b["base_ca"] == 200000 and b["base_n"] == 3


def test_reinvestissement_is_outside_fixed_costs_and_net(con):
    from datetime import date
    from app import fiscal, health, profit, treasury
    con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,status) VALUES('r1','#1','2026-11-05','2026-11-05',100000,'paid')")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind) VALUES('u-ri','2026-11-10','IMPRIMANTE',-30000,'Reinvestissement','depense')")
    con.commit()
    before = health.month_ratios(con, 2026, 11)
    con.execute("DELETE FROM transactions"); con.commit()
    after = health.month_ratios(con, 2026, 11)
    assert before["fixed_pct"] == after["fixed_pct"] and before["net_cents"] == after["net_cents"]
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind) VALUES('u-ri','2026-11-10','IMPRIMANTE',-30000,'Reinvestissement','depense')"); con.commit()
    assert profit.fixed_costs(con, 2026, 11) == 0
    b = treasury.month_budget(con, 2026, 11, today=date(2026, 11, 20))
    assert next(e for e in b["envelopes"] if e["key"] == "fixe")["spent_cents"] == 0
    with_ri = fiscal.month_summary(con, 2026, 11)["indicative_result"]
    con.execute("DELETE FROM transactions"); con.commit()
    assert with_ri == fiscal.month_summary(con, 2026, 11)["indicative_result"]      # « bénéfice actuel » inchangé aussi


def test_card_fees_use_real_rate_in_health_and_orders(con):
    from app import fiscal, health, profit
    con.execute("INSERT INTO shopify_fees(key,date,status,charges_cents,fees_cents,total_cents) VALUES('p1','2026-10-05','paid',200000,3800,196200)")
    for i in range(10):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,status) VALUES(?,?,?,?,5000,'paid')", (f"f{i}", f"#{i}", "2026-12-10", "2026-12-10"))
    con.commit()
    assert abs(fiscal.fee_rate(con) - 0.019) < 1e-9
    s = fiscal.month_summary(con, 2026, 12, accrual_fees=True)
    fee = next(e["cents"] for e in s["expenses"] if e["category"] == "Frais de paiement Shopify")
    assert fee == round(50000 * 0.019)                                   # 950 c, pas 1,5 % + 0,25 € par commande
    cards = profit.month_profit(con, 2026, 12)["orders"]
    assert abs(sum(o["card_cents"] for o in cards) - fee) <= 10          # même taux dans Rentabilité (mois par mois) et commandes


def test_table_and_orders_agree_for_sold_parcel_months(con):
    from app import health, profit, shipping
    for i, (oid, name, gross) in enumerate([("a1", "#3001", 4321), ("a2", "#3002", 7777), ("a3", "#3003", 1234)]):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,?,0,'paid','')", (oid, name, f"2026-12-0{i + 2}", f"2026-12-0{i + 2}", gross))
        con.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES(?,1,'Plante test',2,500)", (oid,))
        con.execute("INSERT INTO shipments(ref,order_name,date,cost_cents) VALUES(?,?,?,?)", (f"r{i}", name, f"2026-12-0{i + 2}", 457 + i * 111))
    con.execute("INSERT INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents,cost_confirmed) VALUES('Plante test','',1,NULL,111,500,1)")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('pb1','2026-12-09','FB',-1001,'Publicite','depense','x')")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('ab1','2026-12-09','ABO',-777,'Logiciels et abonnements','depense','x')")
    con.commit()
    h = health.month_ratios(con, 2026, 12)
    p = profit.month_profit(con, 2026, 12)
    assert h["basis"] == "vendu" and h["ship_basis"] == "colis"
    assert h["net_cents"] == p["full_net_cents"]                      # plus aucun écart entre le tableau mois par mois et les commandes


def test_readonly_token(con):
    import pytest
    from fastapi import HTTPException
    from app import security, db
    uid = 1
    con.commit()                                  # le fixture garde une transaction ouverte : on la libère avant que security ouvre sa connexion
    t = security.new_token(uid, "test")
    assert t["token"].startswith("cpt_")
    assert con.execute("SELECT COUNT(*) FROM api_tokens WHERE token_hash=?", (t["token"],)).fetchone()[0] == 0     # jamais stocké en clair
    assert security.token_user("GET", "/api/health", t["token"]) == uid
    for method, path in [("POST", "/api/rules"), ("DELETE", "/api/products/1"), ("PUT", "/api/settings"), ("GET", "/api/tokens"),
                         ("GET", "/api/receipts/3/file"), ("GET", "/api/reports/2/download")]:
        with pytest.raises(HTTPException) as e:
            security.token_user(method, path, t["token"])
        assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        security.token_user("GET", "/api/health", "cpt_faux")
    assert e.value.status_code == 401
    con.execute("UPDATE api_tokens SET expires_at='2000-01-01 00:00:00'"); con.commit()
    with pytest.raises(HTTPException) as e:
        security.token_user("GET", "/api/health", t["token"])
    assert e.value.status_code == 401                                                                          # expiré


def test_other_income_gets_levies_in_sold_parcel_months(con):
    from app import health, profit
    for i, (oid, name, gross) in enumerate([("b1", "#3101", 5000), ("b2", "#3102", 6000)]):
        con.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,?,0,'paid','')", (oid, name, f"2026-12-0{i + 2}", f"2026-12-0{i + 2}", gross))
        con.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES(?,1,'Plante autre',1,500)", (oid,))
        con.execute("INSERT INTO shipments(ref,order_name,date,cost_cents) VALUES(?,?,?,300)", (f"q{i}", name, f"2026-12-0{i + 2}"))
    con.execute("INSERT INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents,cost_confirmed) VALUES('Plante autre','',1,NULL,100,500,1)")
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('dep1','2026-12-04','DEPOT ESPECES',20000,'Autre','recette','x')")
    con.commit()
    h = health.month_ratios(con, 2026, 12)
    p = profit.month_profit(con, 2026, 12)
    assert h["ca_cents"] == p["revenue_cents"] + 20000
    # les 200 € hors commandes supportent leur part d'URSSAF et d'impôt : net = net des commandes + 200 € − cotisations − impôt sur ces 200 €
    extra_cost = round(20000 * p["urssaf_rate"]) + round(20000 * p["tax_rate"])
    assert h["net_cents"] == p["full_net_cents"] + 20000 - extra_cost


def test_internal_category_forces_ignore(con):
    from app import main
    con.execute("INSERT INTO transactions(uid,date,label,amount_cents,category,kind,account) VALUES('iv1','2026-04-03','DEPOT ESPECES',55000,'A classer','recette','x')")
    con.commit()
    tid = con.execute("SELECT id FROM transactions WHERE uid='iv1'").fetchone()[0]
    main.patch_tx(tid, main.TxPatch(category="Virement interne"), uid=1)           # on ne touche qu'à la catégorie : le type suit
    assert con.execute("SELECT kind FROM transactions WHERE id=?", (tid,)).fetchone()[0] == "ignore"
    main.patch_tx(tid, main.TxPatch(category="Autre", kind="recette"), uid=1)      # un type choisi explicitement est respecté
    assert con.execute("SELECT kind FROM transactions WHERE id=?", (tid,)).fetchone()[0] == "recette"
