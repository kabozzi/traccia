"""Operazioni sui movimenti: inserimento, categorizzazione, trasferimenti, coda "Da rivedere".

Le funzioni NON aprono transazioni: è il chiamante (CLI/web) a usare
db.connection.transaction(conn, dry_run=...).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass

from budget.core.categorize.rules import Rule, first_match, load_rules
from budget.core.db.connection import now_iso

TX_FIELDS = (
    "account_id", "booking_date", "value_date", "operation_at", "amount_cents", "currency",
    "bank_category", "description_raw", "description_clean", "merchant", "counterparty", "location",
    "external_id", "line_key", "dedup_key", "kind", "transfer_group", "category_id", "category_source",
    "rule_id", "status", "needs_review", "note", "source", "import_batch_id", "alt_key", "mcc",
    "merchant_key", "op_kind",
)


class TxError(ValueError):
    pass


# --------------------------------------------------------------------------- utilità

def category_by_slug(conn: sqlite3.Connection, slug: str) -> int:
    row = conn.execute("SELECT id FROM categories WHERE slug = ?", (slug,)).fetchone()
    if not row:
        raise TxError(f"categoria di sistema mancante: {slug}")
    return row["id"]


def account_by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM accounts WHERE name = ?", (name,)).fetchone()
    if not row:
        raise TxError(f"conto non trovato: {name}")
    return row


def get_tx(conn: sqlite3.Connection, tx_id: int) -> dict:
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
    if not row:
        raise TxError(f"movimento {tx_id} non trovato")
    return dict(row)


def audit(conn: sqlite3.Connection, entity: str, entity_id: int | None, action: str,
          before: dict | None = None, after: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_log(entity, entity_id, action, before_json, after_json) VALUES (?,?,?,?,?)",
        (entity, entity_id, action,
         json.dumps(before, default=str, ensure_ascii=False) if before is not None else None,
         json.dumps(after, default=str, ensure_ascii=False) if after is not None else None),
    )


def insert_tx(conn: sqlite3.Connection, **fields) -> int:
    fields.setdefault("currency", "EUR")
    fields.setdefault("dedup_key", fields.get("line_key"))
    unknown = set(fields) - set(TX_FIELDS)
    if unknown:
        raise TxError(f"campi sconosciuti: {unknown}")
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    cur = conn.execute(f"INSERT INTO transactions ({cols}) VALUES ({marks})", tuple(fields.values()))
    return cur.lastrowid


def _update_tx(conn: sqlite3.Connection, tx_id: int, **fields) -> None:
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE transactions SET {sets}, updated_at = ? WHERE id = ?",
                 (*fields.values(), now_iso(), tx_id))


# --------------------------------------------------------------------------- coda Da rivedere

def add_review(conn: sqlite3.Connection, item_type: str, ref_id: int | None, reason: str,
               payload: dict | None = None) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO review_queue(item_type, ref_id, reason, payload_json) VALUES (?,?,?,?)",
        (item_type, ref_id, reason, json.dumps(payload, ensure_ascii=False) if payload else None),
    )


def resolve_review(conn: sqlite3.Connection, item_type: str, ref_id: int, resolution: str) -> None:
    conn.execute(
        "UPDATE review_queue SET resolved_at = ?, resolution = ? "
        "WHERE item_type = ? AND ref_id = ? AND resolved_at IS NULL",
        (now_iso(), resolution, item_type, ref_id),
    )


# --------------------------------------------------------------------------- trasferimenti

def _cash_leg_exists(conn: sqlite3.Connection, group: str, account_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM transactions WHERE transfer_group = ? AND account_id = ?", (group, account_id)
    ).fetchone() is not None


def convert_to_transfer(conn: sqlite3.Connection, tx_id: int, to_account_id: int | None,
                        category_id: int, category_source: str, rule_id: int | None = None,
                        withdrawn_cents: int | None = None) -> None:
    """Trasforma un movimento in trasferimento. Se to_account_id è dato crea la riga gemella.

    Per i prelievi ATM con commissione (es. -52,10 = 50,00 prelevati + 2,10 commissione),
    la riga bancaria viene divisa: -50,00 trasferimento e -2,10 "Commissioni bancarie".
    """
    tx = get_tx(conn, tx_id)
    group = tx["transfer_group"] or uuid.uuid4().hex
    amount = tx["amount_cents"]

    if (withdrawn_cents and amount < 0 and withdrawn_cents < -amount
            and tx["dedup_key"] == tx["line_key"]):
        fee = -amount - withdrawn_cents
        _update_tx(conn, tx_id, amount_cents=-withdrawn_cents, dedup_key=f"{tx['line_key']}#1")
        fee_fields = {k: tx[k] for k in TX_FIELDS if k in tx}
        fee_fields.update(
            amount_cents=-fee, dedup_key=f"{tx['line_key']}#2", kind="expense", transfer_group=None,
            category_id=category_by_slug(conn, "finanza/commissioni-bancarie"),
            category_source="system", rule_id=None, needs_review=0,
            description_clean=f"Commissione {tx['description_clean'] or 'prelievo'}",
        )
        insert_tx(conn, **fee_fields)
        amount = -withdrawn_cents

    _update_tx(conn, tx_id, kind="transfer", transfer_group=group, category_id=category_id,
               category_source=category_source, rule_id=rule_id, needs_review=0)

    if to_account_id and to_account_id != tx["account_id"] and not _cash_leg_exists(conn, group, to_account_id):
        insert_tx(
            conn,
            account_id=to_account_id, booking_date=(tx["operation_at"] or tx["value_date"] or tx["booking_date"])[:10],
            value_date=tx["value_date"], operation_at=tx["operation_at"], amount_cents=-amount,
            description_raw="", description_clean=tx["description_clean"] or "Trasferimento",
            merchant=tx["merchant"], line_key=f"xfer:{tx['line_key']}", dedup_key=f"xfer:{tx['dedup_key'].split('#')[0]}",
            kind="transfer", transfer_group=group, category_id=category_id, category_source="system",
            source="system",
        )


def undo_transfer(conn: sqlite3.Connection, tx_id: int) -> None:
    tx = get_tx(conn, tx_id)
    if tx["transfer_group"]:
        # giroconto tra due conti propri: l'altra riga è un movimento vero della banca, non si cancella;
        # torna un movimento normale da rivedere
        for other in conn.execute("SELECT id, amount_cents FROM transactions WHERE transfer_group = ? AND id != ?"
                                  " AND source != 'system' AND kind = 'transfer'", (tx["transfer_group"], tx_id)).fetchall():
            _update_tx(conn, other["id"], kind="expense" if other["amount_cents"] < 0 else "income", transfer_group=None,
                       category_id=category_by_slug(conn, "da-categorizzare"), category_source="none", rule_id=None,
                       needs_review=1)
            add_review(conn, "tx_category", other["id"], "Giroconto annullato sull'altro conto")
        conn.execute("DELETE FROM transactions WHERE transfer_group = ? AND id != ? AND source = 'system'",
                     (tx["transfer_group"], tx_id))
    kind = "expense" if tx["amount_cents"] < 0 else "income"
    _update_tx(conn, tx_id, kind=kind, transfer_group=None)


# --------------------------------------------------------------------------- categorizzazione

@dataclass
class Outcome:
    category_id: int | None
    rule: Rule | None


def _is_transfer_category(conn: sqlite3.Connection, category_id: int | None) -> bool:
    if category_id is None:
        return False
    row = conn.execute("SELECT slug FROM categories WHERE id = ?", (category_id,)).fetchone()
    return bool(row and row["slug"] in ("trasferimento", "prelievo-contanti"))


def apply_rule_outcome(conn: sqlite3.Connection, tx_id: int, rule: Rule | None,
                       withdrawn_cents: int | None = None) -> None:
    """Applica l'esito delle regole a un movimento appena inserito (o da ricalcolare)."""
    tx = get_tx(conn, tx_id)
    if rule is None:
        uncategorized = category_by_slug(conn, "da-categorizzare")
        _update_tx(conn, tx_id, category_id=uncategorized, category_source="none", rule_id=None, needs_review=1)
        add_review(conn, "tx_category", tx_id, "Categoria non riconosciuta")
        return
    conn.execute("UPDATE rules SET hit_count = hit_count + 1, last_hit_at = ? WHERE id = ?", (now_iso(), rule.id))
    if rule.transfer_to_account_id or _is_transfer_category(conn, rule.set_category_id):
        convert_to_transfer(conn, tx_id, rule.transfer_to_account_id, rule.set_category_id,
                            "rule", rule.id, withdrawn_cents=withdrawn_cents)
    else:
        if tx["kind"] == "transfer":
            undo_transfer(conn, tx_id)
        fields = dict(category_id=rule.set_category_id, category_source="rule", rule_id=rule.id, needs_review=0)
        if rule.set_merchant:
            fields["merchant"] = rule.set_merchant
        _update_tx(conn, tx_id, **fields)
    resolve_review(conn, "tx_category", tx_id, "regola")


