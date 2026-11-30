"""Nome del negozio dietro la ragione sociale (riquadro «Negozio» nel dettaglio del movimento).

Salva una regola MANUALE in merchant_rules per la chiave esercente del movimento: nome del negozio
e, se indicata, categoria per tutti i movimenti presenti e futuri con la stessa chiave. La descrizione
originale della banca non viene mai toccata; il nome del negozio si vede al posto della descrizione.
"""
from __future__ import annotations

import sqlite3

from budget.core.categorize.engine import merchant_rule, refresh_key, save_merchant_rule
from budget.core.transactions import get_tx, set_category


class MerchantError(ValueError):
    pass


def company_of(conn: sqlite3.Connection, tx: dict) -> tuple[str | None, str | None]:
    """(chiave esercente = ragione sociale normalizzata, nome del negozio già dato o None)."""
    key = tx.get("merchant_key")
    if not key:
        return None, None
    mr = merchant_rule(conn, key, confirmed_only=False)
    return key, (mr["brand"] if mr is not None and mr["source"] == "manuale" else None)


def name_merchant(conn: sqlite3.Connection, tx_id: int, store: str, category_id: int | None = None) -> dict:
    store = " ".join((store or "").split())[:80]
    if not store:
        raise MerchantError("scrivi il nome del negozio")
    tx = get_tx(conn, tx_id)
    key = tx.get("merchant_key") or refresh_key(conn, tx_id).key
    if not key:
        raise MerchantError("questo movimento non ha una ragione sociale")
    if category_id:
        set_category(conn, tx_id, category_id)          # questo movimento: scelta tua esplicita
    res = save_merchant_rule(conn, key, category_id=category_id, brand=store, reason="nome dato dal riquadro Negozio")
    renamed = conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND source != 'system'", (key,)).fetchone()[0]
    return {"company": key, "store": store, "renamed": renamed,
            "categorized": (res.applied + 1) if category_id else 0}
