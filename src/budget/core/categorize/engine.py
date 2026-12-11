"""Livello 2: categorizzazione con regole per esercente (merchant_rules) e regole per testo (rules).

Priorità, dalla più forte:
1. categoria scelta a mano sul singolo movimento (category_source='user'): mai toccata;
2. merchant_rules confermata (manuale, o proposta AI confermata da te);
3. regole per testo (tabella rules: «contiene ESSELUNGA» → Spesa, prelievi, giroconti…);
4. altrimenti «da rivedere». Le proposte AI (merchant_rules 'da_rivedere') non vengono mai applicate
   da sole, salvo soglia auto_apply_threshold impostata in config.toml.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from budget.core.categorize.merchant_key import GENERIC_KEYS, KeyInfo, key_for_tx
from budget.core.categorize.rules import Rule, first_match, load_rules
from budget.core.transactions import apply_rule_outcome, get_tx, set_category
from budget.core.db.connection import now_iso
from budget.core.off_totals import off_totals_sql

UNCATEGORIZED_SLUGS = ("da-categorizzare",)


def refresh_key(conn: sqlite3.Connection, tx_id: int) -> KeyInfo:
    """Ricalcola chiave esercente e tipo di operazione dalla descrizione originale."""
    tx = get_tx(conn, tx_id)
    e = conn.execute("SELECT merchant FROM enrichments WHERE matched_tx_id=? ORDER BY id DESC LIMIT 1", (tx_id,)).fetchone()
    info = key_for_tx(tx, e["merchant"] if e else None)
    conn.execute("UPDATE transactions SET merchant_key=?, op_kind=? WHERE id=?", (info.key, info.kind, tx_id))
    return info


def merchant_rule(conn: sqlite3.Connection, key: str | None, confirmed_only: bool = True) -> sqlite3.Row | None:
    if not key:
        return None
    return conn.execute("SELECT * FROM merchant_rules WHERE merchant_key=?" + (" AND status='confermata'" if confirmed_only else ""),
                        (key,)).fetchone()


def _as_rule(mr: sqlite3.Row) -> Rule:
    """Una regola per esercente vista come regola del motore (senza id: il movimento non punta a «rules»)."""
    return Rule(id=None, name=mr["brand"] or mr["merchant_key"], priority=0, field="merchant", match_type="equals",
                pattern=mr["merchant_key"], direction="any", amount_min_cents=None, amount_max_cents=None,
                account_id=None, set_category_id=mr["category_id"], transfer_to_account_id=None, set_merchant=None)


def decide(conn: sqlite3.Connection, tx: dict, rules: list[Rule]) -> Rule | None:
    mr = merchant_rule(conn, tx.get("merchant_key"))
    if mr is not None and mr["category_id"]:
        return _as_rule(mr)
    return first_match(rules, tx)


def categorize_tx(conn: sqlite3.Connection, tx_id: int, rules: list[Rule] | None = None,
                  withdrawn_cents: int | None = None) -> Rule | None:
    """Per un movimento appena inserito (o da ricalcolare, se non scelto a mano)."""
    refresh_key(conn, tx_id)
    tx = get_tx(conn, tx_id)
    if tx["category_source"] == "user":
        return None
    rule = decide(conn, tx, rules if rules is not None else load_rules(conn))
    apply_rule_outcome(conn, tx_id, rule, withdrawn_cents=withdrawn_cents)
    return rule


# ------------------------------------------------------------------ regole per esercente

@dataclass
class ApplyResult:
    key: str
    applied: int          # movimenti ricategorizzati
    skipped_user: int     # movimenti con categoria scelta a mano: lasciati com'erano


def apply_merchant_rule(conn: sqlite3.Connection, key: str) -> ApplyResult:
    """Applica la regola dell'esercente a tutti i suoi movimenti non scelti a mano."""
    mr = merchant_rule(conn, key)
    res = ApplyResult(key, 0, 0)
    if mr is None or not mr["category_id"]:
        return res
    rule = _as_rule(mr)
    for r in conn.execute("SELECT id, category_id, category_source, needs_review, kind FROM transactions"
                          " WHERE merchant_key=? AND source != 'system'", (key,)).fetchall():
        if r["category_source"] == "user":
            res.skipped_user += 1
            continue
        if r["kind"] == "transfer" and r["category_source"] == "system":
            continue          # giroconto tra conti propri già collegato: non è una spesa dell'esercente
        if r["category_id"] == mr["category_id"] and not r["needs_review"]:
            continue
        apply_rule_outcome(conn, r["id"], rule)
        res.applied += 1
    return res


def save_merchant_rule(conn: sqlite3.Connection, key: str, *, category_id: int | None, brand: str | None = None,
                       activity: str | None = None, reason: str | None = None) -> ApplyResult:
    """Scelta TUA (conferma o correzione): regola manuale confermata, applicata a tutti i movimenti della chiave."""
    conn.execute(
        "INSERT INTO merchant_rules(merchant_key, brand, activity, category_id, source, status, reason, updated_at)"
        " VALUES (?,?,?,?, 'manuale', 'confermata', ?, ?) ON CONFLICT(merchant_key) DO UPDATE SET"
        " brand=COALESCE(excluded.brand, merchant_rules.brand), activity=COALESCE(excluded.activity, merchant_rules.activity),"
        " category_id=COALESCE(excluded.category_id, merchant_rules.category_id), source='manuale', status='confermata',"
        " reason=COALESCE(excluded.reason, merchant_rules.reason), updated_at=excluded.updated_at",
        (key, brand, activity, category_id, reason, now_iso()))
    return apply_merchant_rule(conn, key)


