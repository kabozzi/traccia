"""Riconoscimento dello stesso movimento arrivato da fonti diverse.

Una riga bancaria può essere stata divisa (prelievo ATM = prelievo + commissione), quindi il
confronto avviene sul totale delle righe con la stessa line_key.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

FILE_SOURCES = ("mps_xlsx", "mps_csv")
API_SOURCES = ("enablebanking",)


def _candidates(conn: sqlite3.Connection, account_id: int, booking: date, amount_cents: int,
                sources: tuple[str, ...], extra_where: str, days: int) -> list[str]:
    marks = ",".join("?" * len(sources))
    lo, hi = (booking - timedelta(days=days)).isoformat(), (booking + timedelta(days=days)).isoformat()
    rows = conn.execute(
        f"SELECT line_key, MIN(booking_date) d FROM transactions WHERE account_id=? AND source IN ({marks})"
        f" AND booking_date BETWEEN ? AND ? {extra_where}"
        f" GROUP BY line_key HAVING SUM(amount_cents)=? ORDER BY ABS(julianday(d) - julianday(?)), MIN(id)",
        (account_id, *sources, lo, hi, amount_cents, booking.isoformat()),
    ).fetchall()
    return [r["line_key"] for r in rows]


def find_file_twin(conn: sqlite3.Connection, account_id: int, booking: date, amount_cents: int) -> str | None:
    """Per un movimento dall'API: cerca la stessa riga già importata da file e non ancora collegata."""
    for days in (0, 3):
        keys = _candidates(conn, account_id, booking, amount_cents, FILE_SOURCES,
                           "AND external_id IS NULL AND source != 'system'", days)
        if keys:
            return keys[0]
    return None


def find_api_twin(conn: sqlite3.Connection, account_id: int, booking: date, amount_cents: int) -> str | None:
    """Per una riga da file: cerca lo stesso movimento già arrivato dall'API e non ancora collegato."""
    for days in (0, 3):
        keys = _candidates(conn, account_id, booking, amount_cents, API_SOURCES, "AND alt_key IS NULL", days)
        if keys:
            return keys[0]
    return None
