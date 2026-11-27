"""Riconciliazione dei contanti: quanto ho davvero nel portafoglio vs quanto risulta.

Differenza negativa  → "Contanti non tracciati" (conta come spesa).
Differenza positiva  → "Rettifica" (non conta come entrata: di solito contanti che avevi già).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from budget.core.money import format_eur
from budget.core.transactions import category_by_slug, insert_tx


@dataclass
class Reconciliation:
    id: int | None
    declared_cents: int
    computed_cents: int
    diff_cents: int
    adjustment_tx_id: int | None

    def summary(self) -> str:
        if self.diff_cents == 0:
            return f"Contanti in ordine: {format_eur(self.declared_cents)}"
        what = "non tracciati" if self.diff_cents < 0 else "in più (rettifica)"
        return (f"Portafoglio {format_eur(self.declared_cents)}, previsti {format_eur(self.computed_cents)}: "
                f"{format_eur(abs(self.diff_cents))} {what}")


def computed_balance(conn: sqlite3.Connection, account_id: int, on_date: str) -> int:
    acc = conn.execute("SELECT opening_balance_cents FROM accounts WHERE id=?", (account_id,)).fetchone()
    s = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM transactions WHERE account_id=? AND booking_date<=?",
                     (account_id, on_date)).fetchone()[0]
    return acc["opening_balance_cents"] + s


def reconcile(conn: sqlite3.Connection, account_id: int, declared_cents: int, at: datetime,
              source: str) -> Reconciliation:
    on_date = at.date().isoformat()
    computed = computed_balance(conn, account_id, on_date)
    diff = declared_cents - computed
    cur = conn.execute(
        "INSERT INTO reconciliations(account_id, at, declared_cents, computed_cents, diff_cents, source)"
        " VALUES (?,?,?,?,?,?)", (account_id, at.isoformat(timespec="minutes"), declared_cents, computed, diff, source))
    rec_id = cur.lastrowid
    tx_id = None
    if diff:
        slug = "contanti-non-tracciati" if diff < 0 else "rettifica"
        label = "Contanti non tracciati" if diff < 0 else "Rettifica contanti (in più del previsto)"
        tx_id = insert_tx(
            conn, account_id=account_id, booking_date=on_date, value_date=on_date, amount_cents=diff,
            description_raw="", description_clean=label, line_key=f"recon:{rec_id}", dedup_key=f"recon:{rec_id}",
            kind="adjustment", category_id=category_by_slug(conn, slug), category_source="system",
            source="reconcile",
        )
        conn.execute("UPDATE reconciliations SET adjustment_tx_id=? WHERE id=?", (tx_id, rec_id))
    return Reconciliation(rec_id, declared_cents, computed, diff, tx_id)
