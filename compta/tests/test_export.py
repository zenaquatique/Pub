import json
from datetime import date

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import db, export, main, stock


@pytest.fixture()
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "KEY_FILE", tmp_path / "sa.json")
    monkeypatch.setattr(export, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(export, "XLSX_FILE", tmp_path / "exports" / "z.xlsx")
    db.init()
    with db.db() as c:
        for t in ("orders", "order_lines", "products", "stock_items", "stock_history", "refunds", "transactions", "shipments"):
            c.execute(f"DELETE FROM {t}")
        c.execute("INSERT INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents,cost_confirmed) VALUES('Rotala test','',1,NULL,200,500,1)")
        c.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer,shipping_cents,discount_cents) VALUES('o1','#1001','2026-12-10','2026-12-10',1500,0,'paid','Client Secret',0,0)")
        c.execute("INSERT INTO order_lines VALUES('o1',0,'Rotala test',2,500)")
        c.execute("INSERT INTO order_lines VALUES('o1',1,'=HYPERLINK(\"http://x\")',1,500)")
        stock.upsert(c, [{"name": "Rotala test", "qty": 7, "min_qty": 3}], "manuel")
        c.commit()
        yield c


def _key():
    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return json.dumps({"type": "service_account", "client_email": "bot@proj.iam.gserviceaccount.com", "private_key": pem})


def test_sheet_id_from_link_or_id():
    assert export.sheet_id("https://docs.google.com/spreadsheets/d/1abcDEF_ghiJKLmnop-QRST12345/edit?gid=0#gid=0") == "1abcDEF_ghiJKLmnop-QRST12345"
    assert export.sheet_id("1abcDEF_ghiJKLmnop-QRST12345") == "1abcDEF_ghiJKLmnop-QRST12345"
    assert export.sheet_id("nimporte quoi") == "" and export.sheet_id("") == ""


def test_tables_contain_sales_margin_stock_and_no_customer_name(con):
    t = {x["name"]: x for x in export.build_tables(con, date(2027, 1, 1))}
    assert set(t) >= {"Produits", "Ventes par mois", "Résumé mensuel", "Commandes", "Lignes de commandes", "Stock", "Mouvements de stock", "Stock par jour", "Infos"}
    prod = {r[0]: r for r in t["Produits"]["rows"]}["Rotala test"]
    assert prod[2] == 2.0 and prod[3] == 5.0 and prod[4] == 3.0 and prod[6] == 7      # coût, prix, marge unité, stock
    assert prod[10] == 2 and prod[14] == 10.0                                         # 2 vendus, CA 10 €
    ln = [r for r in t["Lignes de commandes"]["rows"] if r[3] == "Rotala test"][0]
    assert ln[4] == 2 and ln[6] == 10.0 and ln[8] == 4.0 and ln[9] == 6.0             # qté, CA, coût, marge
    assert t["Résumé mensuel"]["rows"][0][0] == "2026-12"
    assert "Client Secret" not in json.dumps(t, ensure_ascii=False)                   # jamais de nom de client
    assert t["Stock"]["rows"][0][10] == ""                                            # 7 > seuil 3 : pas à recommander


def test_xlsx_never_turns_text_into_formula(con):
    from io import BytesIO
    from openpyxl import load_workbook
    wb = load_workbook(BytesIO(export.to_xlsx(export.build_tables(con, date(2027, 1, 1)))))
    cells = [c for row in wb["Lignes de commandes"].iter_rows(min_row=2) for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert cells and all(c.data_type == "s" for c in cells)


def test_key_validation_and_storage(con):
    with pytest.raises(ValueError):
        export.save_key("pas du json")
    with pytest.raises(ValueError):
        export.save_key(json.dumps({"type": "authorized_user"}))
    assert export.save_key(_key()) == "bot@proj.iam.gserviceaccount.com"
    assert oct(export.KEY_FILE.stat().st_mode)[-3:] == "600" and export.key_email() == "bot@proj.iam.gserviceaccount.com"
    assert "private_key" not in json.dumps(export.get_conf(con))                     # la clé n'est jamais renvoyée
    export.delete_key()
    assert not export.KEY_FILE.exists()


def test_push_google_with_fake_server_and_clear_errors(con):
    export.save_key(_key())
    calls, cleared, grids = [], [], []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path))
        if req.url.path.endswith("values:batchClear"):
            cleared.extend(json.loads(req.content)["ranges"])
        if req.url.path.endswith(":batchUpdate") and b"updateSheetProperties" in req.content:
            grids.append(json.loads(req.content)["requests"][0]["updateSheetProperties"]["properties"]["gridProperties"])
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok"})
        assert req.headers["authorization"] == "Bearer tok"
        if req.method == "GET":
            return httpx.Response(200, json={"sheets": [{"properties": {"sheetId": 0, "title": "Infos"}}]})
        if req.url.path.endswith(":batchUpdate") and b"addSheet" in req.content:
            n = json.loads(req.content)["requests"]
            return httpx.Response(200, json={"replies": [{"addSheet": {"properties": {"sheetId": i + 1, "title": r["addSheet"]["properties"]["title"]}}} for i, r in enumerate(n)]})
        return httpx.Response(200, json={})
    tables = export.build_tables(con, date(2027, 1, 1))
    res = export.push_google(tables, "1abcDEF_ghiJKLmnop-QRST12345", httpx.Client(transport=httpx.MockTransport(handler)))
    assert res["tab"] == "info marketing" and res["tables"] == len(tables)
    assert grids and grids[0]["rowCount"] >= len(export.combine(tables)[0]) + 50         # l'onglet est agrandi avant d'écrire (erreur Google A4001)
    assert cleared == ["'info marketing'"]                                           # seul cet onglet est effacé : les autres ne sont jamais touchés
    assert any(p.endswith("values:batchUpdate") for _, p in calls)

    denied = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"access_token": "t"}) if r.url.host == "oauth2.googleapis.com"
                                                         else httpx.Response(403, json={"error": {"message": "The caller does not have permission"}})))
    with pytest.raises(RuntimeError) as e:
        export.push_google(tables, "1abcDEF_ghiJKLmnop-QRST12345", denied)
    assert "bot@proj.iam.gserviceaccount.com" in str(e.value) and "Éditeur" in str(e.value)


