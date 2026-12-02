"""Configuration lue depuis les variables d'environnement (fichier .env)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
DB_PATH = Path(os.environ.get("DB_PATH", DATA_DIR / "compta.db"))
RECEIPTS_DIR = DATA_DIR / "justificatifs"
REPORTS_DIR = DATA_DIR / "rapports"
TZ = "Europe/Paris"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


SECRET_KEY = env("SECRET_KEY", "dev-insecure-key")
COMPANY_NAME = env("COMPANY_NAME", "ZenAquatique")
COMPANY_LEGAL_NAME = env("COMPANY_LEGAL_NAME", "A COMPLETER")
COMPANY_ADDRESS = env("COMPANY_ADDRESS", "A COMPLETER")
COMPANY_SIRET = env("COMPANY_SIRET", "A COMPLETER")
ACTIVITY_START_DATE = env("ACTIVITY_START_DATE", "2026-01-01")
HISTORY_START = env("HISTORY_START", "2026-01-01")
SHOPIFY_SHOP = env("SHOPIFY_SHOP")
SHOPIFY_ACCESS_TOKEN = env("SHOPIFY_ACCESS_TOKEN")      # ancien mode : jeton fixe (shpat_...)
SHOPIFY_CLIENT_ID = env("SHOPIFY_CLIENT_ID")            # Dev Dashboard : identifiant client
SHOPIFY_CLIENT_SECRET = env("SHOPIFY_CLIENT_SECRET")    # Dev Dashboard : secret client
GEMINI_API_KEY = env("GEMINI_API_KEY")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.8-flash")
COOKIE_SECURE = env("COOKIE_SECURE", "1") == "1"

for d in (DATA_DIR, RECEIPTS_DIR, REPORTS_DIR):
    d.mkdir(parents=True, exist_ok=True)
