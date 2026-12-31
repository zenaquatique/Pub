"""Catalogue de coûts produits (prix d'achat) et rapprochement avec les lignes de commande Shopify."""
import difflib
import re
import unicodedata

# (nom, alias, unités par pot, coût du pot €, coût unité € si pas de pot, prix de vente unité €)
SEED = [
    ("Pince courbée", "pince courbé", 1, None, 2.00, 7.99),
    ("Spatule", "", 1, None, 2.00, 8.99),
    ("Ciseaux ondulés", "ciseaux ondulé", 1, None, 3.50, 9.99),
    ("Engrais liquide", "engrais liquide+", 1, None, 5.30, 9.99),
    ("Sable nature", "", 1, None, 2.95, 9.99),
    ("Sable blanc neige", "", 1, None, 5.15, 10.99),
    ("Rampe LED 94/104cm", "rampe led 94", 1, None, 36.85, 64.99),
    ("Rampe LED 64/74cm", "rampe led 64", 1, None, 26.05, 44.99),
    ("Rampe LED 54/64cm", "rampe led 54", 1, None, 22.75, 34.99),
    ("Chauffage eco 50W 20/50L", "chauffage eco", 1, None, 0.0, None),
    ("Formation standard", "formation", 1, None, 2.46, 9.99),
    ("Racines spider 25cm/30cm", "racines spider 25", 1, None, 4.60, 10.99),
    ("Racines spider 10cm/20cm", "racines spider 10", 1, None, 2.05, 6.99),
    ("Nymphaea lotus red", "nymphea lotus red", 1, None, 1.81, 4.99),
    ("Sol nutritif", "", 1, None, 5.30, 9.99),
    ("Anubias barteri var nana", "anubias barterie var nana", 2, 3.46, 0, 4.99),
    ("Dragon stone", "", 6, 14.40, 0, 5.99),
    ("Black rock", "", 6, 14.40, 0, 5.99),
    ("Bucephalandra Red Scorpio", "bucephalandra red scorpio", 3, 3.46, 0, 3.99),
    ("Pogostemon helferi", "pogostémon helferi", 5, 2.70, 0, 1.99),
    ("Lysimachia nummularia", "lysimachia numularia", 7, 1.81, 0, 1.99),
    ("Echinodorus argentinensis", "echinodorus argentensis", 2, 1.20, 0, 1.99),
    ("Ludwigia repens", "", 4, 1.20, 0, 1.50),
    ("Rotala rotundifolia", "rotala rotundifolia", 7, 1.96, 0, 1.50),
    ("Rotala H'ra", "rotala hra", 7, 2.16, 0, 1.50),
    ("Rotala laos", "", 7, 2.35, 0, 1.50),
    ("Limnobium laevigatum", "limnobium laevigatume", 6, 2.70, 0, 1.50),
    ("Cryptocoryne lucens", "", 7, 2.70, 0, 1.99),
    ("Cryptocoryne beckettii", "", 7, 2.70, 0, 1.99),
    ("Sagittaria subulata", "", 6, 2.70, 0, 1.50),
    ("Alternanthera reineckii Red Ruby", "alternanthera reineckii red ruby, alternanthéra reinickii red ruby", 5, 2.70, 0, 1.99),
    ("Vallisneria spiralis", "valisnéria spiralis, valisneria spiralis", 3, 2.70, 0, 1.99),
    ("Hygrophila corymbosa Compact", "hygrophilia corymbosa compact", 5, 2.70, 0, 1.50),
    ("Limnophila sessiliflora", "limnophilia senssiflora, limnophila senssiflora", 5, 1.20, 0, 0.99),
    ("Egeria densa", "", 5, 1.20, 0, 0.99),
    ("Hygrophila corymbosa", "hygrophilia corymbosa", 3, 1.28, 0, 1.99),
    ("Hygrophila polysperma", "", 4, 1.96, 0, 1.50),
]

# Ajouts ultérieurs : insérés une seule fois (une suppression par l'utilisateur reste définitive)
SEED_V2 = [
    ("Microsorium pteropus", "microsorium pteroptus", 2, 3.46, 0, 3.99),
    ("Microsorium pteropus Trident", "microsorium pteroptus trident", 3, 3.46, 0, 3.99),
]
SEED_V6 = [
    ("Echinodorus bleheri", "echinodorus bleheri", 2, 1.20, 0, 1.99),
    ("Micranthemum Monte Carlo", "micranthemum monte carlo, monte carlo", 2, 2.70, 0, 2.99),
    ("Épuisette à crevettes rigide", "epuisette a crevettes rigide, epuisette crevettes", 1, None, 1.79, 7.99),
]

SEED_V5 = [
    ("Taxiphyllum barbieri Bogor", "mousse de java taxiphyllum barbieri bogor, taxiphyllum barbieri 'bogor'", 2, 2.70, 0, 3.99),
    ("Taxiphyllum Taiwan Moss", "taxiphyllum taiwan moss, taiwan moss", 2, 2.70, 0, 3.99),
    ("Micranthemum umbrosum", "micranthemum umbrosum", 3, 2.70, 0, 2.99),
]
# noms Shopify des outils : (nom du produit du catalogue, alias à ajouter)
ALIASES_V5 = [("Ciseaux ondulés", "Ciseaux Aquascaping"), ("Pince courbée", "Pince Aquascaping"), ("Spatule", "Spatule Aquarium")]

