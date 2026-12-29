"""Authentification : email + mot de passe (scrypt) + TOTP (2FA), cookie signé."""
import base64
import hashlib
import hmac
import os
import time

import pyotp
from fastapi import Cookie, HTTPException, Request
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import config, db

SESSION_TTL = 60 * 60 * 24 * 14
COOKIE = "compta_session"
_ser = URLSafeTimedSerializer(config.SECRET_KEY, salt="session")
_attempts: dict[str, list[float]] = {}


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(pw: str, stored: str) -> bool:
    try:
        s, h = stored.split("$")
        salt = base64.b64decode(s)
        calc = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:
        return False


def create_user(email: str, password: str) -> str:
    """Crée l'utilisateur et renvoie l'URI otpauth (pour le QR code 2FA)."""
    secret = pyotp.random_base32()
    with db.db() as con:
        con.execute("INSERT INTO users(email,password_hash,totp_secret) VALUES(?,?,?)",
                    (email.lower().strip(), hash_password(password), secret))
    return pyotp.TOTP(secret).provisioning_uri(email, issuer_name="Compta ZenAquatique")


def _throttle(key: str):
    now = time.time()
    lst = [t for t in _attempts.get(key, []) if now - t < 900]
    if len(lst) >= 8:
        raise HTTPException(429, "Trop de tentatives, réessayez dans 15 minutes.")
    lst.append(now)
    _attempts[key] = lst


def login(email: str, password: str, code: str) -> str:
    email = email.lower().strip()
    _throttle(email)
    with db.db() as con:
        u = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    # Même message dans tous les cas : ne pas révéler quel champ est faux.
    if not u or not verify_password(password, u["password_hash"]) \
            or not pyotp.TOTP(u["totp_secret"]).verify(code.strip(), valid_window=1):
        raise HTTPException(401, "Identifiants ou code 2FA incorrects.")
    return _ser.dumps({"uid": u["id"]})


def session_user(compta_session: str | None = Cookie(default=None)) -> int:
    """Utilisateur connecté par cookie (mot de passe + 2FA) uniquement : pour la gestion des jetons."""
    if not compta_session:
        raise HTTPException(401, "Non connecté")
    try:
        return _ser.loads(compta_session, max_age=SESSION_TTL)["uid"]
    except BadSignature:
        raise HTTPException(401, "Session invalide")


TOKEN_PREFIX = "cpt_"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(uid: int, label: str = "", days: int = 30) -> dict:
    """Crée un jeton en lecture seule. La valeur n'est renvoyée qu'ici, une seule fois ; seul son hachage est stocké."""
    import secrets
    from datetime import datetime, timedelta, timezone
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with db.db() as con:
        cur = con.execute("INSERT INTO api_tokens(uid,label,token_hash,expires_at) VALUES(?,?,?,?)", (uid, label[:60], hash_token(token), exp))
        con.commit()
    return {"id": cur.lastrowid, "token": token, "expires_at": exp}


def token_user(method: str, path: str, token: str) -> int:
    """Jeton en lecture seule : GET/HEAD uniquement, jamais la gestion des jetons, ni les fichiers (justificatifs, PDF)."""
    from datetime import datetime, timezone
    if method not in ("GET", "HEAD"):
        raise HTTPException(403, "Jeton en lecture seule : modification refusée")
    if path.startswith("/api/tokens") or path.endswith("/file") or path.endswith("/download"):
        raise HTTPException(403, "Jeton en lecture seule : cette page n'est pas accessible")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with db.db() as con:
        r = con.execute("SELECT id,uid FROM api_tokens WHERE token_hash=? AND expires_at>?", (hash_token(token), now)).fetchone()
        if not r:
            raise HTTPException(401, "Jeton invalide ou expiré")
        con.execute("UPDATE api_tokens SET last_used_at=? WHERE id=?", (now, r["id"]))
        con.commit()
    return r["uid"]


def current_user(request: Request, compta_session: str | None = Cookie(default=None)) -> int:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return token_user(request.method, request.url.path, auth[7:].strip())
    return session_user(compta_session)
