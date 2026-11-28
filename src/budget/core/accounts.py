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
    available_cents: int | None = None      # saldo disponibile comunicato dalla banca
    available_as_of: str | None = None
    settles_to: int | None = None           # carta: conto su cui arriva l'addebito mensile

    @property
    def shown_cents(self) -> int:
        """Il saldo su cui ragionare: il disponibile se la banca lo fornisce, altrimenti quello calcolato."""
        return self.available_cents if self.available_cents is not None else self.balance_cents

    @property
    def pending_cents(self) -> int | None:
        """Pagamenti in attesa: disponibile meno contabile, presi dalla stessa lettura della banca."""
        if self.available_cents is None or self.bank_balance_cents is None:
            return None
        return self.available_cents - self.bank_balance_cents


def balances(conn: sqlite3.Connection, as_of: date | None = None) -> list[AccountBalance]:
    limit = as_of.isoformat() if as_of else "9999-12-31"
    out = []
    for a in conn.execute("SELECT * FROM accounts WHERE is_active=1 ORDER BY sort_order, id"):
        s = conn.execute(
            "SELECT COALESCE(SUM(amount_cents),0) s, MAX(booking_date) d FROM transactions"
            " WHERE account_id=? AND booking_date <= ?", (a["id"], limit),
        ).fetchone()
        b = conn.execute(
            "SELECT amount_cents, as_of, created_at, source FROM balances WHERE account_id=? AND balance_type='booked'"
            " AND as_of <= ? ORDER BY as_of DESC, id DESC LIMIT 1", (a["id"], limit),
        ).fetchone()
        # il disponibile vale solo se viene dalla STESSA lettura della banca del contabile più recente
        # (stessa fonte, stesso giorno): altrimenti il confronto «in attesa» sarebbe falso
        av = conn.execute(
            "SELECT amount_cents, as_of FROM balances WHERE account_id=? AND balance_type='available'"
            " AND source=? AND as_of=? ORDER BY id DESC LIMIT 1",
            (a["id"], b["source"], b["as_of"]),
        ).fetchone() if b else None
        out.append(AccountBalance(
            a["id"], a["name"], a["kind"], a["iban_masked"], a["opening_balance_cents"] + s["s"],
            b["amount_cents"] if b else None, b["as_of"] if b else None, s["d"],
            av["amount_cents"] if av else None, av["as_of"] if av else None,
            # la carta si esclude dai totali solo se ha movimenti (altrimenti non «spiega» nessun addebito)
            a["settles_to_account_id"] if ("settles_to_account_id" in a.keys() and a["kind"] == "card" and s["d"]) else None,
        ))
    return out


def total(bals: list[AccountBalance]) -> int:
    return sum(b.balance_cents for b in bals)


def total_shown(bals: list[AccountBalance]) -> int:
    """Totale su cui ragionare: le carte addebitate su un conto non si sommano (il loro debito
    verrà pagato dal conto, ed è già nella previsione come addebito futuro)."""
    return sum(b.shown_cents for b in bals if not b.settles_to)
