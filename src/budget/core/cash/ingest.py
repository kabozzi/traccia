"""Voci in contanti: formato JSON v1 comune a cartella iCloud, dashboard ed endpoint HTTPS.

{
  "v": 1,
  "id": "20261127-083012-4821",          # obbligatorio, univoco (rende l'import idempotente)
  "type": "expense" | "income" | "reconcile",   # predefinito: expense
  "text": "12,50 caffè",                  # testo libero/dettato (in alternativa ad amount+description)
  "amount": "12,50",                      # numero o stringa; per reconcile = contanti nel portafoglio
  "description": "caffè",
  "category": "Bar e caffè",              # facoltativa: nome sottocategoria o "Padre › Figlia"
  "occurred_at": "2026-11-27T08:30:12+01:00",
  "source": "ios-shortcut"
}
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from budget.core.cash.reconcile import Reconciliation, reconcile
from budget.core.cash.text_parser import CashParseError, parse_cash_text
from budget.core.categorize.rules import first_match, load_rules
from budget.core.importing.service import sha256_bytes
from budget.core.money import AmountError, euros_to_cents
from budget.core.transactions import add_review, apply_rule_outcome, get_tx, insert_tx

ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{6,80}$")
REVIEW_ABOVE_CENTS = 50_000     # voci in contanti sopra 500 € vanno comunque confermate
MAX_CENTS = 1_000_000           # oltre 10.000 € è quasi certamente un errore di battitura


class CashEntryError(ValueError):
    pass


@dataclass
class CashEntry:
    id: str
    type: str
    amount_cents: int | None
    description: str | None
    text: str | None
    category: str | None
    occurred_at: datetime
    source: str


@dataclass
class IngestResult:
    status: str                       # imported | duplicate
    entry_id: str
    transaction_id: int | None = None
    reconciliation: Reconciliation | None = None
    needs_review: bool = False
    summary: str = ""


def _parse_dt(value, now: datetime) -> datetime:
    if not value:
        return now
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise CashEntryError(f"occurred_at non valido: {value!r}") from exc
    return dt


def parse_entry(data: bytes | str | dict, now: datetime) -> CashEntry:
    if isinstance(data, (bytes, str)):
        try:
            obj = json.loads(data.decode("utf-8-sig") if isinstance(data, bytes) else data)
        except (ValueError, UnicodeDecodeError) as exc:
            raise CashEntryError("il file non è un JSON valido") from exc
    else:
        obj = data
    if not isinstance(obj, dict):
        raise CashEntryError("il JSON deve essere un oggetto")
    try:
        version = int(float(str(obj.get("v", 1))))   # i Comandi Rapidi possono inviare "1" come testo
    except ValueError:
        version = -1
    if version != 1:
        raise CashEntryError(f"versione non supportata: {obj.get('v')!r}")
    eid = str(obj.get("id") or "").strip()
    if not ID_RE.match(eid):
        raise CashEntryError("campo id mancante o non valido")
    etype = str(obj.get("type") or "expense").strip().lower()
    aliases = {"spesa": "expense", "uscita": "expense", "entrata": "income", "riconcilia": "reconcile"}
    etype = aliases.get(etype, etype)
    if etype not in ("expense", "income", "reconcile"):
        raise CashEntryError(f"type non valido: {etype!r}")
    amount = obj.get("amount")
    cents = None
    if amount not in (None, ""):
        try:
            cents = euros_to_cents(amount) if not isinstance(amount, str) else euros_to_cents(amount.strip())
        except AmountError as exc:
            raise CashEntryError(f"importo non valido: {amount!r}") from exc
    text = (str(obj["text"]).strip() or None) if obj.get("text") is not None else None
    if etype == "reconcile" and cents is None and text:
        try:
            cents = euros_to_cents(re.sub(r"(?i)euro|€", "", text).strip())
        except AmountError as exc:
            raise CashEntryError("importo del portafoglio non valido") from exc
    if cents is None and not text:
        raise CashEntryError("servono text oppure amount")
    desc = (str(obj.get("description") or "").strip() or None)
    cat = (str(obj.get("category") or "").strip() or None)
    if cat and cat.lower() in ("nessuna", "nessuna categoria", "non so", "-"):
        cat = None
    return CashEntry(eid, etype, cents, desc, text, cat, _parse_dt(obj.get("occurred_at"), now),
                     str(obj.get("source") or "sconosciuta")[:40])


def find_category(conn: sqlite3.Connection, name: str) -> int | None:
    """Trova una categoria per nome ("Regali") o percorso ("Acquisti › Regali"). None se ambigua/assente."""
    def norm(t: str) -> str:
        return re.sub(r"\s+", " ", t.replace(">", "›")).strip().casefold()

    n = norm(name)
    rows = conn.execute(
        "SELECT c.id, c.name, p.name AS parent FROM categories c LEFT JOIN categories p ON p.id=c.parent_id"
        " WHERE c.is_active=1 AND c.kind != 'system'").fetchall()
    for key in (lambda r: f"{r['parent']} › {r['name']}" if r["parent"] else r["name"], lambda r: r["name"]):
        hits = [r["id"] for r in rows if norm(key(r)) == n]
        if len(hits) == 1:
            return hits[0]
    return None


def cash_account_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM accounts WHERE kind='cash' AND is_active=1 ORDER BY sort_order, id LIMIT 1").fetchone()
    if not row:
        raise CashEntryError("nessun conto contanti configurato")
    return row["id"]


def ingest_entry(conn: sqlite3.Connection, entry: CashEntry, today: date | None = None) -> IngestResult:
    """Registra una voce in contanti. Il chiamante gestisce la transazione (e il dry-run)."""
    account_id = cash_account_id(conn)
    local_dt = entry.occurred_at
    today = today or local_dt.date()

    if entry.type == "reconcile":
        line_key = f"cash:{entry.id}"
        if conn.execute("SELECT 1 FROM reconciliations WHERE source=?", (line_key,)).fetchone():
            return IngestResult("duplicate", entry.id)
        if entry.amount_cents is None or entry.amount_cents < 0:
            raise CashEntryError("per la riconciliazione serve l'importo nel portafoglio (≥ 0)")
        rec = reconcile(conn, account_id, entry.amount_cents, local_dt, line_key)
        return IngestResult("imported", entry.id, rec.adjustment_tx_id, rec, summary=rec.summary())

    line_key = f"cash:{entry.id}"
    if conn.execute("SELECT 1 FROM transactions WHERE account_id=? AND line_key=?", (account_id, line_key)).fetchone():
        return IngestResult("duplicate", entry.id)

    on_date = local_dt.date()
    desc = entry.description
    if entry.text:
        try:
            parsed = parse_cash_text(entry.text, on_date)
        except CashParseError as exc:
            if entry.amount_cents is None:
                raise CashEntryError(str(exc)) from exc
            parsed = None
        if parsed:
            on_date = parsed.on_date
            desc = desc or parsed.description
            cents = abs(entry.amount_cents) if entry.amount_cents is not None else abs(parsed.amount_cents)
            positive = parsed.amount_cents > 0
        else:
            cents, positive = abs(entry.amount_cents), False
            desc = desc or entry.text
    else:
        cents, positive = abs(entry.amount_cents or 0), False
    if entry.type == "income":
        positive = True
    if entry.amount_cents is not None and entry.amount_cents < 0:
        positive = False
    if not cents:
        raise CashEntryError("importo pari a zero")
    if cents > MAX_CENTS:
        raise CashEntryError("importo troppo alto per una voce in contanti (oltre 10.000 €)")
    if on_date > today:
        raise CashEntryError("la data è nel futuro")
    amount = cents if positive else -cents
    desc = (desc or ("Entrata in contanti" if positive else "Spesa in contanti")).strip()[:120]

    tx_id = insert_tx(
        conn, account_id=account_id, booking_date=on_date.isoformat(), value_date=on_date.isoformat(),
        operation_at=local_dt.strftime("%Y-%m-%dT%H:%M") if on_date == local_dt.date() else None,
        amount_cents=amount, description_raw=entry.text or desc, description_clean=desc, merchant=desc.lower(),
        line_key=line_key, dedup_key=line_key, kind="income" if positive else "expense",
        source=f"cash_{entry.source}"[:40] if entry.source else "cash",
    )

    cat_id = find_category(conn, entry.category) if entry.category else None
    if cat_id:
        conn.execute("UPDATE transactions SET category_id=?, category_source='user', needs_review=0 WHERE id=?",
                     (cat_id, tx_id))
    else:
        from budget.core.categorize.engine import categorize_tx
        categorize_tx(conn, tx_id)
        if entry.category:
            add_review(conn, "tx_category", tx_id, f"Categoria «{entry.category}» non trovata")
            conn.execute("UPDATE transactions SET needs_review=1 WHERE id=?", (tx_id,))
    if cents > REVIEW_ABOVE_CENTS:
        conn.execute("UPDATE transactions SET needs_review=1 WHERE id=?", (tx_id,))
        add_review(conn, "tx_category", tx_id, "Importo in contanti elevato: confermalo")
    tx = get_tx(conn, tx_id)
    return IngestResult("imported", entry.id, tx_id, needs_review=bool(tx["needs_review"]),
                        summary=f"{desc} {amount / 100:+.2f} €".replace(".", ","))


@dataclass
class InboxOutcome:
    name: str
    ok: bool
    result: IngestResult | None = None
    error: str | None = None


def process_inbox_item(conn: sqlite3.Connection, name: str, data: bytes, source: str, now: datetime) -> InboxOutcome:
    """Analizza e registra un file dell'inbox. Registra anche l'esito in inbox_files."""
    sha = sha256_bytes(data)
    try:
        if len(data) > 64 * 1024:
            raise CashEntryError("file troppo grande")
        entry = parse_entry(data, now)
        res = ingest_entry(conn, entry, today=now.date())
    except (CashEntryError, sqlite3.IntegrityError) as exc:
        conn.execute("INSERT INTO inbox_files(entry_id, filename, sha256, source, status, error)"
                     " VALUES (NULL,?,?,?,'error',?)", (name[:200], sha, source, str(exc)[:300]))
        return InboxOutcome(name, False, error=str(exc))
    conn.execute(
        "INSERT INTO inbox_files(entry_id, filename, sha256, source, status, transaction_id, reconciliation_id)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(entry_id) DO NOTHING",
        (res.entry_id if res.status == "imported" else None, name[:200], sha, source, res.status,
         res.transaction_id, res.reconciliation.id if res.reconciliation else None),
    )
    return InboxOutcome(name, True, res)
