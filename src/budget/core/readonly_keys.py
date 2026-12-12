"""Chiavi dell'API in sola lettura (/api/ro/v1): creazione, verifica, limiti di richieste e registro degli accessi.

La chiave in chiaro esiste solo nel momento in cui viene creata: nel database resta la sua impronta SHA-256.
Le funzioni NON aprono transazioni.
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from dataclasses import dataclass

PREFIX = "trc_ro_"
LEVELS = ("statistiche", "movimenti")
DURATIONS = (30, 90, 365)
PER_MINUTE = 60
PER_DAY = 2000
LOG_KEEP_DAYS = 90


class KeyError_(ValueError):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now(now: float | None) -> float:
    return time.time() if now is None else now


def create_key(conn: sqlite3.Connection, name: str, level: str = "statistiche", days: int = 90,
               now: float | None = None) -> tuple[int, str]:
    """Crea una chiave e ritorna (id, chiave in chiaro). La chiave in chiaro non è più recuperabile dopo."""
    name = " ".join((name or "").split())[:60]
    if not name:
        raise KeyError_("Dai un nome alla chiave (es. «Claude»).")
    if level not in LEVELS:
        raise KeyError_("Livello non valido: statistiche oppure movimenti.")
    if days not in DURATIONS:
        raise KeyError_("Scadenza non valida: 30, 90 o 365 giorni.")
    token = PREFIX + secrets.token_urlsafe(32)
    t = _now(now)
    kid = conn.execute("INSERT INTO ro_keys(name, level, token_hash, hint, created_at, expires_at) VALUES (?,?,?,?,?,?)",
                       (name, level, _hash(token), token[-4:], t, t + days * 86400)).lastrowid
    return kid, token


def list_keys(conn: sqlite3.Connection, now: float | None = None) -> list[dict]:
    t = _now(now)
    out = []
    for r in conn.execute("SELECT id, name, level, hint, created_at, expires_at, revoked_at, last_used_at, requests, allow_abroad"
                          " FROM ro_keys ORDER BY revoked_at IS NOT NULL, id DESC"):
        d = dict(r)
        d["state"] = "revocata" if r["revoked_at"] else ("scaduta" if r["expires_at"] <= t else "attiva")
        d["days_left"] = max(0, int((r["expires_at"] - t) // 86400)) if d["state"] == "attiva" else 0
        out.append(d)
    return out


def revoke_key(conn: sqlite3.Connection, key_id: int, now: float | None = None) -> bool:
    return conn.execute("UPDATE ro_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                        (_now(now), key_id)).rowcount == 1


def renew_key(conn: sqlite3.Connection, key_id: int, days: int, now: float | None = None) -> bool:
    """Sposta la scadenza a «days» giorni da adesso (la chiave resta la stessa). Mai per una chiave revocata."""
    if days not in DURATIONS:
        raise KeyError_("Scadenza non valida: 30, 90 o 365 giorni.")
    return conn.execute("UPDATE ro_keys SET expires_at = ? WHERE id = ? AND revoked_at IS NULL",
                        (_now(now) + days * 86400, key_id)).rowcount == 1


def set_abroad(conn: sqlite3.Connection, key_id: int, allow: bool) -> bool:
    """Interruttore «consenti dall'estero» di una chiave (spento di default). Mai per una chiave revocata."""
    return conn.execute("UPDATE ro_keys SET allow_abroad = ? WHERE id = ? AND revoked_at IS NULL",
                        (1 if allow else 0, key_id)).rowcount == 1


