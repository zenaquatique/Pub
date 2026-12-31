"""Notifications Web Push (téléphone) : rappel quotidien des articles à recommander.

Les clés VAPID sont créées par le serveur au premier usage et gardées dans le dossier de données (jamais dans le dépôt)."""
import base64
import json
import logging
from datetime import datetime
from urllib.parse import urlparse

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid01

from . import config, stock

log = logging.getLogger("compta.push")
KEY_FILE = config.DATA_DIR / "vapid_private.pem"
CONTACT = "mailto:" + (config.env("VAPID_CONTACT") or "contact@localhost.invalid")


def _vapid() -> Vapid01:
    if KEY_FILE.exists():
        return Vapid01.from_file(str(KEY_FILE))
    v = Vapid01()
    v.generate_keys()
    KEY_FILE.write_bytes(v.private_pem())
    KEY_FILE.chmod(0o600)
    return v


def public_key() -> str:
    """Clé publique au format attendu par le navigateur (point non compressé, base64url)."""
    raw = _vapid().public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def subscribe(con, sub: dict) -> None:
    ep, keys = (sub.get("endpoint") or ""), (sub.get("keys") or {})
    u = urlparse(ep)
    if u.scheme != "https" or not u.hostname or not keys.get("p256dh") or not keys.get("auth") or len(ep) > 1000:
        raise ValueError("Abonnement invalide")
    con.execute("INSERT OR REPLACE INTO push_subscriptions(endpoint,p256dh,auth,created_at) VALUES(?,?,?,?)",
                (ep, keys["p256dh"], keys["auth"], datetime.now().isoformat(timespec="seconds")))


def unsubscribe(con, endpoint: str) -> None:
    con.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,))


def send_all(con, title: str, body: str, url: str = "/#reorder", sender=None) -> dict:
    """Envoie à tous les appareils abonnés ; supprime ceux qui n'existent plus (404/410)."""
    from pywebpush import WebPushException, webpush
    sender = sender or webpush
    payload = json.dumps({"title": title, "body": body, "url": url})
    sent = gone = failed = 0
    for r in con.execute("SELECT * FROM push_subscriptions").fetchall():
        try:
            sender(subscription_info={"endpoint": r["endpoint"], "keys": {"p256dh": r["p256dh"], "auth": r["auth"]}}, data=payload,
                   vapid_private_key=str(KEY_FILE) if KEY_FILE.exists() else _save_and_path(), vapid_claims={"sub": CONTACT}, ttl=86400)
            sent += 1
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (404, 410):
                unsubscribe(con, r["endpoint"]); gone += 1
            else:
                failed += 1; log.warning("Push refusé (%s)", code)
        except Exception as e:
            failed += 1; log.warning("Push impossible : %s", type(e).__name__)
    return {"sent": sent, "removed": gone, "failed": failed}


def _save_and_path() -> str:
    _vapid()
    return str(KEY_FILE)


def reorder_message(con) -> tuple[str, str] | None:
    ov = stock.overview(con)
    n = ov["reorder_count"]
    if not n:
        return None
    names = [i["name"] for i in ov["reorder"][:3]]
    more = f" et {n - 3} autre(s)" if n > 3 else ""
    return (f"{n} article(s) à recommander", ", ".join(names) + more)


def daily_job():
    from . import db
    try:
        with db.db() as con:
            if not con.execute("SELECT 1 FROM push_subscriptions LIMIT 1").fetchone():
                return
            stock.snapshot(con)
            msg = reorder_message(con)
            if msg:
                log.info("Rappel stock : %s", send_all(con, *msg))
    except Exception as e:
        log.warning("Rappel stock impossible : %s", e)
