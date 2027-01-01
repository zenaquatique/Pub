"""SQLite : schéma et accès. Tous les montants sont en centimes (entiers)."""
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL, totp_secret TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transactions(
  id INTEGER PRIMARY KEY, uid TEXT UNIQUE NOT NULL,
  date TEXT NOT NULL, label TEXT NOT NULL, amount_cents INTEGER NOT NULL,
  category TEXT NOT NULL DEFAULT 'A classer',
  kind TEXT NOT NULL DEFAULT 'depense',  -- recette | depense | payout | ignore
  note TEXT DEFAULT '', account TEXT NOT NULL DEFAULT 'Banque Populaire',
  imported_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS ix_tx_date ON transactions(date);
CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, name TEXT, paid_date TEXT, created_date TEXT,
  gross_cents INTEGER NOT NULL, refunded_cents INTEGER NOT NULL DEFAULT 0,
  status TEXT, customer TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_orders_paid ON orders(paid_date);
CREATE TABLE IF NOT EXISTS refunds(
  id TEXT PRIMARY KEY, order_id TEXT NOT NULL, date TEXT NOT NULL,
  cents INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_refunds_date ON refunds(date);
CREATE TABLE IF NOT EXISTS payouts(
  id TEXT PRIMARY KEY, date TEXT NOT NULL, amount_cents INTEGER NOT NULL,
  status TEXT, tx_id INTEGER);
CREATE TABLE IF NOT EXISTS receipts(
  id INTEGER PRIMARY KEY, filename TEXT NOT NULL, stored_path TEXT NOT NULL,
  uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP, supplier TEXT DEFAULT '',
  doc_date TEXT, amount_cents INTEGER, category TEXT DEFAULT '',
  parsed_by TEXT DEFAULT '', tx_id INTEGER, sha256 TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS reports(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, period TEXT NOT NULL,
  path TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(kind, period));
CREATE TABLE IF NOT EXISTS monthly_sales(
  month TEXT PRIMARY KEY, orders INTEGER NOT NULL DEFAULT 0, total_cents INTEGER NOT NULL,
  gross_cents INTEGER, source TEXT DEFAULT 'rapport Shopify');
CREATE TABLE IF NOT EXISTS shopify_fees(
  key TEXT PRIMARY KEY, date TEXT NOT NULL, status TEXT, charges_cents INTEGER NOT NULL DEFAULT 0,
  refunds_cents INTEGER NOT NULL DEFAULT 0, adjustments_cents INTEGER NOT NULL DEFAULT 0,
  fees_cents INTEGER NOT NULL DEFAULT 0, total_cents INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS api_tokens(           -- jetons d'accès en LECTURE SEULE (stockés hachés, jamais en clair)
  id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, label TEXT NOT NULL DEFAULT '', token_hash TEXT UNIQUE NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, expires_at TEXT NOT NULL, last_used_at TEXT);
CREATE TABLE IF NOT EXISTS planned_expenses(
  id INTEGER PRIMARY KEY, label TEXT NOT NULL, amount_cents INTEGER NOT NULL, order_date TEXT NOT NULL,
  debit_date TEXT, category TEXT NOT NULL DEFAULT 'Achats de marchandises', tx_id INTEGER);
CREATE TABLE IF NOT EXISTS urssaf_declared(
  month TEXT PRIMARY KEY, total_cents INTEGER NOT NULL);   -- montant réellement déclaré/prélevé par l'URSSAF (prime sur le calcul)
CREATE TABLE IF NOT EXISTS amex_statements(
  end_date TEXT PRIMARY KEY, due_cents INTEGER NOT NULL, debit_cents INTEGER, credit_cents INTEGER);
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, aliases TEXT NOT NULL DEFAULT '',
  units_per_pot INTEGER NOT NULL DEFAULT 1, pot_cost_cents INTEGER, unit_cost_cents INTEGER NOT NULL DEFAULT 0,
  price_cents INTEGER);
CREATE TABLE IF NOT EXISTS order_lines(
  order_id TEXT NOT NULL, line_no INTEGER NOT NULL, title TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 1,
  price_cents INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(order_id, line_no));
CREATE TABLE IF NOT EXISTS shipments(
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, order_name TEXT, date TEXT, carrier TEXT DEFAULT '',
  weight_g INTEGER, cost_cents INTEGER NOT NULL, source TEXT DEFAULT '', invoice TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_ship_order ON shipments(order_name);
CREATE TABLE IF NOT EXISTS stock_ignored(key TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_alerts(item_id INTEGER PRIMARY KEY, alerted_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS push_subscriptions(
  endpoint TEXT PRIMARY KEY, p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_history(
  day TEXT NOT NULL, item_id INTEGER NOT NULL, qty REAL NOT NULL, PRIMARY KEY(day, item_id));
CREATE TABLE IF NOT EXISTS stock_items(
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'plantes',
  qty REAL NOT NULL DEFAULT 0, min_qty REAL NOT NULL DEFAULT 0, target_qty REAL NOT NULL DEFAULT 0,
  unit TEXT NOT NULL DEFAULT '', supplier TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manuel');
CREATE TABLE IF NOT EXISTS category_rules(
  id INTEGER PRIMARY KEY, keyword TEXT NOT NULL, category TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'depense');
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


@contextmanager
def db():
    con = connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()


DEFAULT_RULES = [
    # Virements entre vos propres comptes (BP <-> Fortuneo/Amex) : ni recette ni dépense.
    ("OWEN GURY", "Virement interne", "ignore"),
    ("GURY OWEN", "Virement interne", "ignore"),
    ("VIREMENT VERS OWEN", "Virement interne", "ignore"),
    # Prélèvement mensuel de la carte American Express (différé) : règlement du relevé de carte.
    # Compté comme dépense seulement si le détail Amex n'est pas importé (sinon double emploi).
    ("AMERICAN EXPRESS", "Carte American Express", "settlement"),
    ("AMEX", "Carte American Express", "settlement"),
    ("FRAIS PRLV IMPAYE", "Frais bancaires", "depense"),
    ("FRAIS DE REJET", "Frais bancaires", "depense"),
    # Crédits qui viennent en déduction des dépenses (jamais du CA) ou sans effet
    ("LE GROUPE LA POSTE", "Remboursement", "refund"),
    ("LA POSTE", "Remboursement", "refund"),
    ("IPID", "Verification bancaire", "ignore"),
    ("SP ZENAQUATIQUE", "Commande test boutique", "ignore"),   # achat puis remboursement sur sa propre boutique
    # Dépenses manifestement personnelles passées sur les cartes : exclues de la compta pro (à vérifier).
    ("AIRBNB", "Personnel (a verifier)", "ignore"),
    ("RENTALAKE", "Personnel (a verifier)", "ignore"),
    ("CHAPON FIN", "Personnel (a verifier)", "ignore"),
    ("BURGER KING", "Personnel (a verifier)", "ignore"),
    ("LECLERC", "Personnel (a verifier)", "ignore"),
    ("CHAMPION", "Personnel (a verifier)", "ignore"),
    ("LIDL", "Personnel (a verifier)", "ignore"),
    ("EPIC GAMES", "Personnel (a verifier)", "ignore"),
    ("APPLE.COM", "Personnel (a verifier)", "ignore"),
    # Réponses d'Owen
    ("SOPHIE ACHARD", "Remboursement perso (Airbnb)", "ignore"),     # 264,29 € = séjour Airbnb avancé sur l'Amex
    ("TELE FAUBOURG", "Salaire CDD (hors activite)", "ignore"),      # salaire arrivé sur le mauvais compte
    ("LUDIVINE GOSSE", "Prestations et services", "depense"),
    ("PLANTES", "Achats de marchandises", "depense"),
    ("ALIEXPRESS", "Achats de marchandises", "depense"),
    ("ALIPAY", "Achats de marchandises", "depense"),
    ("ALIBABA", "Achats de marchandises", "depense"),
    ("CDISCOUNT", "Achats de marchandises", "depense"),
    ("LEBONCOIN", "Achats de marchandises", "depense"),
    ("ANTHROPIC", "Logiciels et abonnements", "depense"),
    ("GOOGLE*ADS", "Publicite", "depense"),
    ("GOOGLE *ADS", "Publicite", "depense"),
    ("FORTUNEO", "Virement interne", "ignore"),
    ("RETRAIT D'ESPECES", "Prelevement personnel", "ignore"),
    ("DEPOT D'ESPECES", "Depot d'especes (non CA)", "ignore"),   # pas de vente hors Shopify : c'est de l'argent personnel
    # Encaissements des ventes en ligne (Stripe / PayPal) : rapprochement uniquement,
    # le CA est pris sur les commandes Shopify (brut), pas sur ces virements nets de frais.
    ("SHOPIFY", "Versement Shopify", "payout"),   # virements Shopify Payments (les prélèvements « SHOPIFY* » = abonnement)
    ("STRIPE", "Versement Stripe", "payout"),
    ("PAYPAL EUROPE", "Versement PayPal", "payout"),
    ("PAYPAL (EUROPE)", "Versement PayPal", "payout"),
    ("PAYPAL EUROPE S.A.R.L.", "Versement PayPal", "payout"),
    # Cotisations, impôts, banque
    ("URSSAF", "Cotisations URSSAF", "depense"),
    ("DGFIP", "Impots", "depense"),
    ("IMPOT", "Impots", "depense"),
    ("CFE", "Impots", "depense"),
    ("COTISATIONS BANCAIRES", "Frais bancaires", "depense"),
    ("FRAIS BANCAIRES", "Frais bancaires", "depense"),
    ("COMMISSION", "Frais bancaires", "depense"),
    ("BPCE VIE", "Assurance", "depense"),
    # Fournisseurs de marchandises
    ("DENERLE", "Achats de marchandises", "depense"),
    ("DENNERLE", "Achats de marchandises", "depense"),
    ("TROPICA", "Achats de marchandises", "depense"),
    ("AQUADISTRI", "Achats de marchandises", "depense"),
    ("DEWERSE", "Achats de marchandises", "depense"),
    # Expédition et emballage
    ("LA POSTE", "Frais d'expedition", "depense"),
    ("COLISSIMO", "Frais d'expedition", "depense"),
    ("SENDCLOUD", "Frais d'expedition", "depense"),
    ("SNDCLD", "Frais d'expedition", "depense"),
    ("EXAPAQ", "Frais d'expedition", "depense"),
    ("PACKHELP", "Emballages", "depense"),
    ("ECOCARTON", "Emballages", "depense"),
    ("TRIDOME", "Emballages", "depense"),
    # Publicité et logiciels
    ("FACEBK", "Publicite", "depense"),
    ("META", "Publicite", "depense"),
    ("SHOPIFY*", "Logiciels et abonnements", "depense"),
    ("CLAUDE.AI", "Logiciels et abonnements", "depense"),
    ("ELEVENLABS", "Logiciels et abonnements", "depense"),
    ("MAKE.COM", "Logiciels et abonnements", "depense"),
    ("CONTABO", "Logiciels et abonnements", "depense"),
    ("IONOS", "Logiciels et abonnements", "depense"),
    ("GOOGLE", "Logiciels et abonnements", "depense"),
    ("OVH", "Logiciels et abonnements", "depense"),
    ("DEEMOS", "Logiciels et abonnements", "depense"),
    ("AMAZON", "Achats de materiel", "depense"),
]


def _migrate(con):
    cols = {r["name"] for r in con.execute("PRAGMA table_info(transactions)")}
    if "account" not in cols:
        con.execute("ALTER TABLE transactions ADD COLUMN account TEXT NOT NULL DEFAULT 'Banque Populaire'")


def _migrate_orders(con):
    cols = {r["name"] for r in con.execute("PRAGMA table_info(orders)")}
    for c in ("shipping_cents", "discount_cents"):
        if c not in cols:
            con.execute(f"ALTER TABLE orders ADD COLUMN {c} INTEGER NOT NULL DEFAULT 0")


def _migrate_products(con):
    cols = {r["name"] for r in con.execute("PRAGMA table_info(products)")}
    if "cost_confirmed" not in cols:   # 1 = coût saisi volontairement (même 0 € : plantes de reproduction)
        con.execute("ALTER TABLE products ADD COLUMN cost_confirmed INTEGER NOT NULL DEFAULT 0")


def _migrate_shipments(con):
    cols = {r["name"] for r in con.execute("PRAGMA table_info(shipments)")}
    for c in ("lp_order", "recipient"):          # n° de commande La Poste (Z…) et nom du destinataire (liste « Mes commandes »)
        if c not in cols:
            con.execute(f"ALTER TABLE shipments ADD COLUMN {c} TEXT DEFAULT ''")
    if "kind" not in cols:                       # 'colis' = un vrai colis ; 'frais' = supplément / pénalité de facture (compté en coût, pas en colis)
        con.execute("ALTER TABLE shipments ADD COLUMN kind TEXT DEFAULT 'colis'")
    con.execute("UPDATE shipments SET kind='frais' WHERE source='sendcloud' AND weight_g IS NULL AND kind='colis'")


def init():
    with db() as con:
        con.executescript(SCHEMA)
        _migrate(con)
        _migrate_orders(con)
        _migrate_products(con)
        _migrate_shipments(con)
        con.execute("DELETE FROM settings WHERE key='ship_real_from' AND value='2026-11'")   # ancienne valeur par défaut → nouvelle (dès janvier)
        from . import products
        products.seed(con)
        if not con.execute("SELECT 1 FROM category_rules LIMIT 1").fetchone():
            con.executemany(
                "INSERT INTO category_rules(keyword,category,kind) VALUES(?,?,?)",
                DEFAULT_RULES)
