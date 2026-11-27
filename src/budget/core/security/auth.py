"""Accesso all'app: password (argon2id), 2FA TOTP obbligatoria, codici di recupero, sessioni sul server,
limiti di tentativi persistenti e registro degli accessi. Un solo account (uso personale).

Il segreto TOTP è salvato cifrato (AES-256-GCM) con una chiave derivata dal segreto dell'app:
chi copia solo il database non può generare i codici.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from budget.core.security import totp

MIN_PASSWORD_LEN = 8     # con 2FA obbligatoria e blocco dopo 5 errori
LOCK_AFTER = 5                 # errori consecutivi prima del blocco
LOCK_MINUTES = 15
FAIL_WINDOW_MINUTES = 15
SESSION_HOURS = 12
REMEMBER_DAYS = 30
PENDING_MINUTES = 5            # tempo per inserire il codice 2FA dopo la password
RECOVERY_CODES = 10
ACCOUNT_KEY = "*account*"      # chiave dei limiti "per account" (un solo utente)
WEAK = {"password", "password1", "12345678", "123456789", "qwertyui", "qwertyuiop", "passwordpassword",
        "1234567890123456", "qwertyuiopasdfgh", "iloveyou", "11111111", "abcdefgh"}

_ph = PasswordHasher()          # argon2id con i parametri raccomandati da argon2-cffi


class AuthError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# ------------------------------------------------------------------ stato (chiave/valore)

def get_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM auth_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    conn.execute("INSERT INTO auth_state(key, value, updated_at) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET"
                 " value=excluded.value, updated_at=excluded.updated_at", (key, value, _iso(_now())))


# ------------------------------------------------------------------ password

def check_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise AuthError(f"la password deve avere almeno {MIN_PASSWORD_LEN} caratteri")
    if len(set(password)) < 5 or password.lower() in WEAK:
        raise AuthError("password troppo prevedibile: usa una frase o caratteri vari")


def password_hash(conn: sqlite3.Connection, bootstrap_hash: str | None = None) -> str | None:
    """Hash in uso: quello nel database, altrimenti quello iniziale da .env (che viene poi copiato nel DB)."""
    return get_state(conn, "password_hash") or bootstrap_hash


def verify_password(conn: sqlite3.Connection, password: str, bootstrap_hash: str | None = None) -> bool:
    h = password_hash(conn, bootstrap_hash)
    if not h:
        return False
    try:
        _ph.verify(h, password)
    except (VerificationError, InvalidHashError):
        return False
    if not get_state(conn, "password_hash"):
        set_state(conn, "password_hash", h)
    elif _ph.check_needs_rehash(h):
        set_state(conn, "password_hash", _ph.hash(password))
    # ricalcolato a ogni accesso: se la regola cambia, il cambio obbligatorio si aggiorna da solo
    try:
        check_policy(password)
        weak = False
    except AuthError:
        weak = True
    set_state(conn, "password_weak", "1" if weak else "0")
    return True


def set_password(conn: sqlite3.Connection, new_password: str) -> None:
    check_policy(new_password)
    set_state(conn, "password_hash", _ph.hash(new_password))
    set_state(conn, "password_weak", "0")
    set_state(conn, "password_changed_at", _iso(_now()))


def password_is_weak(conn: sqlite3.Connection) -> bool:
    return get_state(conn, "password_weak") == "1"


# ------------------------------------------------------------------ segreto TOTP cifrato

def _box_key(app_secret: str) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"budget-totp-v1", info=b"totp").derive(app_secret.encode())


def _encrypt(app_secret: str, plain: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(_box_key(app_secret)).encrypt(nonce, plain.encode(), b"totp")).decode()


def _decrypt(app_secret: str, blob: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = base64.b64decode(blob)
    return AESGCM(_box_key(app_secret)).decrypt(raw[:12], raw[12:], b"totp").decode()


def totp_enabled(conn: sqlite3.Connection) -> bool:
    return bool(get_state(conn, "totp_confirmed_at") and get_state(conn, "totp_secret_enc"))


def start_enrollment(conn: sqlite3.Connection, app_secret: str) -> str:
    """Nuovo segreto in attesa di conferma (non sostituisce quello attivo finché non è confermato)."""
    secret = totp.new_secret()
    set_state(conn, "totp_pending_enc", _encrypt(app_secret, secret))
    return secret


def pending_secret(conn: sqlite3.Connection, app_secret: str) -> str | None:
    blob = get_state(conn, "totp_pending_enc")
    return _decrypt(app_secret, blob) if blob else None


def confirm_enrollment(conn: sqlite3.Connection, app_secret: str, code: str, now: float | None = None) -> list[str]:
    secret = pending_secret(conn, app_secret)
    if not secret:
        raise AuthError("nessuna configurazione 2FA in corso")
    counter = totp.verify(secret, code, now)
    if counter is None:
        raise AuthError("codice non valido: controlla che l'ora del telefono sia automatica e riprova")
    set_state(conn, "totp_secret_enc", _encrypt(app_secret, secret))
    set_state(conn, "totp_last_counter", str(counter))
    set_state(conn, "totp_confirmed_at", _iso(_now()))
    set_state(conn, "totp_pending_enc", None)
    return new_recovery_codes(conn)


def verify_totp(conn: sqlite3.Connection, app_secret: str, code: str, now: float | None = None) -> bool:
    blob = get_state(conn, "totp_secret_enc")
    if not blob:
        return False
    last = get_state(conn, "totp_last_counter")
    counter = totp.verify(_decrypt(app_secret, blob), code, now, int(last) if last else None)
    if counter is None:
        return False
    set_state(conn, "totp_last_counter", str(counter))
    return True


# ------------------------------------------------------------------ codici di recupero

def _fmt_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # senza 0/O, 1/I
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def _norm_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def new_recovery_codes(conn: sqlite3.Connection) -> list[str]:
    conn.execute("DELETE FROM recovery_codes")
    codes = [_fmt_code() for _ in range(RECOVERY_CODES)]
    for c in codes:
        conn.execute("INSERT INTO recovery_codes(code_hash) VALUES (?)", (_sha(_norm_code(c)),))
    return codes


def use_recovery_code(conn: sqlite3.Connection, code: str) -> bool:
    h = _sha(_norm_code(code))
    row = conn.execute("SELECT id FROM recovery_codes WHERE code_hash=? AND used_at IS NULL", (h,)).fetchone()
    if not row:
        return False
    conn.execute("UPDATE recovery_codes SET used_at=? WHERE id=?", (_iso(_now()), row["id"]))
    return True


def recovery_codes_left(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM recovery_codes WHERE used_at IS NULL").fetchone()[0]


# ------------------------------------------------------------------ tentativi e limiti

def record_attempt(conn: sqlite3.Connection, ip: str, stage: str, ok: bool, reason: str = "",
                   country: str | None = None, user_agent: str | None = None) -> None:
    conn.execute("INSERT INTO login_attempts(at, ip, country, user_agent, stage, ok, reason) VALUES (?,?,?,?,?,?,?)",
                 (_iso(_now()), ip, country, (user_agent or "")[:200], stage, 1 if ok else 0, reason[:100]))


def _recent_failures(conn: sqlite3.Connection, ip: str | None) -> list[datetime]:
    since = _iso(_now() - timedelta(minutes=FAIL_WINDOW_MINUTES))
    q = "SELECT at, ok FROM login_attempts WHERE at >= ? AND stage IN ('password','totp','recovery')"
    params: list = [since]
    if ip is not None:
        q += " AND ip = ?"
        params.append(ip)
    rows = conn.execute(q + " ORDER BY id DESC", params).fetchall()
    fails = []
    for r in rows:              # errori consecutivi dall'ultimo accesso riuscito
        if r["ok"]:
            break
        fails.append(_parse(r["at"]))
    return fails


@dataclass
class Throttle:
    allowed: bool
    wait_seconds: int = 0
    locked: bool = False
    failures: int = 0


def throttle(conn: sqlite3.Connection, ip: str, now: datetime | None = None) -> Throttle:
    """Attesa crescente (1, 2, 4, 8 s) dopo ogni errore; blocco di 15 minuti dopo 5 errori,
    sia per indirizzo IP sia per l'account (da qualsiasi indirizzo)."""
    now = now or _now()
    worst = Throttle(True)
    for key in (ip, None):
        fails = _recent_failures(conn, key)
        n = len(fails)
        if n >= LOCK_AFTER:
            until = fails[0] + timedelta(minutes=LOCK_MINUTES)
            if now < until:
                return Throttle(False, int((until - now).total_seconds()) + 1, True, n)
        elif n:
            wait = 2 ** (n - 1)
            elapsed = (now - fails[0]).total_seconds()
            if elapsed < wait:
                worst = Throttle(False, int(wait - elapsed) + 1, False, n)
    return worst


