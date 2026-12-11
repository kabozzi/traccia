"""Previsione del saldo a fine mese per un conto (o per tutti).

saldo previsto = saldo attuale
               + ricorrenze attese entro fine mese (entrate e uscite non ancora arrivate)
               + bollette da pagare con scadenza entro fine mese (dalla fase 4, se presenti)
               - spese variabili stimate per i giorni rimanenti
La stima delle spese variabili usa la media giornaliera degli ultimi 90 giorni, escludendo
trasferimenti, rettifiche, categorie fuori dai totali, i movimenti riconosciuti come ricorrenti (per non contarli due volte)
e le singole spese oltre 300 € (occasionali: distorcerebbero la media).
"""
from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

from budget.core.accounts import balances
from budget.core.cards import PendingDebit, exclude_cards_sql, has_linked_card, is_settlement_sql, pending_for
from budget.core.off_totals import off_totals_sql
from budget.core.planning.recurring import Occurrence, upcoming

VARIABLE_WINDOW_DAYS = 90
LUMPY_CENTS = 30_000   # spese singole oltre 300 €: occasionali o ricorrenti, escluse dalla media giornaliera


@dataclass
class Forecast:
    today: date
    month_end: date
    balance_cents: int
    recurring_in_cents: int
    recurring_out_cents: int
    bills_cents: int
    variable_cents: int                 # negativo
    daily_variable_cents: int
    items: list[Occurrence] = field(default_factory=list)
    bills: list[dict] = field(default_factory=list)
    card_cents: int = 0                 # addebiti carta previsti entro fine mese (negativo)
    card_items: list[PendingDebit] = field(default_factory=list)

    @property
    def projected_cents(self) -> int:
        return (self.balance_cents + self.recurring_in_cents + self.recurring_out_cents
                + self.bills_cents + self.variable_cents + self.card_cents)

    @property
    def days_left(self) -> int:
        return (self.month_end - self.today).days


def _recurring_keys(conn: sqlite3.Connection, account_id: int | None) -> list[sqlite3.Row]:
    q = "SELECT * FROM recurring WHERE status IN ('confirmed','proposed')"
    return conn.execute(q + (" AND account_id=?" if account_id else ""), (account_id,) if account_id else ()).fetchall()


def _is_recurring(tx: sqlite3.Row, recs: list[sqlite3.Row]) -> bool:
    who = (tx["merchant"] or tx["counterparty"] or "").strip().lower()
    for r in recs:
        if r["account_id"] != tx["account_id"] or r["match_value"] != who:
            continue
        if r["amount_key_cents"] and r["amount_key_cents"] != tx["amount_cents"]:
            continue
        return True
    return False


def variable_daily_spend(conn: sqlite3.Connection, account_id: int | None, today: date) -> int:
    since = (today - timedelta(days=VARIABLE_WINDOW_DAYS)).isoformat()
    q = ("SELECT * FROM transactions WHERE kind='expense' AND amount_cents < 0 AND booking_date > ? AND booking_date <= ?")
    params: list = [since, today.isoformat()]
    if account_id:
        q += " AND account_id=?"
        params.append(account_id)
    else:
        q += exclude_cards_sql("")
    # l'addebito della carta è previsto a parte (dagli acquisti o, senza movimenti della carta, dagli estratti passati)
    q += " AND NOT " + is_settlement_sql("transactions") + off_totals_sql("")
    rows = conn.execute(q, params).fetchall()
    if not rows:
        return 0
    first = min(date.fromisoformat(r["booking_date"]) for r in rows)
    days = max(30, (today - first).days + 1)   # non estrapolare da pochi giorni di dati
    recs = _recurring_keys(conn, account_id)
    total = sum(-r["amount_cents"] for r in rows
                if -r["amount_cents"] <= LUMPY_CENTS and not _is_recurring(r, recs))
    return int(total / days)


def unpaid_bills(conn: sqlite3.Connection, end: date) -> list[dict]:
    """Bollette da pagare entro end. La tabella arriva con la fase 4: se manca, nessuna bolletta."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bills'").fetchone():
        return []
    return [dict(r) for r in conn.execute(
        "SELECT * FROM bills WHERE status IN ('da_pagare','scaduta') AND due_date <= ? ORDER BY due_date", (end.isoformat(),))]


def month_end_forecast(conn: sqlite3.Connection, account_id: int | None, today: date | None = None) -> Forecast:
    today = today or date.today()
    month_start = today.replace(day=1)
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    bals = balances(conn, as_of=today)
    # si parte dal disponibile (contabile meno i pagamenti in attesa) quando la banca lo fornisce
    bal = sum(b.shown_cents for b in bals if (b.id == account_id if account_id else not b.settles_to))
    occ = upcoming(conn, month_start, month_end, account_id, today=today)
    from budget.core.cards import settled_card_ids, settlement_category_id
    cards, settle_cat = settled_card_ids(conn), settlement_category_id(conn)
    if not account_id:   # «Tutti i conti»: le ricorrenze sulle carte sono già nei loro addebiti
        occ = [o for o in occ if conn.execute("SELECT account_id FROM recurring WHERE id=?", (o.recurring_id,)).fetchone()[0] not in cards]
    if settle_cat:   # l'addebito mensile della carta è previsto a parte, non come ricorrenza
        occ = [o for o in occ if conn.execute("SELECT category_id FROM recurring WHERE id=?", (o.recurring_id,)).fetchone()[0] != settle_cat]
    rec_in = sum(o.amount_cents for o in occ if o.amount_cents > 0)
    rec_out = sum(o.amount_cents for o in occ if o.amount_cents < 0)
    # le bollette non hanno ancora un conto di pagamento: si attribuiscono al conto bancario principale
    bills = unpaid_bills(conn, month_end)
    main_bank = next((b.id for b in bals if b.kind == "bank"), None)
    bills_cents = -sum(b["amount_cents"] for b in bills) if (account_id in (None, main_bank)) else 0
    daily = variable_daily_spend(conn, account_id, today)
    days_left = (month_end - today).days
    card_items = [p for p in pending_for(conn, account_id, today) if p.debit_date <= month_end]
    return Forecast(today, month_end, bal, rec_in, rec_out, bills_cents, -daily * days_left, daily, occ,
                    bills if bills_cents else [], sum(p.amount_cents for p in card_items), card_items)
