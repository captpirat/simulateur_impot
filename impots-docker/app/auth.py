"""Comptes, sessions, jetons d'invitation / réinitialisation."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta

from fastapi import HTTPException, Request

from . import db

log = logging.getLogger("auth")

COOKIE = "impots_session"
SESSION_DAYS = int(os.environ.get("SESSION_DAYS", "30"))
INVITE_DAYS = 7
RESET_HOURS = 2
MIN_PASSWORD = 10

# ------------------------------------------------------------ mots de passe
_N, _R, _P = 2 ** 14, 8, 1


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str | None) -> bool:
    if not stored:
        hashlib.scrypt(b"x", salt=b"0" * 16, n=_N, r=_R, p=_P, dklen=32)  # temps constant
        return False
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:  # noqa: BLE001
        return False


def check_password_policy(pw: str):
    if not isinstance(pw, str) or len(pw) < MIN_PASSWORD:
        raise HTTPException(400, f"Le mot de passe doit faire au moins {MIN_PASSWORD} caractères.")
    if len(pw) > 200:
        raise HTTPException(400, "Mot de passe trop long.")


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _in(**kw) -> str:
    return (datetime.now() + timedelta(**kw)).isoformat(timespec="seconds")


# ------------------------------------------------------------ anti force brute
_fail: dict[str, list[float]] = {}
_fail_lock = threading.Lock()
MAX_FAILS, WINDOW = 8, 15 * 60


def _key(*parts) -> str:
    return "|".join(str(p).lower() for p in parts)


def throttle(*parts):
    k, t = _key(*parts), time.time()
    with _fail_lock:
        lst = [x for x in _fail.get(k, []) if t - x < WINDOW]
        _fail[k] = lst
        if len(lst) >= MAX_FAILS:
            raise HTTPException(429, "Trop de tentatives. Réessaie dans quelques minutes.")


def record_failure(*parts):
    with _fail_lock:
        _fail.setdefault(_key(*parts), []).append(time.time())


def clear_failures(*parts):
    with _fail_lock:
        _fail.pop(_key(*parts), None)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# ------------------------------------------------------------ utilisateurs
PUBLIC_FIELDS = "id, email, name, is_admin, active, created_at, last_login"


def user_count() -> int:
    return db.rows("SELECT COUNT(*) n FROM users")[0]["n"]


def get_user(uid: int) -> dict | None:
    r = db.rows(f"SELECT {PUBLIC_FIELDS} FROM users WHERE id=?", (uid,))
    return r[0] if r else None


def find_by_email(email: str) -> dict | None:
    r = db.rows("SELECT * FROM users WHERE email=?", (email.strip(),))
    return r[0] if r else None


def normalize_email(email: str) -> str:
    email = (email or "").strip()
    if "@" not in email or len(email) > 200 or " " in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "Adresse e-mail invalide.")
    return email


def create_user(email: str, name: str, password: str, is_admin: bool) -> int:
    check_password_policy(password)
    email = normalize_email(email)
    if find_by_email(email):
        raise HTTPException(409, "Un compte existe déjà avec cette adresse.")
    return db.execute(
        "INSERT INTO users(email,name,password_hash,is_admin,active,created_at) VALUES(?,?,?,?,1,?)",
        (email, (name or "").strip()[:80] or email.split("@")[0], hash_password(password),
         int(bool(is_admin)), db.now()))


def set_password(uid: int, password: str):
    check_password_policy(password)
    db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), uid))
    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))  # déconnecte partout


# ------------------------------------------------------------ sessions
def create_session(uid: int) -> str:
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
               (_h(token), uid, db.now(), _in(days=SESSION_DAYS)))
    db.execute("UPDATE users SET last_login=? WHERE id=?", (db.now(), uid))
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (db.now(),))
    return token


def session_user(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    r = db.rows(
        f"SELECT u.id, u.email, u.name, u.is_admin, u.active FROM sessions s JOIN users u ON u.id=s.user_id "
        f"WHERE s.token_hash=? AND s.expires_at > ?", (_h(token), db.now()))
    if not r or not r[0]["active"]:
        return None
    return r[0]


def destroy_session(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (_h(token),))


def set_cookie(response, request: Request, token: str):
    secure = os.environ.get("COOKIE_SECURE", "auto")
    is_secure = request.url.scheme == "https" if secure == "auto" else secure in ("1", "true", "yes")
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=is_secure, path="/")


def require_user(request: Request) -> dict:
    u = session_user(request)
    if not u:
        raise HTTPException(401, "Connexion requise.")
    return u


def require_admin(request: Request) -> dict:
    u = require_user(request)
    if not u["is_admin"]:
        raise HTTPException(403, "Réservé à l'administrateur.")
    return u


# ------------------------------------------------------------ jetons
def create_token(purpose: str, *, email: str, user_id=None, name="", is_admin=False, created_by=None) -> str:
    token = secrets.token_urlsafe(32)
    life = {"days": INVITE_DAYS} if purpose == "invite" else {"hours": RESET_HOURS}
    # un seul jeton actif par adresse et par usage
    db.execute("DELETE FROM tokens WHERE purpose=? AND email=? AND used_at IS NULL", (purpose, email))
    db.execute("INSERT INTO tokens(token_hash,purpose,user_id,email,name,is_admin,created_by,created_at,expires_at)"
               " VALUES(?,?,?,?,?,?,?,?,?)",
               (_h(token), purpose, user_id, email, name, int(bool(is_admin)), created_by, db.now(), _in(**life)))
    return token


def get_token(token: str, purpose: str | None = None) -> dict | None:
    r = db.rows("SELECT * FROM tokens WHERE token_hash=? AND used_at IS NULL AND expires_at > ?",
                (_h(token or ""), db.now()))
    if not r or (purpose and r[0]["purpose"] != purpose):
        return None
    return r[0]


def consume_token(token: str):
    db.execute("UPDATE tokens SET used_at=? WHERE token_hash=?", (db.now(), _h(token)))


# ------------------------------------------------------------ code d'installation
_setup_code: str | None = None


def setup_code() -> str | None:
    """Code à usage unique, affiché dans les logs, exigé pour créer le 1er compte."""
    global _setup_code
    if user_count() > 0:
        _setup_code = None
        return None
    if not _setup_code:
        _setup_code = f"{secrets.randbelow(10**4):04d}-{secrets.randbelow(10**4):04d}"
        msg = f"Code d'installation : {_setup_code}  (à saisir pour créer le compte administrateur)"
        log.warning(msg)
        print(msg, flush=True)
    return _setup_code


def check_setup_code(code: str) -> bool:
    expected = setup_code()
    return bool(expected) and hmac.compare_digest((code or "").strip(), expected)
