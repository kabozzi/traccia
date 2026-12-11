"""Import di un estratto conto: deduplica, pulizia, regole, saldi."""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field

from budget.core.banking.matching import find_api_twin
from budget.core.categorize.rules import first_match, load_rules
from budget.core.cleaning.mps import apply_aliases, clean
from budget.core.db.connection import now_iso
from budget.core.importing.dedup import KeyGenerator
from budget.core.importing.mps_file import ParsedStatement
from budget.core.masking import iban_hash, mask_iban, mask_sensitive_text
from budget.core.categorize.engine import categorize_tx
from budget.core.transactions import apply_rule_outcome, get_tx, insert_tx


class ImportError_(ValueError):
    pass


@dataclass
class ImportReport:
    batch_id: int | None = None
    rows_total: int = 0
    rows_new: int = 0
    rows_duplicate: int = 0
    rows_error: int = 0
    transfers: int = 0
    to_review: int = 0
    already_imported_file: bool = False
    period_from: str | None = None
    period_to: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    new_tx_ids: list[int] = field(default_factory=list)
    balance_booked_cents: int | None = None
    duplicate_lines: list[dict] = field(default_factory=list)   # per l'anteprima (data, importo, descrizione)


PREVIEW_MAX = 500


def _note_dup(rep: ImportReport, ln, why: str) -> None:
    if len(rep.duplicate_lines) < PREVIEW_MAX:
        rep.duplicate_lines.append({"booking_date": ln.booking_date.isoformat(), "amount_cents": ln.amount_cents,
                                    "description": clean(ln.bank_category, ln.description).description_clean
                                    or mask_sensitive_text(ln.description)[:80], "why": why})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_account(conn: sqlite3.Connection, account: sqlite3.Row, st: ParsedStatement) -> None:
    if not st.iban:
        return
    h = iban_hash(st.iban)
    if account["iban_hash"] and account["iban_hash"] != h:
        raise ImportError_(
            f"Il file è del conto {mask_iban(st.iban)}, ma il conto '{account['name']}' "
            f"è {account['iban_masked']}. Import annullato."
        )
    if not account["iban_hash"]:
        number = st.account_number
        number_masked = f"****{number.replace(' ', '')[-4:]}" if number else None
        conn.execute("UPDATE accounts SET iban_hash=?, iban_masked=?, number_masked=?, updated_at=? WHERE id=?",
                     (h, mask_iban(st.iban), number_masked, now_iso(), account["id"]))


def recompute_opening_balance(conn: sqlite3.Connection, account_id: int) -> None:
    """Allinea il saldo di apertura all'ultimo saldo contabile comunicato dalla banca."""
    bal = conn.execute(
        "SELECT as_of, amount_cents FROM balances WHERE account_id=? AND balance_type='booked'"
        " ORDER BY as_of DESC, id DESC LIMIT 1", (account_id,),
    ).fetchone()
    if not bal:
        return
    total = conn.execute(
        "SELECT COALESCE(SUM(amount_cents),0) s, MIN(booking_date) d FROM transactions"
        " WHERE account_id=? AND booking_date <= ?", (account_id, bal["as_of"]),
    ).fetchone()
    conn.execute(
        "UPDATE accounts SET opening_balance_cents=?, opening_date=?, updated_at=? WHERE id=?",
        (bal["amount_cents"] - total["s"], total["d"], now_iso(), account_id),
    )


