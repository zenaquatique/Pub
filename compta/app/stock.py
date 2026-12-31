"""Gestion des stocks : lecture d'un tableur (CSV publié ou collé), seuils de réapprovisionnement, liste « à recommander »."""
import csv
import difflib
import io
import ipaddress
import math
import re
import socket
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlparse

import httpx

from . import products

CATEGORIES = {"plantes": "Plantes", "materiel": "Matériel et hardscape", "consommables": "Consommables", "crevettes": "Crevettes"}
MAX_BYTES = 5 * 1024 * 1024

# Mots-clés (sans accent, en minuscules) pour deviner la catégorie d'un article ; l'ordre compte.
_CAT_WORDS = [
    ("crevettes", ("crevette", "neocaridina", "caridina", "shrimp")),
    ("consommables", ("carton", "emballage", "engrais", "sol nutritif", "sable", "substrat", "pack help", "ruban", "etiquette", "sachet", "bulle")),
    ("materiel", ("rampe", "filtre", "cuve", "chauffage", "pierre", "roche", "racine", "dragon", "black rock", "blackrock", "bois", "pince",
                  "spatule", "ciseaux", "led", "pompe", "thermometre", "hardscape", "decor", "tuyau", "aquarium", "honeycomb", "honey")),
]

_NAME_HEADERS = ("produit", "nom", "article", "titre", "title", "product", "designation", "libelle", "item", "name")
_QTY_HEADERS = ("stock", "quantite", "qte", "qty", "inventaire", "inventory", "disponible", "available", "on hand", "en stock")
_MIN_HEADERS = ("seuil", "minimum", "mini", "min", "alerte", "reappro", "reorder")
_CAT_HEADERS = ("categorie", "category", "type", "famille", "collection")
_SUP_HEADERS = ("fournisseur", "supplier", "vendor")


def norm(s) -> str:
    return products.norm(str(s or ""))


def parse_number(v):
    """« 1 234,5 », « 12.5 », « 7 unités » -> float ; vide, « - », texte sans chiffre -> None."""
    s = str(v if v is not None else "").replace("\u202f", " ").replace("\xa0", " ").strip()
    m = re.search(r"-?\d(?:[\d\s.,]*\d)?", s)
    if not m:
        return None
    t = m.group(0).replace(" ", "")
    if "," in t and "." in t:                      # 1.234,5 ou 1,234.5 : le dernier séparateur est la virgule décimale
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    else:
        t = t.replace(",", ".")                    # une seule virgule = décimale (tableur français)
    try:
        return float(t)
    except ValueError:
        return None


def guess_category(name: str) -> str:
    n = norm(name)
    for cat, words in _CAT_WORDS:
        if any(w in n for w in words):
            return cat
    return "plantes"


def _pick(headers, wanted):
    nh = [norm(h) for h in headers]
    for w in wanted:                               # un en-tête exact d'abord, puis un en-tête qui contient le mot
        for i, h in enumerate(nh):
            if h == w:
                return i
    for w in wanted:
        for i, h in enumerate(nh):
            if h and w in h:
                return i
    return None


def _col(headers, label, auto):
    """Colonne choisie à la main (par son nom d'en-tête) sinon détection automatique."""
    if label:
        nl = norm(label)
        for i, h in enumerate(headers):
            if norm(h) == nl:
                return i
    return auto


