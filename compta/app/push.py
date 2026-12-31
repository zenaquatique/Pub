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
_dom = config.env("DOMAIN")
CONTACT = ("mailto:" + config.env("VAPID_CONTACT")) if config.env("VAPID_CONTACT") else ("https://" + _dom if _dom else "https://compta.zen-aquatique.fr")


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
    errors: list[str] = []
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
                failed += 1
                body = (getattr(getattr(e, "response", None), "text", "") or "")[:120]
                errors.append(f"{urlparse(r['endpoint']).hostname} a refusé (code {code}) {body}".strip()); log.warning("Push refusé (%s) %s", code, body)
        except Exception as e:
            failed += 1; errors.append(f"{type(e).__name__}: {str(e)[:120]}"); log.warning("Push impossible : %s", type(e).__name__)
    return {"sent": sent, "removed": gone, "failed": failed, "errors": errors[:3]}


def _save_and_path() -> str:
    _vapid()
    return str(KEY_FILE)


def check_crossings(con, sender=None) -> dict | None:
    """Notifie les articles qui viennent de passer sous leur seuil (une seule fois par passage ; ré-armé quand le stock remonte)."""
    ov = stock.overview(con)
    below = {i["id"]: i for i in ov["reorder"]}
    alerted = {r["item_id"] for r in con.execute("SELECT item_id FROM stock_alerts")}
    for gone in alerted - set(below):
        con.execute("DELETE FROM stock_alerts WHERE item_id=?", (gone,))
    fresh = [below[k] for k in below if k not in alerted]
    if not fresh:
        return None
    now = datetime.now().isoformat(timespec="seconds")
    for i in fresh:
        con.execute("INSERT OR REPLACE INTO stock_alerts(item_id,alerted_at) VALUES(?,?)", (i["id"], now))
    if not con.execute("SELECT 1 FROM push_subscriptions LIMIT 1").fetchone():
        return None
    fresh.sort(key=lambda i: (i["urgency"], i["name"].lower()))
    if len(fresh) == 1:
        i = fresh[0]
        title, body = f"Sous le seuil : {i['name']}", f"Stock {i['qty']} (seuil {i['min_qty']}) · conseillé : {i['suggested_qty']}"
    else:
        title = f"{len(fresh)} articles sous leur seuil"
        body = ", ".join(f"{i['name']} ({i['qty']})" for i in fresh[:4]) + (f" et {len(fresh) - 4} autre(s)" if len(fresh) > 4 else "")
    return send_all(con, title, body, sender=sender)


def weekly_message(con) -> tuple[str, str] | None:
    ov = stock.overview(con)
    r = ov["reorder"]
    if not r:
        return None
    lines = [f"{i['name']} : {i['suggested_qty']}" for i in r[:8]] + ([f"… et {len(r) - 8} autre(s)"] if len(r) > 8 else [])
    cost = f" · ≈ {ov['reorder_cost_cents'] / 100:.0f} €".replace(".", ",") if ov["reorder_cost_cents"] else ""
    return (f"À recommander cette semaine : {len(r)} article(s){cost}", "\n".join(lines))


def check_job():
    from . import db
    try:
        with db.db() as con:
            stock.snapshot(con)
            check_crossings(con)
    except Exception as e:
        log.warning("Contrôle des seuils impossible : %s", e)


def weekly_job():
    from . import db
    try:
        with db.db() as con:
            if not con.execute("SELECT 1 FROM push_subscriptions LIMIT 1").fetchone():
                return
            msg = weekly_message(con)
            if msg:
                log.info("Récap hebdo stock : %s", send_all(con, *msg))
    except Exception as e:
        log.warning("Récap hebdo impossible : %s", e)