SEED_V4 = [
    ("Hygrophila difformis", "hygrophila disformis", 4, 1.20, 0, 1.99),
]

SEED_V3 = [
    ("Mayaca fluviatilis", "mayaca fuvialtilis, mayaca fluvialtilis", 20, None, 0.30, 1.50),
]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9/]+", " ", s)).strip()


def unit_cost_cents(p) -> float:
    """Coût d'une unité vendue (centimes) : coût du pot ÷ unités par pot, sinon le coût unitaire saisi."""
    if p["pot_cost_cents"] is not None and p["units_per_pot"]:
        return p["pot_cost_cents"] / p["units_per_pot"]
    return float(p["unit_cost_cents"] or 0)


def _insert(con, rows):
    for name, alias, units, pot, unit, price in rows:
        con.execute("INSERT OR IGNORE INTO products(name,aliases,units_per_pot,pot_cost_cents,unit_cost_cents,price_cents) VALUES(?,?,?,?,?,?)",
                    (name, alias, units, round(pot * 100) if pot is not None else None, round(unit * 100),
                     round(price * 100) if price is not None else None))


def seed(con):
    if not con.execute("SELECT 1 FROM products LIMIT 1").fetchone():
        _insert(con, SEED)
    for key, rows in (("products_seed_v2", SEED_V2), ("products_seed_v3", SEED_V3), ("products_seed_v4", SEED_V4), ("products_seed_v5", SEED_V5), ("products_seed_v6", SEED_V6)):
        if not con.execute("SELECT 1 FROM settings WHERE key=?", (key,)).fetchone():
            _insert(con, rows)
            if key == "products_seed_v5":
                for name, alias in ALIASES_V5:
                    r = con.execute("SELECT aliases FROM products WHERE name=?", (name,)).fetchone()
                    if r and alias.lower() not in r["aliases"].lower():
                        con.execute("UPDATE products SET aliases=? WHERE name=?", (", ".join(x for x in (r["aliases"], alias) if x), name))
            con.execute("INSERT INTO settings(key,value) VALUES(?,'1')", (key,))


STOP = {"de", "du", "la", "le", "les", "des", "un", "une", "a", "et", "en", "pour", "avec", "au", "aux", "cm", "ml", "l", "pot", "plante", "plantes"}


def tokens(s: str) -> set[str]:
    out = set()
    for t in norm(s).replace("/", " ").split():
        if t in STOP:
            continue
        out.add(t[:-1] if len(t) > 3 and t[-1] in "sx" else t)      # pluriels : ciseaux/ciseau, pinces/pince
    return out


class Catalog:
    def __init__(self, con):
        self.items = []     # (clé normalisée, produit)
        for p in con.execute("SELECT * FROM products"):
            keys = {norm(p["name"])} | {norm(a) for a in (p["aliases"] or "").split(",") if a.strip()}
            for k in keys:
                if k:
                    self.items.append((k, dict(p)))

    def match(self, title: str):
        t = norm(title)
        cands = [t]
        head = norm(re.split(r"\s+-\s+|\s+\|\s+", title or "")[0])
        if head and head != t:
            cands.append(head)
        for c in cands:                       # 1) nom ou alias identique
            for k, p in self.items:
                if k == c:
                    return p
        for c in cands:                       # 2) le nom du produit est contenu dans le titre (le plus long gagne)
            hits = [(len(k), p) for k, p in self.items if len(k) >= 5 and re.search(rf"(^| ){re.escape(k)}( |$)", c)]
            if hits:
                return max(hits, key=lambda h: h[0])[1]
        tt = [tokens(c) for c in cands]       # 3) tous les mots du produit sont dans le titre (pluriels, ordre libre)
        hits = [(len(kt), p) for k, p in self.items for kt in [tokens(k)] if kt and any(kt <= x for x in tt)
                and any(len(w) >= 4 for w in kt)]
        if hits:
            return max(hits, key=lambda h: h[0])[1]
        best, score = None, 0.0               # 4) fautes de frappe (jamais si les nombres diffèrent : 100W ≠ 125W, 45L ≠ 375L)
        for c in cands:
            for k, p in self.items:
                if re.findall(r"\d+", c) != re.findall(r"\d+", k):
                    continue
                r = difflib.SequenceMatcher(None, c, k).ratio()
                if r > score:
                    best, score = p, r
        return best if score >= 0.86 else None

    def suggest(self, title: str):
        """Produit le plus proche (sans seuil), pour préremplir la liaison manuelle."""
        t = tokens(title)
        best, score = None, 0.0
        for k, p in self.items:
            kt = tokens(k)
            r = max(difflib.SequenceMatcher(None, norm(title), k).ratio(),
                    (len(t & kt) / len(t | kt)) if t | kt else 0)
            if r > score:
                best, score = p, r
        return best if score >= 0.35 else None