def parse_table(text: str, col_name: str = "", col_qty: str = "") -> list[dict]:
    text = (text or "").lstrip("\ufeff")
    if not text.strip():
        return []
    if text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        raise ValueError("Ce lien renvoie une page web, pas un tableau. Dans Google Sheets : Partager › « Tous les utilisateurs disposant du lien » "
                         "en lecteur (ou Fichier › Partager › Publier sur le Web › CSV), puis colle à nouveau le lien.")
    sample = text[:4000]
    delim = max(";,\t", key=lambda d: sample.count(d))
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        return []
    headers = rows[0]
    i_name = _col(headers, col_name, _pick(headers, _NAME_HEADERS))
    i_qty = _col(headers, col_qty, _pick(headers, _QTY_HEADERS))
    if i_name is None or i_qty is None:
        raise ValueError("Colonnes introuvables : il me faut au moins une colonne « Produit » et une colonne « Stock » "
                         "(ou leurs noms exacts dans les réglages). En-têtes vus : " + ", ".join(h.strip() for h in headers if h.strip())[:200])
    i_min, i_cat, i_sup = _pick(headers, _MIN_HEADERS), _pick(headers, _CAT_HEADERS), _pick(headers, _SUP_HEADERS)
    out, seen = [], set()
    for r in rows[1:]:
        get = lambda i: (r[i].strip() if i is not None and i < len(r) else "")
        name = get(i_name)
        qty = parse_number(get(i_qty))
        if not name or qty is None or norm(name) in seen:
            continue
        seen.add(norm(name))
        item = {"name": name, "qty": qty}
        mn = parse_number(get(i_min))
        if mn is not None:
            item["min_qty"] = mn
        cat = norm(get(i_cat))
        for key, label in CATEGORIES.items():
            if cat and (cat == key or cat == norm(label) or cat.rstrip("s") == key.rstrip("s")):
                item["category"] = key
        if get(i_sup):
            item["supplier"] = get(i_sup)
        out.append(item)
    return out


def upsert(con, rows: list[dict], source: str) -> dict:
    """Met à jour les quantités ; ne touche ni aux seuils ni aux catégories que tu as réglés toi-même."""
    now = datetime.now().isoformat(timespec="seconds")
    created = updated = 0
    hidden = {r["key"] for r in con.execute("SELECT key FROM stock_ignored")}
    for r in rows:
        key = norm(r["name"])
        if key in hidden:                      # article supprimé du suivi : la synchro ne le recrée pas
            continue
        cur = con.execute("SELECT * FROM stock_items WHERE key=?", (key,)).fetchone()
        if cur is None:
            con.execute("INSERT INTO stock_items(key,name,category,qty,min_qty,target_qty,unit,supplier,note,updated_at,source) "
                        "VALUES(?,?,?,?,?,0,'',?,'',?,?)",
                        (key, r["name"].strip(), r.get("category") or guess_category(r["name"]), r["qty"], r.get("min_qty", 0),
                         r.get("supplier", ""), now, source))
            created += 1
        else:
            min_qty = cur["min_qty"] if cur["min_qty"] else r.get("min_qty", 0)
            con.execute("UPDATE stock_items SET qty=?, min_qty=?, supplier=CASE WHEN supplier='' THEN ? ELSE supplier END, updated_at=?, source=? WHERE id=?",
                        (r["qty"], min_qty, r.get("supplier", ""), now, source, cur["id"]))
            updated += 1
    snapshot(con)
    return {"created": created, "updated": updated}


# ---------- Lecture du tableur en ligne ----------
def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def normalize_url(url: str) -> str:
    """Lien « …/spreadsheets/d/ID/edit?gid=N » de Google Sheets -> lien d'export CSV de cette feuille."""
    u = urlparse((url or "").strip())
    if u.hostname == "docs.google.com":
        m = re.match(r"^/spreadsheets/d/([\w-]+)/(?:edit|view|htmlview|copy)?/?$", u.path)
        if m and m.group(1) != "e":
            gid = re.search(r"gid=(\d+)", u.query + "&" + u.fragment)
            return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")
    return (url or "").strip()


def check_url(url: str) -> str:
    u = urlparse(normalize_url(url))
    if u.scheme != "https" or not u.hostname:
        raise ValueError("Le lien doit commencer par https://")
    if not _public_host(u.hostname):
        raise ValueError("Adresse refusée : le lien doit pointer vers un site public.")
    return u.geturl()


def fetch_text(url: str) -> str:
    """Télécharge le CSV (au plus 3 redirections, toutes vérifiées, 5 Mo max)."""
    cur = check_url(url)       # normalise aussi les liens Google Sheets « edit »
    with httpx.Client(timeout=20, follow_redirects=False) as c:
        for _ in range(4):
            r = c.get(cur, headers={"User-Agent": "compta-stock"})
            if r.is_redirect and r.headers.get("location"):
                cur = check_url(urljoin(cur, r.headers["location"]))
                continue
            r.raise_for_status()
            if len(r.content) > MAX_BYTES:
                raise ValueError("Fichier trop gros (5 Mo maximum).")
            return r.content.decode(r.encoding or "utf-8", errors="replace")
    raise ValueError("Trop de redirections.")


