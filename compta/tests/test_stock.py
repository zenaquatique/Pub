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


def test_suggested_thresholds_follow_sales(sc):
    from datetime import date
    sc.execute("DELETE FROM orders"); sc.execute("DELETE FROM order_lines")
    stock.upsert(sc, [{"name": "Hygrophila polysperma", "qty": 3}, {"name": "Cryptocoryne lucens", "qty": 9}, {"name": "Rampe LED 54/64", "qty": 2}], "manuel")
    today = date(2026, 12, 30)
    for i, (title, q, d) in enumerate([("Hygrophila Polysperma", 26, "2026-12-01"), ("Hygrophila polysperma", 26, "2026-11-10"),
                                       ("Rampe LED 54/64", 1, "2026-10-20"), ("Pack Débutant", 9, "2026-12-02"), ("Plante trop ancienne", 50, "2026-06-01")]):
        sc.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES(?,?,?,?,?,0,'paid','')", (f"o{i}", f"#{i}", d, d, 1000))
        sc.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES(?,1,?,?,100)", (f"o{i}", title, q))
    sg = {x["name"]: x for x in stock.suggest(sc, weeks=3, days=90, today=today)}
    h = sg["Hygrophila polysperma"]
    assert h["sold"] == 52 and h["suggest_min"] == 13 and h["suggest_target"] == 20     # 52 en 90 j = 4,05 / semaine -> 12,2 -> 13
    assert sg["Rampe LED 54/64"]["suggest_min"] == 1                                    # petite vente : au moins 1
    assert sg["Cryptocoryne lucens"]["suggest_min"] == 0                                # rien vendu : pas d'alerte
    n = stock.apply_thresholds(sc, [{"id": h["id"], "min_qty": 13, "target_qty": 26}])
    assert n == 1 and stock.overview(sc)["reorder_count"] == 1                          # stock 3 <= 13


def test_history_dashboard_and_moves(sc):
    from datetime import date, timedelta
    sc.execute("DELETE FROM stock_history"); sc.execute("DELETE FROM orders"); sc.execute("DELETE FROM order_lines")
    stock.upsert(sc, [{"name": "Egeria densa", "qty": 10}, {"name": "Dormeur", "qty": 4}], "manuel")
    iid = sc.execute("SELECT id FROM stock_items WHERE name='Egeria densa'").fetchone()["id"]
    today = date(2026, 12, 30)
    sc.execute("DELETE FROM stock_history")
    sc.execute("INSERT INTO stock_history VALUES(?,?,?)", ((today - timedelta(days=5)).isoformat(), iid, 10))
    sc.execute("INSERT INTO stock_history VALUES(?,?,?)", (today.isoformat(), iid, 4))
    sc.execute("UPDATE stock_items SET qty=4 WHERE id=?", (iid,))
    sc.execute("INSERT INTO orders(id,name,paid_date,created_date,gross_cents,refunded_cents,status,customer) VALUES('o1','#1','2026-12-20','2026-12-20',1000,0,'paid','')")
    sc.execute("INSERT INTO order_lines(order_id,line_no,title,qty,price_cents) VALUES('o1',1,'Egeria densa',9,100)")
    d = stock.dashboard(sc, days=90, today=today)
    assert d["units"] == 8 and d["items_count"] == 2
    assert [x["units"] for x in d["series"]] == [10, 4]
    assert d["moves"][0]["name"] == "Egeria densa" and d["moves"][0]["delta"] == -6
    assert d["cover"][0]["name"] == "Egeria densa" and d["cover"][0]["days"] == 40      # 4 en stock, 9 vendus en 90 j = 0,1 / j
    assert [x["name"] for x in d["dormant"]] == ["Dormeur"] and d["dormant_count"] == 1
    assert stock.dashboard(sc)["categories"]


def test_item_history(sc):
    from datetime import date, timedelta
    sc.execute("DELETE FROM stock_history"); sc.execute("DELETE FROM orders"); sc.execute("DELETE FROM order_lines")
    stock.upsert(sc, [{"name": "Egeria densa", "qty": 10}], "manuel")
    iid = sc.execute("SELECT id FROM stock_items").fetchone()["id"]
    sc.execute("DELETE FROM stock_history")
    for n, q in ((3, 10), (2, 4), (0, 14)):
        sc.execute("INSERT INTO stock_history VALUES(?,?,?)", ((date.today() - timedelta(days=n)).isoformat(), iid, q))
    h = stock.item_history(sc, iid)
    assert [p["qty"] for p in h["points"]] == [10, 4, 14]
    assert [m["delta"] for m in h["moves"]] == [10, -6]            # le plus récent d'abord
    assert stock.item_history(sc, 99999) is None