def set_category(conn: sqlite3.Connection, tx_id: int, category_id: int, source: str = "user") -> dict:
    """Categorizzazione manuale. Gestisce prelievi/trasferimenti. Restituisce il movimento aggiornato."""
    before = get_tx(conn, tx_id)
    if before["source"] == "system":
        raise TxError("questa riga è generata automaticamente: modifica il movimento bancario collegato")
    cat = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
    if not cat:
        raise TxError("categoria inesistente")
    if cat["slug"] == "prelievo-contanti":
        cash = conn.execute("SELECT id FROM accounts WHERE kind = 'cash' ORDER BY sort_order, id LIMIT 1").fetchone()
        convert_to_transfer(conn, tx_id, cash["id"] if cash else None, category_id, source)
    elif cat["slug"] == "trasferimento":
        convert_to_transfer(conn, tx_id, None, category_id, source)
    else:
        if before["kind"] == "transfer":
            undo_transfer(conn, tx_id)
        _update_tx(conn, tx_id, category_id=category_id, category_source=source, rule_id=None, needs_review=0)
    resolve_review(conn, "tx_category", tx_id, "manuale")
    after = get_tx(conn, tx_id)
    audit(conn, "transaction", tx_id, "set_category",
          {"category_id": before["category_id"], "kind": before["kind"]},
          {"category_id": after["category_id"], "kind": after["kind"]})
    return after