def test_run_writes_excel_and_records_status(con):
    res0 = export.run(con)                                 # aucun lien : le message le dit clairement
    assert "aucun lien" in res0["message"]
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('export_sheet','1abcDEF_ghiJKLmnop-QRST12345')")
    con.commit()
    res = export.run(con)                                  # lien présent mais pas de clé : Excel quand même, message clair
    assert res["ok"] is False and "clé" in res["message"] and export.XLSX_FILE.exists()
    assert export.get_conf(con)["last_ok"] is False


def test_export_routes_and_read_only_token_cannot_download(con):
    from app import security
    with pytest.raises(Exception):
        main.export_settings(main.ExportSheet(sheet="n'importe quoi"), uid=1)
    main.export_settings(main.ExportSheet(sheet="https://docs.google.com/spreadsheets/d/1abcDEF_ghiJKLmnop-QRST12345/edit"), uid=1)
    assert main.export_conf(uid=1)["sheet"] == "1abcDEF_ghiJKLmnop-QRST12345"
    assert main.export_download(uid=1).body[:2] == b"PK"        # fichier .xlsx valide (zip)
    from fastapi import HTTPException
    con.commit()
    t = security.new_token(1, "test")
    for method, path in [("GET", "/api/export/download"), ("PUT", "/api/export/key"), ("POST", "/api/export/run")]:
        with pytest.raises(HTTPException) as e:
            security.token_user(method, path, t["token"])       # le jeton lecture seule ne télécharge pas le fichier et n'écrit rien
        assert e.value.status_code == 403


def test_all_tables_stacked_in_one_tab(con):
    tables = export.build_tables(con, date(2027, 1, 1))
    grid, titles, heads = export.combine(tables)
    assert grid[0] == ["=== INFOS ==="] and grid[1] == tables[0]["header"]
    order = [grid[n][0] for n in titles]
    assert order[:3] == ["=== INFOS ===", "=== RÉSUMÉ MENSUEL ===", "=== PRODUITS ==="] and order[-1] == "=== LIGNES DE COMMANDES ==="
    assert all(grid[h] for h in heads) and len(grid) == sum(len(t["rows"]) + 3 for t in tables)
    with pytest.raises(ValueError):
        export.push_google(tables, "1abcDEF_ghiJKLmnop-QRST12345", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))), tab="it's")


def test_google_formatting_requests_and_rounded_percentages(con):
    tables = export.build_tables(con, date(2027, 1, 1))
    grid, titles, heads = export.combine(tables)
    req = export.format_requests(7, tables, grid, titles, heads)
    patterns = {r["repeatCell"]["cell"]["userEnteredFormat"]["numberFormat"]["pattern"] for r in req
                if "repeatCell" in r and "numberFormat" in r["repeatCell"]["cell"].get("userEnteredFormat", {})}
    assert patterns == {export.EUR_FMT, export.PCT_FMT} and any("updateDimensionProperties" in r for r in req)
    assert req[0]["repeatCell"]["fields"] == "userEnteredFormat"                     # repart d'une feuille propre chaque jour
    monthly = {t["name"]: t for t in tables}["Résumé mensuel"]
    for row in monthly["rows"]:
        assert row[5] is None or round(row[5], 1) == row[5]                          # plus de 74,42826009 %
    assert "Vendus 12 mois" in {t["name"]: t for t in tables}["Produits"]["header"]
    assert export.kind("Marge brute %") == "pct" and export.kind("CA €") == "eur" and export.kind("Stock") == "num"
