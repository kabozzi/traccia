"""Giro di categorizzazione (comando `budget categorizza` e job pianificato).

Livelli 1-2 (sempre, senza rete): chiavi esercente ricalcolate, regole imparate dalle tue scelte
passate, regole per esercente applicate. Livello 3 (AI) solo se attivato in config.toml.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from budget.core.categorize import engine


@dataclass
class Summary:
    review_before: int = 0
    review_after: int = 0
    keys_changed: int = 0
    review_keys_before: int = 0          # chiavi distinte tra i movimenti da rivedere
    learned: list = field(default_factory=list)
    by_merchant_rules: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def resolved(self) -> int:
        return self.review_before - self.review_after


def _review_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM transactions WHERE needs_review=1").fetchone()[0]


def run_rules(conn: sqlite3.Connection) -> Summary:
    """Livelli 1 e 2. Da chiamare dentro una transazione (con dry_run per non salvare nulla)."""
    s = Summary(review_before=_review_count(conn))
    for r in conn.execute("SELECT id, merchant_key, op_kind FROM transactions WHERE source != 'system'").fetchall():
        info = engine.refresh_key(conn, r["id"])
        s.keys_changed += (info.key != r["merchant_key"]) or (info.kind != r["op_kind"])
    s.review_keys_before = conn.execute("SELECT COUNT(DISTINCT merchant_key) FROM transactions"
                                        " WHERE needs_review=1 AND merchant_key IS NOT NULL").fetchone()[0]
    s.learned = engine.learn_from_history(conn, apply=True)
    for (key,) in conn.execute("SELECT merchant_key FROM merchant_rules WHERE status='confermata' AND category_id IS NOT NULL").fetchall():
        s.by_merchant_rules += engine.apply_merchant_rule(conn, key).applied
    s.review_after = _review_count(conn)
    return s
