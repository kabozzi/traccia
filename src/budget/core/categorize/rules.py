"""Motore di regole su descrizione / esercente / controparte / causale / importo."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache

FIELDS = ("description", "merchant", "counterparty", "bank_category")
MATCH_TYPES = ("contains", "equals", "starts_with", "regex")


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    id: int
    name: str | None
    priority: int
    field: str
    match_type: str
    pattern: str
    direction: str
    amount_min_cents: int | None
    amount_max_cents: int | None
    account_id: int | None
    set_category_id: int | None
    transfer_to_account_id: int | None
    set_merchant: str | None

    @classmethod
    def from_row(cls, r: sqlite3.Row) -> "Rule":
        return cls(**{k: r[k] for k in cls.__dataclass_fields__})


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


def validate(field: str, match_type: str, pattern: str) -> None:
    if field not in FIELDS:
        raise RuleError(f"campo non valido: {field}")
    if match_type not in MATCH_TYPES:
        raise RuleError(f"tipo di confronto non valido: {match_type}")
    if not pattern or not pattern.strip():
        raise RuleError("il pattern non può essere vuoto")
    if match_type == "regex":
        try:
            _compile(pattern)
        except re.error as exc:
            raise RuleError(f"espressione regolare non valida: {exc}") from exc


def text_matches(match_type: str, pattern: str, value: str | None) -> bool:
    if not value:
        return False
    if match_type == "regex":
        return _compile(pattern).search(value) is not None
    v, p = value.casefold(), pattern.casefold().strip()
    if match_type == "equals":
        return v.strip() == p
    if match_type == "starts_with":
        return v.startswith(p)
    return p in v


def matches(rule: Rule, tx: dict) -> bool:
    amount = tx["amount_cents"]
    if rule.direction == "in" and amount <= 0:
        return False
    if rule.direction == "out" and amount >= 0:
        return False
    if rule.account_id is not None and rule.account_id != tx["account_id"]:
        return False
    if rule.amount_min_cents is not None and abs(amount) < rule.amount_min_cents:
        return False
    if rule.amount_max_cents is not None and abs(amount) > rule.amount_max_cents:
        return False
    value = tx.get("description_raw") if rule.field == "description" else tx.get(rule.field)
    return text_matches(rule.match_type, rule.pattern, value)


def load_rules(conn: sqlite3.Connection) -> list[Rule]:
    rows = conn.execute("SELECT * FROM rules WHERE enabled = 1 ORDER BY priority, id").fetchall()
    return [Rule.from_row(r) for r in rows]


def first_match(rules: list[Rule], tx: dict) -> Rule | None:
    for r in rules:
        if matches(r, tx):
            return r
    return None
