"""Impara dalle correzioni: dopo una ricategorizzazione propone una regola."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass

from budget.core.categorize.rules import Rule, first_match, load_rules, text_matches, validate
from budget.core.transactions import apply_rule_outcome, get_tx


@dataclass
class RuleProposal:
    tx_id: int
    field: str
    match_type: str
    pattern: str
    direction: str
    category_id: int
    category_name: str
    other_matches: int   # altri movimenti (non scelti a mano) a cui si applicherebbe

    def as_dict(self) -> dict:
        return asdict(self)


def propose_rule(conn: sqlite3.Connection, tx_id: int) -> RuleProposal | None:
    tx = get_tx(conn, tx_id)
    if tx["category_id"] is None:
        return None
    cat = conn.execute("SELECT name, slug FROM categories WHERE id = ?", (tx["category_id"],)).fetchone()
    if cat["slug"] in ("da-categorizzare", "contanti-non-tracciati", "rettifica"):
        return None
    from budget.core.off_totals import is_off_totals
    if is_off_totals(conn, tx["category_id"]):     # partite di giro: si scelgono movimento per movimento
        return None
    if tx["merchant"] and tx["merchant"] != "Prelievo ATM":
        field, pattern = "merchant", tx["merchant"]
    elif tx["counterparty"]:
        field, pattern = "counterparty", tx["counterparty"]
    else:
        return None
    direction = "out" if tx["amount_cents"] < 0 else "in"

    # se una regola esistente porta già allo stesso risultato, non serve proporla
    existing = first_match(load_rules(conn), tx)
    if existing and existing.set_category_id == tx["category_id"]:
        return None
    dup = conn.execute(
        "SELECT 1 FROM rules WHERE field=? AND match_type='equals' AND lower(pattern)=lower(?) AND set_category_id=?",
        (field, pattern, tx["category_id"]),
    ).fetchone()
    if dup:
        return None

    others = conn.execute(
        f"SELECT COUNT(*) FROM transactions WHERE id != ? AND source != 'system' AND category_source != 'user'"
        f" AND lower({field}) = lower(?) AND (category_id IS NULL OR category_id != ?)"
        f" AND {'amount_cents < 0' if direction == 'out' else 'amount_cents > 0'}",
        (tx_id, pattern, tx["category_id"]),
    ).fetchone()[0]
    return RuleProposal(tx_id, field, "equals", pattern, direction, tx["category_id"], cat["name"], others)


def create_rule(conn: sqlite3.Connection, *, field: str, match_type: str, pattern: str, category_id: int,
                direction: str = "any", priority: int = 100, origin: str = "user",
                name: str | None = None, created_from_tx_id: int | None = None,
                amount_min_cents: int | None = None, amount_max_cents: int | None = None,
                transfer_to_account_id: int | None = None, apply_now: bool = True) -> tuple[int, int]:
    """Crea una regola e (opzionale) la applica ai movimenti non scelti a mano. Ritorna (id, applicati)."""
    validate(field, match_type, pattern)
    if direction not in ("in", "out", "any"):
        raise ValueError("direzione non valida")
    cur = conn.execute(
        "INSERT INTO rules(name, priority, field, match_type, pattern, direction, amount_min_cents,"
        " amount_max_cents, set_category_id, transfer_to_account_id, origin, created_from_tx_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (name or pattern, priority, field, match_type, pattern.strip(), direction, amount_min_cents,
         amount_max_cents, category_id, transfer_to_account_id, origin, created_from_tx_id),
    )
    rule_id = cur.lastrowid
    applied = 0
    if apply_now:
        from budget.core.categorize.engine import decide
        rule = Rule.from_row(conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone())
        all_rules = load_rules(conn)
        rows = conn.execute(
            "SELECT * FROM transactions WHERE source != 'system' AND category_source IN ('none','rule')"
        ).fetchall()
        for r in rows:
            tx = dict(r)
            value = tx["description_raw"] if field == "description" else tx.get(field)
            if not text_matches(match_type, pattern, value):
                continue
            best = decide(conn, tx, all_rules)   # una regola dell'esercente confermata ha la precedenza
            if best is not None and best.id == rule_id:
                if tx["category_id"] != category_id or tx["rule_id"] != rule_id:
                    apply_rule_outcome(conn, tx["id"], rule)
                    applied += 1
    return rule_id, applied
