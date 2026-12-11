"""Arricchimento: dare il nome vero agli addebiti generici del conto bancario.

Esempio: sul conto MPS compare "Addebito SDD – PayPal -10,99 €"; dal collegamento PayPal
risulta "Spotify -10,99 €" due giorni prima. L'addebito MPS viene rinominato "Spotify"
(e ricategorizzato dalle regole). Le spese restano una sola: quella sul conto bancario.

Abbinamento: stesso importo, addebito bancario tra 0 e 6 giorni dopo il pagamento sul
servizio, controparte bancaria che contiene il nome del servizio. Nei casi ambigui (più
pagamenti uguali nello stesso periodo) si abbina in ordine di data, uno a uno.

Importi quasi uguali (fino a 2 € di differenza): mai da soli. Nel dettaglio del movimento compare un
«possibile abbinamento» da confermare, e si può collegare a mano un pagamento vicino per data.

Bonifici in entrata dal servizio: se sul servizio c'è un accredito di pari importo nei 6 giorni prima, il
bonifico prende il nome di chi ha pagato («Rimborso da … (via PayPal)», con la categoria dei rimborsi proposta
e da confermare) oppure, se viene da un privato, resta «Dal saldo PayPal al conto» senza nomi. Mai giroconto.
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
NEAR_CENTS = 200          # differenza massima per proporre (mai applicare da soli) un abbinamento
MANUAL_DAYS_BEFORE, MANUAL_DAYS_AFTER = 10, 3     # finestra dei pagamenti proposti per il collegamento a mano
REFUND_SLUG = "entrate/rimborsi"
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


def _apply(conn: sqlite3.Connection, e: sqlite3.Row, cand: sqlite3.Row, provider: str, rules=None,
           how: str | None = None) -> None:
    """Rinomina l'addebito bancario con il nome arrivato dal servizio e lo collega al pagamento."""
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
    after = {"merchant": merchant, "enrichment_id": e["id"]}
    if how:
        after["how"] = how
    audit(conn, "transaction", cand["id"], f"enrich:{provider}", before, after)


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
        _apply(conn, e, cand, provider, rules)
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
    label_incoming(conn, provider)
    return st


# ------------------------------------------------------------------ bonifici in entrata dal servizio

def label_incoming(conn: sqlite3.Connection, provider: str) -> int:
    """Dà un nome ai bonifici in entrata dal servizio guardando l'accredito di pari importo ricevuto lì nei 6
    giorni prima. Da un esercente: «Rimborso da <esercente> (via PayPal)» con la categoria dei rimborsi proposta
    (resta da rivedere: la conferma è tua). Da un privato: «Dal saldo PayPal al conto», senza il nome, da rivedere.
    Tocca solo movimenti senza categoria; non crea mai un giroconto. Ritorna quanti ne ha rinominati."""
    from budget.core.categorize.merchant_key import paypal_private_name

    needle = f"%{provider.lower()}%"
    refund = conn.execute("SELECT id FROM categories WHERE slug=?", (REFUND_SLUG,)).fetchone()
    rows = conn.execute(
        "SELECT t.* FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " WHERE a.kind IN ('bank','card') AND t.amount_cents > 0 AND t.kind='income' AND t.source != 'system'"
        " AND t.category_source='none'"
        " AND (lower(COALESCE(t.merchant,'')) LIKE ? OR lower(COALESCE(t.counterparty,'')) LIKE ?"
        "      OR lower(t.description_raw) LIKE ?)"
        " AND NOT EXISTS (SELECT 1 FROM enrichments c WHERE c.credit_tx_id=t.id)"
        " ORDER BY t.booking_date, t.id", (needle, needle, needle)).fetchall()
    done = 0
    for t in rows:
        d = date.fromisoformat(t["booking_date"])
        c = conn.execute(
            "SELECT * FROM enrichments WHERE provider=? AND amount_cents=? AND credit_tx_id IS NULL AND matched_tx_id IS NULL"
            " AND merchant IS NOT NULL AND booking_date BETWEEN ? AND ? ORDER BY booking_date DESC, id DESC LIMIT 1",
            (provider, t["amount_cents"], (d - timedelta(days=MAX_LAG_DAYS)).isoformat(), d.isoformat())).fetchone()
        if not c:
            continue
        before = {"description_clean": t["description_clean"], "category_id": t["category_id"],
                  "category_source": t["category_source"], "needs_review": t["needs_review"]}
        conn.execute("UPDATE enrichments SET credit_tx_id=? WHERE id=?", (t["id"], c["id"]))
        if paypal_private_name(c["merchant"]):
            conn.execute("UPDATE transactions SET description_clean=?, needs_review=1, updated_at=? WHERE id=?",
                         (f"Dal saldo {provider} al conto", now_iso(), t["id"]))
            after = {"enrichment_id": c["id"], "kind": "from_private"}        # mai il nome della persona
        else:
            name = f"Rimborso da {c['merchant']} (via {provider})"
            if refund:      # proposta: categoria dei rimborsi, da confermare a mano
                conn.execute("UPDATE transactions SET description_clean=?, category_id=?, category_source='llm',"
                             " needs_review=1, updated_at=? WHERE id=?", (name, refund["id"], now_iso(), t["id"]))
            else:
                conn.execute("UPDATE transactions SET description_clean=?, needs_review=1, updated_at=? WHERE id=?",
                             (name, now_iso(), t["id"]))
            after = {"enrichment_id": c["id"], "kind": "refund", "merchant": c["merchant"]}
        audit(conn, "transaction", t["id"], f"enrich_in:{provider}", before, after)
        done += 1
    return done


