import io
from datetime import date

import pyotp
import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app import bank, db, fiscal, main, receipts, reports, security, shopify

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
        for t in ("transactions", "orders", "refunds", "payouts", "receipts", "settings", "reports"):
            c.execute(f"DELETE FROM {t}")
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
