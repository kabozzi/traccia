"""TOTP (RFC 6238): codici a 6 cifre ogni 30 secondi, compatibili con qualsiasi app di autenticazione."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

STEP = 30
DIGITS = 6
WINDOW = 1   # accetta il codice precedente e il successivo (orologi non perfettamente allineati)
_now = time.time   # sostituibile nei test


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret: str, counter: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    num = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(num).zfill(DIGITS)


def verify(secret: str, code: str, now: float | None = None, last_counter: int | None = None) -> int | None:
    """Ritorna il contatore usato se il codice è valido, altrimenti None.
    Un codice già usato (contatore <= last_counter) viene rifiutato: niente riutilizzi."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != DIGITS:
        return None
    current = int((now if now is not None else _now()) // STEP)
    for c in range(current - WINDOW, current + WINDOW + 1):
        if last_counter is not None and c <= last_counter:
            continue
        if hmac.compare_digest(code_at(secret, c), code):
            return c
    return None


def provisioning_uri(secret: str, account: str = "budget", issuer: str = "Budget personale") -> str:
    label = urllib.parse.quote(f"{issuer}:{account}")
    q = urllib.parse.urlencode({"secret": secret, "issuer": issuer, "algorithm": "SHA1", "digits": DIGITS, "period": STEP})
    return f"otpauth://totp/{label}?{q}"