def _set(con, key, value):
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, str(value)))


def get_conf(con) -> dict:
    g = lambda k: (con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone() or [""])[0]
    return {"url": g("stock_sheet_url"), "col_name": g("stock_col_name"), "col_qty": g("stock_col_qty"),
            "last_sync": g("stock_last_sync"), "last_msg": g("stock_last_msg")}


def save_conf(con, url: str, col_name: str, col_qty: str):
    if url.strip():
        check_url(url)
    _set(con, "stock_sheet_url", normalize_url(url))
    _set(con, "stock_col_name", col_name.strip())
    _set(con, "stock_col_qty", col_qty.strip())


def _remember(con, msg: str):
    _set(con, "stock_last_sync", datetime.now().isoformat(timespec="seconds"))
    _set(con, "stock_last_msg", msg)


def import_text(con, text: str, source: str = "collé") -> dict:
    cf = get_conf(con)
    rows = parse_table(text, cf["col_name"], cf["col_qty"])
    if not rows:
        raise ValueError("Aucune ligne exploitable (produit + quantité).")
    res = upsert(con, rows, source)
    res["rows"] = len(rows)
    _remember(con, f"{res['created']} créés, {res['updated']} mis à jour ({source})")
    return res


def sync(con) -> dict:
    cf = get_conf(con)
    if not cf["url"]:
        raise ValueError("Aucun lien de tableur enregistré.")
    try:
        text = fetch_text(cf["url"])
        return import_text(con, text, "tableur")
    except Exception as e:
        _remember(con, f"Échec : {e}")
        raise


# ---------- Vue d'ensemble et réapprovisionnement ----------
def _fmt(x):
    return int(x) if x == int(x) else round(x, 2)


def overview(con) -> dict:
    cat = products.Catalog(con)
    items = []
    for r in con.execute("SELECT * FROM stock_items ORDER BY name COLLATE NOCASE"):
        it = dict(r)
        p = cat.match(it["name"])
        it["unit_cost_cents"] = round(products.unit_cost_cents(p)) if p and products.unit_cost_cents(p) else None
        it["product_id"] = p["id"] if p else None
        it["to_reorder"] = bool(it["min_qty"] and it["qty"] <= it["min_qty"])
        if it["to_reorder"]:
            need = it["target_qty"] - it["qty"] if it["target_qty"] else it["min_qty"] * 2 - it["qty"]
            it["suggested_qty"] = _fmt(max(need, 1))
            it["suggested_cost_cents"] = round(it["suggested_qty"] * it["unit_cost_cents"]) if it["unit_cost_cents"] else None
            it["urgency"] = (it["qty"] / it["min_qty"]) if it["min_qty"] else 1
        else:
            it["suggested_qty"] = it["suggested_cost_cents"] = None
            it["urgency"] = 99
        for k in ("qty", "min_qty", "target_qty", "suggested_qty"):
            if it[k] is not None:
                it[k] = _fmt(it[k])
        items.append(it)
    reorder = sorted([i for i in items if i["to_reorder"]], key=lambda i: (i["urgency"], i["name"].lower()))
    return {"items": items, "reorder": reorder, "reorder_count": len(reorder),
            "reorder_cost_cents": sum(i["suggested_cost_cents"] or 0 for i in reorder),
            "categories": CATEGORIES, "conf": get_conf(con),
            "ignored": [dict(r) for r in con.execute("SELECT key,name FROM stock_ignored ORDER BY name COLLATE NOCASE")]}


def sync_job():
    from . import db
    try:
        with db.db() as con:
            if get_conf(con)["url"]:
                sync(con)
    except Exception:  # un tableur injoignable ne doit jamais faire tomber le planificateur
        pass
    from . import push
    push.check_job()          # notifie les articles passés sous leur seuil


