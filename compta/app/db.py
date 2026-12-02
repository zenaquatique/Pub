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
  note TEXT DEFAULT '', imported_at TEXT DEFAULT CURRENT_TIMESTAMP);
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
    ("SHOPIFY", "Versement Shopify", "payout"),
    ("URSSAF", "Cotisations URSSAF", "depense"),
    ("DGFIP", "Impots", "depense"),
    ("IMPOT", "Impots", "depense"),
    ("CFE", "Impots", "depense"),
    ("LA POSTE", "Frais d'expedition", "depense"),
    ("COLISSIMO", "Frais d'expedition", "depense"),
    ("MONDIAL RELAY", "Frais d'expedition", "depense"),
    ("UPS", "Frais d'expedition", "depense"),
    ("DHL", "Frais d'expedition", "depense"),
    ("CHRONOPOST", "Frais d'expedition", "depense"),
    ("GOOGLE", "Logiciels et abonnements", "depense"),
    ("OVH", "Logiciels et abonnements", "depense"),
    ("CONTABO", "Logiciels et abonnements", "depense"),
    ("CANVA", "Logiciels et abonnements", "depense"),
    ("META", "Publicite", "depense"),
    ("FACEBK", "Publicite", "depense"),
    ("AMAZON", "Achats de materiel", "depense"),
    ("ALIEXPRESS", "Achats de marchandises", "depense"),
    ("COTISATION CARTE", "Frais bancaires", "depense"),
    ("FRAIS", "Frais bancaires", "depense"),
    ("COMMISSION", "Frais bancaires", "depense"),
    ("VIR INST", "A classer", "depense"),
    ("PAYPAL", "Versement PayPal", "recette"),
    ("SUMUP", "Recette hors Shopify", "recette"),
]


def init():
    with db() as con:
        con.executescript(SCHEMA)
        if not con.execute("SELECT 1 FROM category_rules LIMIT 1").fetchone():
            con.executemany(
                "INSERT INTO category_rules(keyword,category,kind) VALUES(?,?,?)",
                DEFAULT_RULES)