def attempts_log(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM login_attempts ORDER BY id DESC LIMIT ?", (limit,))]


# ------------------------------------------------------------------ sessioni sul server

@dataclass
class Session:
    id: int
    stage: str
    remember: bool
    expires_at: datetime


def create_session(conn: sqlite3.Connection, stage: str, ip: str, user_agent: str, country: str | None) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute("INSERT INTO auth_sessions(token_hash, stage, created_at, last_seen_at, expires_at, ip, country, user_agent)"
                 " VALUES (?,?,?,?,?,?,?,?)",
                 (_sha(token), stage, _iso(now), _iso(now), _iso(now + timedelta(minutes=PENDING_MINUTES)), ip, country,
                  (user_agent or "")[:300]))
    return token


def get_session(conn: sqlite3.Connection, token: str | None) -> Session | None:
    if not token:
        return None
    row = conn.execute("SELECT * FROM auth_sessions WHERE token_hash=? AND revoked_at IS NULL", (_sha(token),)).fetchone()
    if not row or _parse(row["expires_at"]) <= _now():
        return None
    return Session(row["id"], row["stage"], bool(row["remember"]), _parse(row["expires_at"]))


def set_session_stage(conn: sqlite3.Connection, token: str, stage: str) -> None:
    conn.execute("UPDATE auth_sessions SET stage=?, expires_at=? WHERE token_hash=?",
                 (stage, _iso(_now() + timedelta(minutes=30 if stage == "enrolling" else PENDING_MINUTES)), _sha(token)))


def activate_session(conn: sqlite3.Connection, token: str, remember: bool) -> None:
    """Dopo il secondo fattore: sessione completa, 12 ore oppure 30 giorni se 'resta collegato'."""
    exp = _now() + (timedelta(days=REMEMBER_DAYS) if remember else timedelta(hours=SESSION_HOURS))
    conn.execute("UPDATE auth_sessions SET stage='active', remember=?, expires_at=?, last_seen_at=? WHERE token_hash=?",
                 (1 if remember else 0, _iso(exp), _iso(_now()), _sha(token)))


def touch_session(conn: sqlite3.Connection, session_id: int, ip: str) -> None:
    conn.execute("UPDATE auth_sessions SET last_seen_at=?, ip=? WHERE id=? AND last_seen_at < ?",
                 (_iso(_now()), ip, session_id, _iso(_now() - timedelta(minutes=5))))


def revoke_session(conn: sqlite3.Connection, session_id: int) -> None:
    conn.execute("UPDATE auth_sessions SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (_iso(_now()), session_id))


def revoke_token(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL", (_iso(_now()), _sha(token)))


def revoke_all(conn: sqlite3.Connection, except_id: int | None = None) -> int:
    cur = conn.execute("UPDATE auth_sessions SET revoked_at=? WHERE revoked_at IS NULL AND id != ?",
                       (_iso(_now()), except_id or -1))
    return cur.rowcount


def active_sessions(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM auth_sessions WHERE revoked_at IS NULL AND stage='active' AND expires_at > ? ORDER BY last_seen_at DESC",
        (_iso(_now()),))]


# ------------------------------------------------------------------ descrizioni leggibili

def describe_device(ua: str | None) -> str:
    ua = ua or ""
    os_ = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Android" if "Android" in ua
           else "Mac" if "Macintosh" in ua else "Windows" if "Windows" in ua else "Linux" if "Linux" in ua else "dispositivo")
    br = ("Chrome" if ("CriOS" in ua or ("Chrome/" in ua and "Edg" not in ua)) else "Edge" if "Edg" in ua
          else "Firefox" if ("Firefox" in ua or "FxiOS" in ua) else "Safari" if "Safari" in ua else "browser")
    return f"{br} su {os_}"


def approx_ip(ip: str | None) -> str:
    if not ip:
        return "?"
    if ":" in ip:
        parts = ip.split(":")
        return ":".join(parts[:3]) + "::…"
    p = ip.split(".")
    return ".".join(p[:3]) + ".…" if len(p) == 4 else ip