# ---------- Seuils proposés d'après les ventes ----------
def _best_item(title_key: str, items: list) -> tuple | None:
    """Article du stock qui correspond le mieux à un titre de commande (None si rien de convaincant)."""
    best, score = None, 0.0
    for it in items:
        k = it["key"]
        if k == title_key:
            return it, 1.0
        r = difflib.SequenceMatcher(None, title_key, k).ratio()
        if r > score:
            best, score = it, r
    return (best, score) if best is not None and score >= 0.84 else None


def sales_by_item(con, days: int = 90, today: date | None = None) -> dict:
    """Unités vendues sur la période, par article du stock (les packs ne sont pas décomposés)."""
    today = today or date.today()
    since = (today - timedelta(days=days)).isoformat()
    items = [dict(r) for r in con.execute("SELECT id,key FROM stock_items")]
    sold: dict[int, float] = {}
    cache: dict[str, int | None] = {}
    for r in con.execute("SELECT l.title, SUM(l.qty) q FROM order_lines l JOIN orders o ON o.id=l.order_id "
                         "WHERE o.paid_date>=? GROUP BY l.title", (since,)):
        tk = norm(r["title"])
        if tk not in cache:
            m = _best_item(tk, items)
            cache[tk] = m[0]["id"] if m else None
        if cache[tk] is not None:
            sold[cache[tk]] = sold.get(cache[tk], 0) + r["q"]
    return sold


def suggest(con, weeks: float = 3, days: int = 90, today: date | None = None, ratio: float = 1.5) -> list[dict]:
    """Seuil = ventes de `weeks` semaines ; cible = seuil x ratio (1,5 par défaut). Arrondi à l'unité supérieure ; 0 si l'article n'a rien vendu."""
    weeks = max(0.5, min(float(weeks), 26))
    sold = sales_by_item(con, days, today)
    out = []
    for r in con.execute("SELECT id,name,category,qty,min_qty,target_qty FROM stock_items ORDER BY name COLLATE NOCASE"):
        q = sold.get(r["id"], 0)
        weekly = q / (days / 7)
        smin = math.ceil(weekly * weeks - 1e-9) if q else 0
        out.append({"id": r["id"], "name": r["name"], "category": r["category"], "qty": _fmt(r["qty"]), "min_qty": _fmt(r["min_qty"]),
                    "target_qty": _fmt(r["target_qty"]), "sold": _fmt(q), "weekly": round(weekly, 2),
                    "suggest_min": smin, "suggest_target": math.ceil(smin * ratio - 1e-9)})
    return out


def apply_thresholds(con, rows: list[dict]) -> int:
    n = 0
    for r in rows:
        mn, tg = float(r["min_qty"]), float(r.get("target_qty", 0))
        if mn < 0 or tg < 0:
            continue
        n += con.execute("UPDATE stock_items SET min_qty=?, target_qty=? WHERE id=?", (mn, tg, int(r["id"]))).rowcount
    return n


# ---------- Historique et tableau de bord ----------
def snapshot(con, today: date | None = None) -> None:
    """Photo du stock du jour (une ligne par article et par jour ; la dernière photo du jour l'emporte)."""
    day = (today or date.today()).isoformat()
    con.execute("INSERT OR REPLACE INTO stock_history(day,item_id,qty) SELECT ?,id,qty FROM stock_items", (day,))