# ------------------------------------------------------------------ abbinamento assistito (mai da solo)

def _linkable(conn: sqlite3.Connection, tx_id: int) -> tuple[dict, str] | None:
    """Il movimento è un addebito del servizio non ancora abbinato? Ritorna (movimento, servizio)."""
    t = conn.execute("SELECT t.*, a.kind account_kind FROM transactions t JOIN accounts a ON a.id=t.account_id"
                     " WHERE t.id=?", (tx_id,)).fetchone()
    if not t or t["amount_cents"] >= 0 or t["source"] == "system" or t["account_kind"] not in ("bank", "card"):
        return None
    if conn.execute("SELECT 1 FROM enrichments WHERE matched_tx_id=?", (tx_id,)).fetchone():
        return None
    text = " ".join((t["merchant"] or "", t["counterparty"] or "", t["description_raw"] or "")).lower()
    for provider in sorted(set(ENRICH_PROVIDERS.values())):
        if provider.lower() in text:
            return dict(t), provider
    return None


def candidates(conn: sqlite3.Connection, tx_id: int) -> dict:
    """Per il dettaglio di un addebito non abbinato: «suggested» = il pagamento del servizio più vicino (differenza
    fino a 2 €, da 0 a 6 giorni prima); «options» = i pagamenti non abbinati vicini per data, da scegliere a mano.
    Non modifica nulla."""
    out = {"provider": None, "suggested": None, "options": []}
    hit = _linkable(conn, tx_id)
    if not hit:
        return out
    t, provider = hit
    d = date.fromisoformat(t["booking_date"])
    rows = conn.execute(
        "SELECT e.id, e.booking_date, e.amount_cents, e.merchant FROM enrichments e"
        " WHERE e.provider=? AND e.matched_tx_id IS NULL AND e.amount_cents < 0 AND e.merchant IS NOT NULL"
        " AND e.booking_date BETWEEN ? AND ?"
        " AND NOT EXISTS (SELECT 1 FROM enrichment_rejections r WHERE r.enrichment_id=e.id AND r.tx_id=?)",
        (provider, (d - timedelta(days=MANUAL_DAYS_BEFORE)).isoformat(),
         (d + timedelta(days=MANUAL_DAYS_AFTER)).isoformat(), tx_id)).fetchall()
    opts = []
    for e in rows:
        lag = (d - date.fromisoformat(e["booking_date"])).days
        opts.append({"id": e["id"], "merchant": e["merchant"], "amount_cents": e["amount_cents"],
                     "booking_date": e["booking_date"], "diff_cents": abs(e["amount_cents"] - t["amount_cents"]),
                     "days": lag})
    opts.sort(key=lambda o: (o["diff_cents"], abs(o["days"]), o["id"]))
    near = [o for o in opts if o["diff_cents"] <= NEAR_CENTS and 0 <= o["days"] <= MAX_LAG_DAYS]
    out.update(provider=provider, suggested=near[0] if near else None, options=opts[:12])
    return out


def link(conn: sqlite3.Connection, tx_id: int, enrichment_id: int) -> bool:
    """Abbinamento confermato o scelto a mano dall'utente: come quello automatico, anche con importo diverso."""
    hit = _linkable(conn, tx_id)
    e = conn.execute("SELECT * FROM enrichments WHERE id=? AND matched_tx_id IS NULL AND amount_cents < 0"
                     " AND merchant IS NOT NULL", (enrichment_id,)).fetchone()
    if not hit or not e or e["provider"] != hit[1]:
        return False
    cand = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    conn.execute("DELETE FROM enrichment_rejections WHERE enrichment_id=? AND tx_id=?", (enrichment_id, tx_id))
    _apply(conn, e, cand, hit[1], how="manuale")
    return True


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
