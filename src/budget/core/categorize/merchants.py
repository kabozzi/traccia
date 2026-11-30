"""Nome del negozio dietro la ragione sociale: «XYZ S.R.L.» → «Esselunga».

Usa la tabella merchant_patterns (già applicata a ogni import): il nome scelto vale per i movimenti
futuri e viene applicato subito anche a quelli già presenti. La descrizione originale della banca
(description_raw) non viene mai toccata.
"""
from __future__ import annotations

import sqlite3

from budget.core.categorize.learner import create_rule
from budget.core.transactions import get_tx, set_category


class MerchantError(ValueError):
    pass


def company_of(conn: sqlite3.Connection, tx: dict) -> tuple[str | None, str | None]:
    """(ragione sociale originale, nome del negozio già dato o None)."""
    name = tx.get("merchant") or tx.get("counterparty")
    if not name:
        return None, None
    p = conn.execute("SELECT pattern FROM merchant_patterns WHERE match_type='equals' AND norm(merchant_name)=norm(?)"
                     " ORDER BY id DESC LIMIT 1", (name,)).fetchone()
    return (p["pattern"], name) if p else (name, None)


def name_merchant(conn: sqlite3.Connection, tx_id: int, store: str, category_id: int | None = None) -> dict:
    """Dà un nome al negozio (e, se indicata, una categoria) per tutti i movimenti della stessa ragione sociale."""
    store = " ".join((store or "").split())[:80]
    if not store:
        raise MerchantError("scrivi il nome del negozio")
    tx = get_tx(conn, tx_id)
    if not tx:
        raise MerchantError("movimento non trovato")
    company, old = company_of(conn, tx)
    if not company:
        raise MerchantError("questo movimento non ha una ragione sociale")
    current = old or company
    # 1) nome per i movimenti futuri
    if conn.execute("SELECT 1 FROM merchant_patterns WHERE match_type='equals' AND norm(pattern)=norm(?)",
                    (company,)).fetchone():
        conn.execute("UPDATE merchant_patterns SET merchant_name=? WHERE match_type='equals' AND norm(pattern)=norm(?)",
                     (store, company))
    else:
        conn.execute("INSERT INTO merchant_patterns(pattern, match_type, merchant_name, priority) VALUES (?, 'equals', ?, 50)",
                     (company, store))
    # 2) e per quelli già presenti
    renamed = conn.execute(
        "UPDATE transactions SET merchant=?, description_clean=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')"
        " WHERE source != 'system' AND (norm(merchant) IN (norm(?), norm(?))"
        "  OR (merchant IS NULL AND norm(counterparty) = norm(?)))",
        (store, store, company, current, company)).rowcount
    # 3) le regole sul vecchio nome seguono il nuovo
    conn.execute("UPDATE rules SET pattern=?, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')"
                 " WHERE field='merchant' AND match_type='equals' AND norm(pattern) IN (norm(?), norm(?))",
                 (store, company, current))
    categorized = 0
    if category_id:
        set_category(conn, tx_id, category_id)
        same = conn.execute("SELECT id FROM rules WHERE field='merchant' AND match_type='equals' AND norm(pattern)=norm(?)"
                            " AND origin='learned'", (store,)).fetchall()
        for r in same:   # una sola regola per negozio: la nuova categoria sostituisce la vecchia
            conn.execute("DELETE FROM rules WHERE id=?", (r["id"],))
        _, categorized = create_rule(conn, field="merchant", match_type="equals", pattern=store, category_id=category_id,
                                     origin="learned", name=f"{store} (da {company})"[:120], created_from_tx_id=tx_id)
        categorized += 1
    return {"company": company, "store": store, "renamed": renamed, "categorized": categorized}