def abroad_check(conn: sqlite3.Connection, authorization: str | None, now: float | None = None) -> tuple[bool, int | None]:
    """Per il blocco geografico: la richiesta porta «Authorization: Bearer trc_ro_…» con una chiave valida (non
    revocata, non scaduta)? Ritorna (può passare dall'estero, id della chiave valida o None). Passa solo se la
    chiave ha «consenti dall'estero» acceso; senza chiave valida la risposta resta quella del blocco."""
    head = authorization or ""
    token = head[7:].strip() if head[:7].lower() == "bearer " else ""
    if not token.startswith(PREFIX):
        return False, None
    r = conn.execute("SELECT id, allow_abroad, revoked_at, expires_at FROM ro_keys WHERE token_hash = ?",
                     (_hash(token),)).fetchone()
    if r is None or r["revoked_at"] is not None or r["expires_at"] <= _now(now):
        return False, None
    return bool(r["allow_abroad"]), r["id"]


@dataclass
class Access:
    status: int                 # 200 = si può rispondere; 401 chiave non valida; 429 troppe richieste
    key: dict | None = None
    error: str | None = None
    retry_after: int | None = None
    new_ip: bool = False        # prima richiesta della chiave da questo indirizzo


def authenticate(conn: sqlite3.Connection, token: str | None, ip: str | None, now: float | None = None) -> Access:
    """Verifica la chiave e i limiti di richieste. Non registra nulla: lo fa record()."""
    t = _now(now)
    if not token or not token.startswith(PREFIX):
        return Access(401, error="Chiave mancante o non valida.")
    r = conn.execute("SELECT * FROM ro_keys WHERE token_hash = ?", (_hash(token),)).fetchone()
    if r is None:
        return Access(401, error="Chiave mancante o non valida.")
    key = {k: r[k] for k in ("id", "name", "level", "expires_at")}
    if r["revoked_at"] is not None:
        return Access(401, key, "Chiave revocata.")
    if r["expires_at"] <= t:
        return Access(401, key, "Chiave scaduta.")
    minute = conn.execute("SELECT COUNT(*), MIN(at) FROM ro_access_log WHERE key_id = ? AND at > ? AND status != 429",
                          (r["id"], t - 60)).fetchone()
    if minute[0] >= PER_MINUTE:
        return Access(429, key, f"Troppe richieste: al massimo {PER_MINUTE} al minuto.",
                      retry_after=max(1, int(minute[1] + 60 - t) + 1))
    day = conn.execute("SELECT COUNT(*), MIN(at) FROM ro_access_log WHERE key_id = ? AND at > ? AND status != 429",
                       (r["id"], t - 86400)).fetchone()
    if day[0] >= PER_DAY:
        return Access(429, key, f"Troppe richieste: al massimo {PER_DAY} al giorno.",
                      retry_after=max(1, int(day[1] + 86400 - t) + 1))
    new_ip = bool(ip) and conn.execute("SELECT 1 FROM ro_key_ips WHERE key_id = ? AND ip = ?", (r["id"], ip)).fetchone() is None
    return Access(200, key, new_ip=new_ip)


def record(conn: sqlite3.Connection, key_id: int | None, endpoint: str, status: int, ip: str | None,
           now: float | None = None) -> None:
    """Registra l'accesso (chiave, percorso senza parametri, esito) e aggiorna i contatori della chiave."""
    t = _now(now)
    conn.execute("INSERT INTO ro_access_log(key_id, at, endpoint, status, ip) VALUES (?,?,?,?,?)",
                 (key_id, t, endpoint[:80], status, ip))
    if key_id is not None and status not in (401, 403, 429):
        conn.execute("UPDATE ro_keys SET last_used_at = ?, requests = requests + 1 WHERE id = ?", (t, key_id))
        if ip:
            conn.execute("INSERT OR IGNORE INTO ro_key_ips(key_id, ip, first_seen) VALUES (?,?,?)", (key_id, ip, t))
    conn.execute("DELETE FROM ro_access_log WHERE at < ?", (t - LOG_KEEP_DAYS * 86400,))


def access_log(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT l.at, l.endpoint, l.status, l.ip, k.name key_name FROM ro_access_log l"
        " LEFT JOIN ro_keys k ON k.id = l.key_id ORDER BY l.id DESC LIMIT ?", (limit,))]