def dashboard(con, days: int = 90, today: date | None = None) -> dict:
    today = today or date.today()
    ov = overview(con)
    items = ov["items"]
    sold = sales_by_item(con, days, today)
    value = lambda i: (max(i["qty"], 0) * i["unit_cost_cents"]) if i["unit_cost_cents"] else 0
    by_cat = {}
    for i in items:
        c = by_cat.setdefault(i["category"], {"label": CATEGORIES[i["category"]], "count": 0, "units": 0, "value_cents": 0, "out": 0, "unpriced": 0})
        c["count"] += 1; c["units"] += max(i["qty"], 0); c["value_cents"] += round(value(i)); c["unpriced"] += 1 if i["qty"] > 0 and not i["unit_cost_cents"] else 0; c["out"] += 1 if i["qty"] <= 0 and sold.get(i["id"]) else 0
    # couverture : combien de jours tient le stock au rythme des ventes récentes
    cover, dormant = [], []
    for i in items:
        q = sold.get(i["id"], 0)
        if q > 0:
            daily = q / days
            cover.append({"id": i["id"], "name": i["name"], "qty": max(i["qty"], 0), "sold": _fmt(q), "days": round(max(i["qty"], 0) / daily) if daily else None})
        elif i["qty"] > 0:
            dormant.append({"id": i["id"], "name": i["name"], "qty": i["qty"], "category": i["category"], "value_cents": round(value(i))})
    cover.sort(key=lambda x: (x["days"], x["name"].lower()))
    dormant.sort(key=lambda x: (-x["value_cents"], -x["qty"]))
    # évolution : unités et valeur par jour (valeur au coût actuel)
    cost = {i["id"]: i["unit_cost_cents"] or 0 for i in items}
    hist: dict[str, dict] = {}
    for r in con.execute("SELECT day,item_id,qty FROM stock_history WHERE day>=? ORDER BY day", ((today - timedelta(days=days)).isoformat(),)):
        h = hist.setdefault(r["day"], {"day": r["day"], "units": 0, "value_cents": 0})
        h["units"] += r["qty"]; h["value_cents"] += round(r["qty"] * cost.get(r["item_id"], 0))
    series = [{"day": d["day"], "units": _fmt(d["units"]), "value_cents": d["value_cents"]} for d in hist.values()]
    # derniers mouvements : variations d'un jour de photo à l'autre
    moves = []
    names = {i["id"]: i["name"] for i in items}
    last: dict[int, tuple] = {}
    for r in con.execute("SELECT day,item_id,qty FROM stock_history ORDER BY day, item_id"):
        prev = last.get(r["item_id"])
        if prev is not None and prev[1] != r["qty"] and r["item_id"] in names:
            moves.append({"day": r["day"], "name": names[r["item_id"]], "from": _fmt(prev[1]), "to": _fmt(r["qty"]), "delta": _fmt(r["qty"] - prev[1])})
        last[r["item_id"]] = (r["day"], r["qty"])
    moves.sort(key=lambda m: (m["day"], m["name"]), reverse=True)
    return {"items_count": len(items), "units": _fmt(sum(max(i["qty"], 0) for i in items)), "value_cents": sum(round(value(i)) for i in items),
            "unpriced": sum(1 for i in items if i["qty"] > 0 and not i["unit_cost_cents"]),
            "unpriced_items": sorted(({"id": i["id"], "name": i["name"], "qty": i["qty"], "category": i["category"], "product_id": i["product_id"]} for i in items if i["qty"] > 0 and not i["unit_cost_cents"]), key=lambda x: (-x["qty"], x["name"].lower()))[:60],
            "out_of_stock": sum(1 for i in items if i["qty"] <= 0 and sold.get(i["id"])), "reorder_count": ov["reorder_count"],
            "reorder_cost_cents": ov["reorder_cost_cents"], "categories": list(by_cat.values()), "cover": cover[:15], "dormant": dormant[:15],
            "dormant_count": len(dormant), "dormant_value_cents": sum(d["value_cents"] for d in dormant), "series": series, "moves": moves[:30]}


def item_history(con, item_id: int, days: int = 365) -> dict | None:
    it = con.execute("SELECT id,name,qty,min_qty FROM stock_items WHERE id=?", (item_id,)).fetchone()
    if not it:
        return None
    since = (date.today() - timedelta(days=days)).isoformat()
    pts = [{"day": r["day"], "qty": _fmt(r["qty"])} for r in con.execute("SELECT day,qty FROM stock_history WHERE item_id=? AND day>=? ORDER BY day", (item_id, since))]
    moves, prev = [], None
    for p in pts:
        if prev is not None and p["qty"] != prev:
            moves.append({"day": p["day"], "from": prev, "to": p["qty"], "delta": _fmt(p["qty"] - prev)})
        prev = p["qty"]
    return {"id": it["id"], "name": it["name"], "qty": _fmt(it["qty"]), "min_qty": _fmt(it["min_qty"]), "points": pts, "moves": moves[::-1][:15],
            "sold_90": _fmt(sales_by_item(con, 90).get(item_id, 0))}
