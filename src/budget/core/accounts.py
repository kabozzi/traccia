"""Saldi per conto e totale."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date


@dataclass
class AccountBalance:
    id: int
    name: str
    kind: str
    iban_masked: str | None
    balance_cents: int
    bank_balance_cents: int | None
    bank_balance_as_of: str | None
    last_tx_date: str | None


def balances(conn: sqlite3.Connection, as_of: date | None = None) -> list[AccountBalance]:
    limit = as_of.isoformat() if as_of else "9999-12-31"
    out = []
    for a in conn.execute("SELECT * FROM accounts WHERE is_active=1 ORDER BY sort_order, id"):
        s = conn.execute(
            "SELECT COALESCE(SUM(amount_cents),0) s, MAX(booking_date) d FROM transactions"
            " WHERE account_id=? AND booking_date <= ?", (a["id"], limit),
        ).fetchone()
        b = conn.execute(
            "SELECT amount_cents, as_of FROM balances WHERE account_id=? AND balance_type='booked'"
            " AND as_of <= ? ORDER BY as_of DESC, id DESC LIMIT 1", (a["id"], limit),
        ).fetchone()
        out.append(AccountBalance(
            a["id"], a["name"], a["kind"], a["iban_masked"], a["opening_balance_cents"] + s["s"],
            b["amount_cents"] if b else None, b["as_of"] if b else None, s["d"],
        ))
    return out


def total(bals: list[AccountBalance]) -> int:
    return sum(b.balance_cents for b in bals)