@dataclass
class RuleChange:
    tx_id: int
    old_category_id: int | None
    new_category_id: int | None
    rule_id: int | None


def reapply_rules(conn: sqlite3.Connection, include_rule_categorized: bool = True) -> list[RuleChange]:
    """Ricalcola le regole sui movimenti non categorizzati a mano. Non tocca le scelte dell'utente."""
    from budget.core.categorize.engine import decide
    rules = load_rules(conn)
    sources = ("none", "rule") if include_rule_categorized else ("none",)
    rows = conn.execute(
        f"SELECT * FROM transactions WHERE source != 'system' AND category_source IN ({','.join('?' * len(sources))})"
        " ORDER BY booking_date, id", sources,
    ).fetchall()
    changes = []
    for r in rows:
        tx = dict(r)
        rule = decide(conn, tx, rules)     # regola dell'esercente prima di quelle per testo
        if rule is None and tx["category_source"] == "none":
            continue
        new_cat = rule.set_category_id if rule else None
        if rule and new_cat == tx["category_id"] and rule.id == tx["rule_id"]:
            continue
        if rule is None:
            # la regola che lo aveva categorizzato non esiste/non combacia più
            if tx["kind"] == "transfer":
                undo_transfer(conn, tx["id"])
        withdrawn = None
        if rule and rule.transfer_to_account_id:
            from budget.core.cleaning.mps import clean
            withdrawn = clean(tx["bank_category"] or "", tx["description_raw"]).atm_withdrawn_cents
        apply_rule_outcome(conn, tx["id"], rule, withdrawn_cents=withdrawn)
        changes.append(RuleChange(tx["id"], tx["category_id"], new_cat, rule.id if rule else None))
    return changes