def key_is_mixed(conn: sqlite3.Connection, key: str) -> bool:
    """L'esercente ha sia uscite sia entrate (es. pagamenti e rimborsi, o l'intermediario PayPal generico)."""
    r = conn.execute("SELECT MIN(amount_cents) lo, MAX(amount_cents) hi FROM transactions"
                     " WHERE merchant_key=? AND source != 'system'", (key,)).fetchone()
    return r["lo"] is not None and r["lo"] < 0 < r["hi"]


def categorize_direction(conn: sqlite3.Connection, key: str, direction: str, category_id: int) -> ApplyResult:
    """Categoria scelta su una scheda «Da rivedere» di un esercente con movimenti in entrambi i versi: vale solo
    per i movimenti da rivedere di quel verso (come scelte fatte a mano), non diventa una regola dell'esercente."""
    res = ApplyResult(key, 0, 0)
    sign = "< 0" if direction == "out" else "> 0"
    for r in conn.execute(f"SELECT id, category_source FROM transactions WHERE merchant_key=? AND source != 'system'"
                          f" AND needs_review=1 AND amount_cents {sign}", (key,)).fetchall():
        if r["category_source"] == "user":
            res.skipped_user += 1
            continue
        set_category(conn, r["id"], category_id)
        res.applied += 1
    return res


def save_ai_proposal(conn: sqlite3.Connection, key: str, *, brand: str | None, activity: str | None,
                     category_id: int | None, ai_category: str | None, confidence: float | None,
                     reason: str | None, sources_json: str | None, grounded: bool, source: str = "ai") -> bool:
    """Proposta dell'AI: resta «da_rivedere». Non tocca MAI una regola manuale. True se salvata."""
    cur = merchant_rule(conn, key, confirmed_only=False)
    if cur is not None and cur["source"] == "manuale":
        return False
    conn.execute(
        "INSERT INTO merchant_rules(merchant_key, brand, activity, category_id, source, status, confidence, reason,"
        " sources_json, ai_category, grounded, updated_at) VALUES (?,?,?,?,?, 'da_rivedere', ?,?,?,?,?,?)"
        " ON CONFLICT(merchant_key) DO UPDATE SET brand=excluded.brand, activity=excluded.activity,"
        " category_id=excluded.category_id, source=excluded.source, status='da_rivedere', confidence=excluded.confidence,"
        " reason=excluded.reason, sources_json=excluded.sources_json, ai_category=excluded.ai_category,"
        " grounded=excluded.grounded, updated_at=excluded.updated_at WHERE merchant_rules.source != 'manuale'",
        (key, brand, activity, category_id, source, confidence, reason, sources_json, ai_category, int(grounded), now_iso()))
    return True


# ------------------------------------------------------------------ imparare dalle scelte passate

@dataclass
class Learned:
    key: str
    category_id: int
    choices: int          # quante volte hai scelto questa categoria per la chiave
    to_apply: int         # movimenti da rivedere/non scelti a mano che verrebbero categorizzati


def learn_from_history(conn: sqlite3.Connection, apply: bool = False) -> list[Learned]:
    """Chiavi per cui hai SEMPRE scelto la stessa categoria a mano → regola manuale.
    Le chiavi generiche (PayPal, Amazon, Satispay…) e quelle con scelte diverse restano da rivedere."""
    skip = set(UNCATEGORIZED_SLUGS)
    rows = conn.execute(
        "SELECT t.merchant_key k, t.category_id c, COUNT(*) n FROM transactions t JOIN categories c ON c.id=t.category_id"
        " WHERE t.category_source='user' AND t.merchant_key IS NOT NULL AND t.source != 'system'"
        " AND c.slug NOT IN (%s)" % ",".join("?" * len(skip)) + off_totals_sql("t") +
        " GROUP BY t.merchant_key, t.category_id", tuple(skip)).fetchall()
    by_key: dict[str, list] = {}
    for r in rows:
        by_key.setdefault(r["k"], []).append(r)
    out = []
    for key, choices in by_key.items():
        if len(choices) != 1 or key in GENERIC_KEYS or key.split()[0] in GENERIC_KEYS:
            continue
        if merchant_rule(conn, key, confirmed_only=False) is not None:
            continue          # già decisa (da te o in attesa di una tua revisione)
        cat, n = choices[0]["c"], choices[0]["n"]
        # prudenza: una scelta che contraddice movimenti già categorizzati dalle regole per testo
        # potrebbe essere un caso particolare → non si impara (si riempiono solo i buchi)
        if conn.execute("SELECT 1 FROM transactions WHERE merchant_key=? AND category_source='rule' AND needs_review=0"
                        " AND category_id IS NOT ? LIMIT 1", (key, cat)).fetchone():
            continue
        todo = conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND source != 'system'"
                            " AND category_source != 'user' AND (category_id IS NOT ? OR needs_review=1)", (key, cat)).fetchone()[0]
        out.append(Learned(key, cat, n, todo))
        if apply:
            save_merchant_rule(conn, key, category_id=cat, reason=f"dalle tue scelte passate ({n})")
    return out