def import_statement(conn: sqlite3.Connection, st: ParsedStatement, account_name: str,
                     filename: str = "", file_sha256: str | None = None) -> ImportReport:
    account = conn.execute("SELECT * FROM accounts WHERE name = ?", (account_name,)).fetchone()
    if not account:
        raise ImportError_(f"conto '{account_name}' inesistente")
    if account["kind"] != "bank":
        raise ImportError_(f"il conto '{account_name}' non è un conto bancario")
    _check_account(conn, account, st)

    rep = ImportReport(rows_total=len(st.lines) + len(st.errors), rows_error=len(st.errors),
                       errors=list(st.errors), warnings=list(st.warnings))
    pf, pt = st.period
    rep.period_from, rep.period_to = (pf.isoformat() if pf else None), (pt.isoformat() if pt else None)
    if file_sha256 and conn.execute(
        "SELECT 1 FROM import_batches WHERE file_sha256=? AND account_id=? AND finished_at IS NOT NULL",
        (file_sha256, account["id"]),
    ).fetchone():
        rep.already_imported_file = True

    cur = conn.execute(
        "INSERT INTO import_batches(source, account_id, filename, file_sha256, rows_total, period_from, period_to)"
        " VALUES (?,?,?,?,?,?,?)",
        (st.format, account["id"], filename, file_sha256, rep.rows_total, rep.period_from, rep.period_to),
    )
    rep.batch_id = cur.lastrowid
    rules = load_rules(conn)
    keys = KeyGenerator()

    for ln in st.lines:
        line_key = keys.key(ln.booking_date, ln.amount_cents, ln.description)
        if conn.execute("SELECT 1 FROM transactions WHERE account_id=? AND (line_key=? OR alt_key=?)",
                        (account["id"], line_key, line_key)).fetchone():
            rep.rows_duplicate += 1
            _note_dup(rep, ln, "già importato")
            continue
        twin = find_api_twin(conn, account["id"], ln.booking_date, ln.amount_cents)
        if twin:  # già arrivato dalla banca via API: collega e non duplicare
            conn.execute("UPDATE transactions SET alt_key=? WHERE account_id=? AND line_key=?",
                         (line_key, account["id"], twin))
            rep.rows_duplicate += 1
            _note_dup(rep, ln, "già arrivato dalla banca")
            continue
        c = apply_aliases(conn, clean(ln.bank_category, ln.description))
        tx_id = insert_tx(
            conn,
            account_id=account["id"], booking_date=ln.booking_date.isoformat(),
            value_date=ln.value_date.isoformat() if ln.value_date else None,
            operation_at=c.operation_at, amount_cents=ln.amount_cents,
            bank_category=ln.bank_category, description_raw=mask_sensitive_text(ln.description),
            description_clean=c.description_clean, merchant=c.merchant, counterparty=c.counterparty,
            location=c.location, line_key=line_key, dedup_key=line_key,
            kind="expense" if ln.amount_cents < 0 else "income",
            source=st.format, import_batch_id=rep.batch_id,
        )
        categorize_tx(conn, tx_id, rules, withdrawn_cents=c.atm_withdrawn_cents)
        tx = get_tx(conn, tx_id)
        rep.rows_new += 1
        rep.new_tx_ids.append(tx_id)
        rep.transfers += tx["kind"] == "transfer"
        rep.to_review += tx["needs_review"]

    if st.as_of:
        for btype, value in (("booked", st.balance_booked_cents), ("available", st.balance_available_cents)):
            if value is not None:
                conn.execute(
                    "INSERT INTO balances(account_id, as_of, amount_cents, balance_type, source, import_batch_id)"
                    " VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, as_of, balance_type, source)"
                    " DO UPDATE SET amount_cents=excluded.amount_cents, import_batch_id=excluded.import_batch_id",
                    (account["id"], st.as_of.isoformat(), value, btype, st.format, rep.batch_id),
                )
        rep.balance_booked_cents = st.balance_booked_cents
    recompute_opening_balance(conn, account["id"])
    from budget.core.own_transfers import pair_own_transfers
    pair_own_transfers(conn)   # giroconti tra conti propri: uscita da un conto, entrata sull'altro

    conn.execute(
        "UPDATE import_batches SET rows_new=?, rows_duplicate=?, rows_error=?, notes=?, finished_at=? WHERE id=?",
        (rep.rows_new, rep.rows_duplicate, rep.rows_error, "; ".join(rep.warnings) or None, now_iso(), rep.batch_id),
    )
    return rep
