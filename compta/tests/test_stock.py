import pytest

from app import db, main, stock


@pytest.fixture()
def con():
    db.init()
    with db.db() as c:
        c.execute("DELETE FROM stock_items")
        c.execute("DELETE FROM settings")
        yield c


@pytest.fixture()
def sc(con):
    return con


def test_parse_number_french_formats():
    assert stock.parse_number("1 234,5") == 1234.5
    assert stock.parse_number("12.5") == 12.5
    assert stock.parse_number("7 unités") == 7
    assert stock.parse_number("1.234,5") == 1234.5
    assert stock.parse_number("") is None and stock.parse_number("-") is None and stock.parse_number("n/a") is None


def test_parse_table_detects_columns_and_delimiter():
    csv_text = "Produit;Stock;Seuil;Fournisseur\nCryptocoryne lucens;12;5;Plantes Fournisseur\nCuve nue 45L;3;1;\nLigne vide;;;\n"
    rows = stock.parse_table(csv_text)
    assert [r["name"] for r in rows] == ["Cryptocoryne lucens", "Cuve nue 45L"]
    assert rows[0]["qty"] == 12 and rows[0]["min_qty"] == 5 and rows[0]["supplier"] == "Plantes Fournisseur"
    shopify = "Title,Variant SKU,Available\nEgeria densa,E1,\"1 250\"\nSable blanc,S1,4\n"
    assert [x["qty"] for x in stock.parse_table(shopify)] == [1250.0, 4.0]


def test_parse_table_explicit_columns_and_error():
    text = "Désignation;Réf;Reste\nAnubias nana;A1;9\n"
    assert stock.parse_table(text, col_name="Désignation", col_qty="Reste")[0]["qty"] == 9
    with pytest.raises(ValueError):
        stock.parse_table("A;B\n1;2\n")


def test_categories_are_guessed():
    assert stock.guess_category("Neocaridina Orange Cherry") == "crevettes"
    assert stock.guess_category("Cuve Nue 375L Aquael") == "materiel"
    assert stock.guess_category("Sol nutritif") == "consommables"
    assert stock.guess_category("Hygrophila polysperma") == "plantes"


def test_upsert_keeps_manual_thresholds(sc):
    stock.upsert(sc, [{"name": "Egeria densa", "qty": 10}], "manuel")
    sc.execute("UPDATE stock_items SET min_qty=4, category='materiel'")
    res = stock.upsert(sc, [{"name": "egeria  densa", "qty": 3, "min_qty": 9}], "tableur")
    assert res == {"created": 0, "updated": 1}
    row = sc.execute("SELECT qty,min_qty,category FROM stock_items").fetchone()
    assert (row["qty"], row["min_qty"], row["category"]) == (3, 4, "materiel")   # quantité mise à jour, seuil et catégorie conservés


def test_reorder_list_and_cost(sc):
    sc.execute("INSERT OR IGNORE INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents) VALUES('Rotala test','',1,NULL,200,500)")
    stock.upsert(sc, [{"name": "Rotala test", "qty": 2, "min_qty": 5}, {"name": "Autre", "qty": 20, "min_qty": 5}, {"name": "Sans seuil", "qty": 0}], "manuel")
    ov = stock.overview(sc)
    assert [i["name"] for i in ov["reorder"]] == ["Rotala test"]          # 20 > 5 et seuil 0 = pas de rappel
    it = ov["reorder"][0]
    assert it["suggested_qty"] == 8 and it["suggested_cost_cents"] == 1600  # 2 × 5 − 2 = 8 unités à 2,00 €
    sc.execute("UPDATE stock_items SET target_qty=30 WHERE name='Rotala test'")
    assert stock.overview(sc)["reorder"][0]["suggested_qty"] == 28


def test_url_guard_blocks_private_and_http():
    for bad in ("http://example.com/x.csv", "https://127.0.0.1/x.csv", "https://localhost/x.csv", "ftp://x", ""):
        with pytest.raises(ValueError):
            stock.check_url(bad)


def test_import_endpoint_and_sync_without_url(sc):
    sc.commit()
    out = main.stock_import(main.StockText(text="Produit;Stock\nRacine spider;4\n"), uid=1)
    assert out["created"] == 1
    with pytest.raises(Exception):
        main.stock_sync(uid=1)                      # aucun lien enregistré
    main.stock_save(main.StockIn(name="Pince", category="materiel", qty=2, min_qty=3), uid=1)
    assert main.stock_overview(uid=1)["reorder_count"] == 1
    with pytest.raises(Exception):
        main.stock_save(main.StockIn(name="Pince", category="materiel"), uid=1)   # doublon


def test_google_sheets_edit_link_becomes_csv_export():
    edit = "https://docs.google.com/spreadsheets/d/ABC_def-123/edit?gid=987#gid=987"
    assert stock.normalize_url(edit) == "https://docs.google.com/spreadsheets/d/ABC_def-123/export?format=csv&gid=987"
    assert stock.normalize_url("https://docs.google.com/spreadsheets/d/ABC_def-123/edit") == "https://docs.google.com/spreadsheets/d/ABC_def-123/export?format=csv"
    pub = "https://docs.google.com/spreadsheets/d/e/2PACX-xyz/pub?output=csv"
    assert stock.normalize_url(pub) == pub                                  # déjà un lien CSV publié : inchangé
    assert stock.normalize_url("https://exemple.org/x.csv") == "https://exemple.org/x.csv"


def test_web_page_instead_of_csv_gives_clear_error():
    with pytest.raises(ValueError) as e:
        stock.parse_table("<!DOCTYPE html><html lang=\"de-DE\"><head><script>x</script></head></html>")
    assert "page web" in str(e.value) and "DOCTYPE" not in str(e.value)