def test_push_subscribe_send_and_cleanup(sc, tmp_path, monkeypatch):
    from app import push
    monkeypatch.setattr(push, "KEY_FILE", tmp_path / "vapid.pem")
    sc.execute("DELETE FROM push_subscriptions")
    assert len(push.public_key()) > 80 and (tmp_path / "vapid.pem").exists()            # clé créée à la demande, hors dépôt
    with pytest.raises(ValueError):
        push.subscribe(sc, {"endpoint": "http://x", "keys": {"p256dh": "a", "auth": "b"}})
    push.subscribe(sc, {"endpoint": "https://push.example/abc", "keys": {"p256dh": "a", "auth": "b"}})
    push.subscribe(sc, {"endpoint": "https://push.example/dead", "keys": {"p256dh": "a", "auth": "b"}})
    calls = []
    def fake(subscription_info, data, **kw):
        calls.append(subscription_info["endpoint"])
        if subscription_info["endpoint"].endswith("dead"):
            from pywebpush import WebPushException
            class R: status_code = 410
            raise WebPushException("gone", response=R())
    out = push.send_all(sc, "t", "b", sender=fake)
    assert (out["sent"], out["removed"], out["failed"]) == (1, 1, 0) and sc.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0] == 1
    sc.execute("DELETE FROM stock_items")
    assert push.weekly_message(sc) is None
    sent = []
    fake2 = lambda subscription_info, data, **kw: sent.append(data)
    sc.execute("DELETE FROM stock_alerts")
    push.subscribe(sc, {"endpoint": "https://push.example/abc", "keys": {"p256dh": "a", "auth": "b"}})
    stock.upsert(sc, [{"name": "Egeria", "qty": 9, "min_qty": 5}], "manuel")
    assert push.check_crossings(sc, sender=fake2) is None                                   # au-dessus du seuil : rien
    stock.upsert(sc, [{"name": "Egeria", "qty": 2}], "manuel")
    assert push.check_crossings(sc, sender=fake2)["sent"] == 1 and "Sous le seuil : Egeria" in sent[0]
    assert push.check_crossings(sc, sender=fake2) is None                                   # déjà prévenu : pas de répétition
    stock.upsert(sc, [{"name": "Egeria", "qty": 20}], "manuel")
    assert push.check_crossings(sc, sender=fake2) is None                                   # remonté : ré-armé
    stock.upsert(sc, [{"name": "Egeria", "qty": 1}], "manuel")
    assert push.check_crossings(sc, sender=fake2)["sent"] == 1 and len(sent) == 2           # nouveau passage : nouvelle notification
    assert push.weekly_message(sc)[0].startswith("À recommander cette semaine : 1 article")


def test_deleted_item_is_not_recreated_and_negative_stock_does_not_skew(sc):
    sc.execute("DELETE FROM stock_ignored")
    stock.upsert(sc, [{"name": "Formation standard", "qty": -3}, {"name": "Egeria", "qty": 5}], "tableur")
    sc.commit()
    iid = sc.execute("SELECT id FROM stock_items WHERE name='Formation standard'").fetchone()["id"]
    assert stock.dashboard(sc)["units"] == 5                                   # le -3 ne retranche plus rien
    sc.commit()
    main.stock_delete(iid, uid=1)
    res = stock.upsert(sc, [{"name": "Formation standard", "qty": -4}, {"name": "Egeria", "qty": 6}], "tableur")
    assert res == {"created": 0, "updated": 1}                                 # masqué : pas recréé
    assert [x["name"] for x in stock.overview(sc)["ignored"]] == ["Formation standard"]
    sc.commit()
    main.stock_unignore("formation standard", uid=1)
    assert stock.upsert(sc, [{"name": "Formation standard", "qty": 1}], "tableur")["created"] == 1


def test_sized_variants_are_not_confused_by_typo_matching(sc):
    from app import products
    sc.execute("DELETE FROM products WHERE name LIKE 'Chauffage EHEIM%'")
    sc.execute("INSERT INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents) VALUES('Chauffage EHEIM 100W','',1,NULL,1500,NULL)")
    cat = products.Catalog(sc)
    assert cat.match("Chauffage EHEIM 100W")["name"] == "Chauffage EHEIM 100W"
    assert cat.match("Chauffage EHEIM 125W") is None                 # autre puissance : pas le coût du 100W
