"""Mascheramento di IBAN, numeri di carta e segreti. Usato per DB, UI e log."""
from __future__ import annotations

import hashlib
import re

IBAN_RE = re.compile(r"\b([A-Za-z]{2}\d{2}[A-Za-z0-9]{11,30})\b")
CARD_LABEL_RE = re.compile(r"(?i)(n\.?\s*carta\s*:?\s*)(\d{4,19})")
PAN_RE = re.compile(r"\b(\d{13,19})\b")
SECRET_RE = re.compile(
    r"(?i)\b(token|password|passwd|secret|api[_-]?key|authorization|session[_-]?id)"
    r"(\s*[\"']?\s*[:=]\s*[\"']?\s*)([^\s\"',;]+)"
)
BEARER_RE = re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._\-~+/=]{8,})")


def mask_iban(iban: str | None) -> str:
    if not iban:
        return ""
    s = re.sub(r"\s+", "", iban).upper()
    if len(s) < 8:
        return "****"
    return f"{s[:2]}** **** {s[-4:]}"


def iban_hash(iban: str) -> str:
    s = re.sub(r"\s+", "", iban).upper()
    return hashlib.sha256(s.encode()).hexdigest()


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    return "****" if len(value) <= 8 else f"****{value[-2:]}"


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def mask_card_numbers(text: str) -> str:
    text = CARD_LABEL_RE.sub(lambda m: f"{m.group(1)}****{m.group(2)[-4:]}", text)
    return PAN_RE.sub(lambda m: f"****{m.group(1)[-4:]}" if _luhn_ok(m.group(1)) else m.group(1), text)


def mask_ibans_in_text(text: str) -> str:
    return IBAN_RE.sub(lambda m: mask_iban(m.group(1)), text)


def mask_sensitive_text(text: str | None) -> str:
    """Per testi che vengono salvati/mostrati (descrizioni bancarie)."""
    if not text:
        return text or ""
    return mask_card_numbers(mask_ibans_in_text(text))


def redact_text(text: str) -> str:
    """Per i log: maschera anche token e password."""
    text = mask_sensitive_text(text)
    text = BEARER_RE.sub(lambda m: f"{m.group(1)}****", text)
    return SECRET_RE.sub(lambda m: m.group(0) if m.group(3).lower() == "bearer"
                         else f"{m.group(1)}{m.group(2)}****", text)
