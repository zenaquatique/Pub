"""Parcours complet de bout en bout, API Shopify et Gemini simulées (transport httpx factice)."""
import json

import httpx
import pyotp
from fastapi.testclient import TestClient

from app import config, db, main, security
from tests.test_core import BP_CSV, _pdf

ORD = lambda i, price, d, refunds=(): {
    "id": i, "name": f"#{i}", "total_price": price, "financial_status": "paid", "test": False,
    "created_at": f"{d}T10:00:00+01:00", "processed_at": f"{d}T10:00:00+01:00",
    "refunds": list(refunds), "customer": {"first_name": "Léa", "last_name": "M"}}


def fake_transport():
    def handler(req: httpx.Request):
        u = str(req.url)
        if "gemini" in u or "generativelanguage" in u:
            body = {"supplier": "OVH SAS", "doc_date": "2026-01-07", "amount_ttc": 24.0, "category": "Logiciels et abonnements"}
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}]})
        if "oauth/access_token" in u:
            assert b"client_credentials" in req.content
            return httpx.Response(200, json={"access_token": "shpat_test", "expires_in": 86399})
        assert req.headers.get("x-shopify-access-token") == "shpat_test"
        if "orders.json" in u:
            if "page_info=2" in u:
                return httpx.Response(200, json={"orders": [ORD(2, "80.50", "2026-02-11")]})
            return httpx.Response(200, json={"orders": [ORD(1, "1234.56", "2026-01-02")]},
                                  headers={"link": '<https://s1aeuj-nn.myshopify.com/admin/api/2025-01/orders.json?page_info=2>; rel="next"'})
        if "payouts.json" in u:
            return httpx.Response(200, json={"payouts": [{"id": 77, "date": "2026-01-03", "amount": "1234.56", "status": "paid"}]})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_full_flow(monkeypatch):
    monkeypatch.setattr(config, "SHOPIFY_SHOP", "s1aeuj-nn.myshopify.com")
    monkeypatch.setattr(config, "SHOPIFY_ACCESS_TOKEN", "")
    monkeypatch.setattr(config, "SHOPIFY_CLIENT_ID", "cid")
    monkeypatch.setattr(config, "SHOPIFY_CLIENT_SECRET", "sec")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake")
    real_client, real_post = httpx.Client, httpx.post
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=fake_transport(), **kw))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: real_client(transport=fake_transport()).post(url, **kw))

    db.init()
    with db.db() as c:
        for t in ("users", "transactions", "orders", "refunds", "payouts", "receipts", "settings", "reports"):
            c.execute(f"DELETE FROM {t}")
    uri = security.create_user("e2e@example.com", "mot-de-passe-e2e-123")
    cl = TestClient(main.app)
    code = pyotp.TOTP(uri.split("secret=")[1].split("&")[0]).now()
    assert cl.post("/api/login", json={"email": "e2e@example.com", "password": "mot-de-passe-e2e-123", "code": code}).status_code == 200

    # 1. Shopify (2 pages) + versements
    r = cl.post("/api/shopify/sync").json()
    assert r["orders"] == 2 and r["payouts"] == 1
    # 2. Import bancaire : le versement Shopify se rapproche du crédit de 1 234,56 €
    r = cl.post("/api/bank/import", files={"file": ("e.csv", BP_CSV.encode(), "text/csv")}).json()
    assert r["added"] == 4 and r["payouts_matched"] == 1
    orders = cl.get("/api/orders?month=2026-01").json()
    assert orders["payouts"][0]["tx_id"]
    # 3. Justificatif lu par l'IA (simulée) et rattaché à la dépense OVH
    up = cl.post("/api/receipts", files=[("files", ("ovh.pdf", _pdf("OVH\nTotal 24,00 EUR"), "application/pdf"))]).json()
    assert up[0]["parsed_by"] == "gemini" and up[0]["tx_id"]
    assert cl.get(f"/api/receipts/{up[0]['id']}/file").headers["content-type"] == "application/pdf"
    # 4. Chiffres : le virement Shopify n'est pas compté deux fois
    d = cl.get("/api/dashboard?year=2026").json()
    assert d["year"]["months"][0]["ca"] == 123456 and d["year"]["months"][1]["ca"] == 8050
    assert d["year"]["months"][0]["other_income"] == 0
    m = cl.get("/api/month?ym=2026-01").json()
    assert m["ca"] == 123456 and "urssaf_due_date" in m and cl.get("/api/month?ym=bad").status_code == 400
    u = cl.get("/api/urssaf?year=2026").json()
    assert len(u["months"]) == 12 and u["months"][0]["due"] > 0
    assert cl.get("/api/dashboard?year=2025").json()["year_num"] == 2025
    cat = cl.get("/api/month/category?ym=2026-01&category=Logiciels et abonnements").json()
    assert cat["total"] == sum(r["cents"] for r in cat["rows"]) and cat["rows"]
    # 5. Bilans PDF mensuel + annuel, téléchargeables
    for body in ({"kind": "mensuel", "period": "2026-01"}, {"kind": "annuel", "period": "2026"}):
        assert cl.post("/api/reports/generate", json=body).status_code == 200
    reps = cl.get("/api/reports").json()
    assert len(reps) == 2
    for rep in reps:
        dl = cl.get(f"/api/reports/{rep['id']}/download")
        assert dl.status_code == 200 and dl.content.startswith(b"%PDF")
    # 6. Tâche planifiée du 1er du mois
    from datetime import date
    from app import jobs
    jobs.monthly_job(date(2026, 3, 1))
    assert any(x["period"] == "2026-02" for x in cl.get("/api/reports").json())

