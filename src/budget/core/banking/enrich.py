"""Arricchimento: dare il nome vero agli addebiti generici del conto bancario.

Esempio: sul conto MPS compare "Addebito SDD – PayPal -10,99 €"; dal collegamento PayPal
risulta "Spotify -10,99 €" due giorni prima. L'addebito MPS viene rinominato "Spotify"
(e ricategorizzato dalle regole). Le spese restano una sola: quella sul conto bancario.

Abbinamento: stesso importo, addebito bancario tra 0 e 6 giorni dopo il pagamento sul
servizio, controparte bancaria che contiene il nome del servizio. Nei casi ambigui (più
pagamenti uguali nello stesso periodo) si abbina in ordine di data, uno a uno.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from budget.core.banking.models import BankTx
from budget.core.categorize.rules import first_match, load_rules
from budget.core.db.connection import now_iso
from budget.core.masking import mask_sensitive_text
from budget.core.categorize.engine import categorize_tx, refresh_key
from budget.core.transactions import apply_rule_outcome, audit, get_tx

MAX_LAG_DAYS = 6
ENRICH_PROVIDERS = {"paypal": "PayPal"}   # nome ASPSP (minuscolo) -> nome da cercare negli addebiti bancari


def provider_for(aspsp_name: str) -> str | None:
    return ENRICH_PROVIDERS.get((aspsp_name or "").strip().lower())


@dataclass
class EnrichStats:
    stored: int = 0
    duplicate: int = 0
    matched: int = 0
    unmatched: int = 0


def _merchant(t: BankTx) -> str | None:
    name = (t.counterparty or "").strip()
    if not name:
        name = (t.description or "").strip()[:60]
    return mask_sensitive_text(name) or None


def store(conn: sqlite3.Connection, connection_id: int, provider: str, txs: list[BankTx]) -> EnrichStats:
    st = EnrichStats()
    for t in txs:
        if t.status == "pending" or t.amount_cents == 0:
            continue
        raw = t.external_id or f"{t.booking_date}|{t.amount_cents}|{t.description}|{t.counterparty}"
        key = hashlib.sha256(f"{provider}:{raw}".encode()).hexdigest()[:40]
        cur = conn.execute(
            "INSERT OR IGNORE INTO enrichments(connection_id, provider, external_key, booking_date, amount_cents,"
            " merchant, description) VALUES (?,?,?,?,?,?,?)",
            (connection_id, provider, key, t.booking_date.isoformat(), t.amount_cents, _merchant(t),
             mask_sensitive_text(t.description)[:300]))
        if cur.rowcount:
            st.stored += 1
        else:
            st.duplicate += 1
    return st


def match(conn: sqlite3.Connection, provider: str) -> EnrichStats:
    """Abbina i pagamenti del servizio agli addebiti bancari non ancora arricchiti."""
    st = EnrichStats()
    needle = provider.lower()
    rules = load_rules(conn)
    pending = conn.execute(
        "SELECT * FROM enrichments WHERE provider=? AND matched_tx_id IS NULL AND amount_cents < 0"
        " AND merchant IS NOT NULL ORDER BY booking_date, id", (provider,)).fetchall()
    for e in pending:
        d = date.fromisoformat(e["booking_date"])
        cand = conn.execute(
            "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE a.kind IN ('bank','card') AND t.amount_cents=? AND t.booking_date BETWEEN ? AND ?"
            " AND (lower(COALESCE(t.merchant,'')) LIKE ? OR lower(COALESCE(t.counterparty,'')) LIKE ?"
            "      OR lower(t.description_raw) LIKE ?)"
            " AND t.id NOT IN (SELECT matched_tx_id FROM enrichments WHERE matched_tx_id IS NOT NULL)"
            " AND NOT EXISTS (SELECT 1 FROM enrichment_rejections r WHERE r.enrichment_id=? AND r.tx_id=t.id)"
            " ORDER BY t.booking_date, t.id LIMIT 1",
            (e["amount_cents"], d.isoformat(), (d + timedelta(days=MAX_LAG_DAYS)).isoformat(),
             f"%{needle}%", f"%{needle}%", f"%{needle}%", e["id"])).fetchone()
        if not cand:
            st.unmatched += 1
            continue
        before = {"merchant": cand["merchant"], "description_clean": cand["description_clean"],
                  "category_id": cand["category_id"]}
        merchant = e["merchant"]
        conn.execute("UPDATE transactions SET merchant=?, description_clean=?, updated_at=? WHERE id=?",
                     (merchant, f"{merchant} (via {provider})", now_iso(), cand["id"]))
        conn.execute("UPDATE enrichments SET matched_tx_id=?, matched_at=? WHERE id=?", (cand["id"], now_iso(), e["id"]))
        if cand["category_source"] in ("none", "rule"):
            categorize_tx(conn, cand["id"], rules)
        else:
            refresh_key(conn, cand["id"])   # chiave dal nome arrivato da PayPal
        audit(conn, "transaction", cand["id"], f"enrich:{provider}", before,
              {"merchant": merchant, "enrichment_id": e["id"]})
        st.matched += 1

    # trasferimenti dal saldo del servizio al conto: -X sul servizio, +X sul conto qualche giorno dopo
    outgoing = conn.execute(
        "SELECT * FROM enrichments WHERE provider=? AND matched_tx_id IS NULL AND amount_cents < 0"
        " ORDER BY booking_date, id", (provider,)).fetchall()
    for e in outgoing:
        d = date.fromisoformat(e["booking_date"])
        cand = conn.execute(
            "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
            " WHERE a.kind IN ('bank','card') AND t.amount_cents=? AND t.booking_date BETWEEN ? AND ?"
            " AND (lower(COALESCE(t.merchant,'')) LIKE ? OR lower(COALESCE(t.counterparty,'')) LIKE ?"
            "      OR lower(t.description_raw) LIKE ?)"
            " AND t.id NOT IN (SELECT matched_tx_id FROM enrichments WHERE matched_tx_id IS NOT NULL)"
            " AND NOT EXISTS (SELECT 1 FROM enrichment_rejections r WHERE r.enrichment_id=? AND r.tx_id=t.id)"
            " ORDER BY t.booking_date, t.id LIMIT 1",
            (-e["amount_cents"], d.isoformat(), (d + timedelta(days=MAX_LAG_DAYS)).isoformat(),
             f"%{needle}%", f"%{needle}%", f"%{needle}%", e["id"])).fetchone()
        if not cand:
            continue
        before = {"merchant": cand["merchant"], "description_clean": cand["description_clean"],
                  "category_id": cand["category_id"]}
        conn.execute("UPDATE transactions SET description_clean=?, updated_at=? WHERE id=?",
                     (f"Dal saldo {provider} al conto", now_iso(), cand["id"]))
        conn.execute("UPDATE enrichments SET matched_tx_id=?, matched_at=? WHERE id=?", (cand["id"], now_iso(), e["id"]))
        audit(conn, "transaction", cand["id"], f"enrich:{provider}", before, {"enrichment_id": e["id"], "kind": "withdrawal"})
        st.matched += 1
        st.unmatched = max(0, st.unmatched - 1)
    return st


def undo(conn: sqlite3.Connection, tx_id: int, reject: bool = True) -> bool:
    """Annulla l'arricchimento di un movimento: ripristina nome e descrizione originali e, se la categoria
    era automatica, la ricalcola con le regole. Con reject=True l'abbinamento viene ricordato come
    rifiutato e non si ripresenta alle sincronizzazioni successive."""
    row = conn.execute("SELECT before_json FROM audit_log WHERE entity='transaction' AND entity_id=?"
                       " AND action LIKE 'enrich:%' ORDER BY id DESC LIMIT 1", (tx_id,)).fetchone()
    links = [r["id"] for r in conn.execute("SELECT id FROM enrichments WHERE matched_tx_id=?", (tx_id,))]
    if not row or not links:
        return False
    before = json.loads(row["before_json"])
    conn.execute("UPDATE transactions SET merchant=?, description_clean=?, updated_at=? WHERE id=?",
                 (before["merchant"], before["description_clean"], now_iso(), tx_id))
    conn.execute("UPDATE enrichments SET matched_tx_id=NULL, matched_at=NULL WHERE matched_tx_id=?", (tx_id,))
    if reject:
        conn.executemany("INSERT OR IGNORE INTO enrichment_rejections(enrichment_id, tx_id) VALUES (?,?)",
                         [(eid, tx_id) for eid in links])
    tx = get_tx(conn, tx_id)
    if tx["category_source"] in ("none", "rule"):
        categorize_tx(conn, tx_id)
    else:
        refresh_key(conn, tx_id)
    audit(conn, "transaction", tx_id, "enrich_undo", {"enrichment_ids": links}, before)
    return True
