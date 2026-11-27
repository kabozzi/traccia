"""Chiavi di deduplicazione.

- Se la banca fornisce un ID transazione: "ext:<id>".
- Altrimenti: "h:<sha256(data|importo|descrizione normalizzata)>:<n>", dove n distingue
  movimenti identici nello stesso file (es. due caffè uguali lo stesso giorno).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from datetime import date


def normalize_description(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"\s+", " ", t).strip()


def content_hash(booking_date: date, amount_cents: int, description: str) -> str:
    raw = f"{booking_date.isoformat()}|{amount_cents}|{normalize_description(description)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class KeyGenerator:
    def __init__(self) -> None:
        self._seen: Counter[str] = Counter()

    def key(self, booking_date: date, amount_cents: int, description: str,
            external_id: str | None = None) -> str:
        if external_id:
            return f"ext:{external_id}"
        h = content_hash(booking_date, amount_cents, description)
        n = self._seen[h]
        self._seen[h] += 1
        return f"h:{h}:{n}"
