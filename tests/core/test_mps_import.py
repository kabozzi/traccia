import pytest

from budget.core.accounts import balances
from budget.core.db.connection import transaction
from budget.core.importing.mps_file import ParseError, parse_csv, parse_file
from budget.core.importing.service import ImportError_, import_statement
from tests.conftest import FAKE_IBAN, OTHER_IBAN, atm, build_mps_xlsx, pos


def _import(conn, data, dry_run=False):
    st = parse_file(data=data, filename="movimenti.xlsx")
    with transaction(conn, dry_run=dry_run):
        return import_statement(conn, st, "MPS", "movimenti.xlsx", "sha-test")


def test_parse_header_and_lines(xlsx_bytes):
    st = parse_file(data=xlsx_bytes, filename="x.xlsx")
    assert st.iban == FAKE_IBAN
    assert len(st.lines) == 8 and not st.errors and not st.warnings
    assert st.balance_initial_cents == 100000
    assert st.as_of.isoformat() == "2026-03-31"


def test_parse_rejects_unknown_file():
    with pytest.raises(ParseError):
        parse_file(data=b"ciao", filename="x.pdf")


def test_import_and_dedup(conn, xlsx_bytes):
    rep = _import(conn, xlsx_bytes)
    # 8 righe -> 9 movimenti MPS (prelievo diviso in prelievo + commissione) + 1 riga Contanti
    assert rep.rows_new == 8 and rep.rows_duplicate == 0
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE account_id=1").fetchone()[0] == 9
    rep2 = _import(conn, xlsx_bytes)
    assert rep2.rows_new == 0 and rep2.rows_duplicate == 8 and rep2.already_imported_file


def test_identical_lines_same_day_are_kept(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    n = conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant='Bar Del Corso Finto'").fetchone()[0]
    assert n == 2


def test_overlapping_export_imports_only_new(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    from tests.conftest import DEFAULT_LINES
    newer = DEFAULT_LINES[3:] + [pos("2026-04-02", "Farmacia Finta", -8.00)]
    rep = _import(conn, build_mps_xlsx(newer, initial=1000.0, as_of="03/04/26"))
    assert rep.rows_new == 1 and rep.rows_duplicate == len(newer) - 1


def test_dry_run_writes_nothing(conn, xlsx_bytes):
    rep = _import(conn, xlsx_bytes, dry_run=True)
    assert rep.rows_new == 8
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0


def test_atm_is_transfer_with_fee(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    rows = conn.execute(
        "SELECT a.name, t.amount_cents, t.kind, c.slug FROM transactions t JOIN accounts a ON a.id=t.account_id"
        " JOIN categories c ON c.id=t.category_id WHERE t.line_key IN"
        " (SELECT line_key FROM transactions WHERE merchant='Prelievo ATM' AND account_id=1)"
        " OR t.account_id=2 ORDER BY t.amount_cents").fetchall()
    got = {(r["name"], r["amount_cents"], r["kind"], r["slug"]) for r in rows}
    assert ("MPS", -5000, "transfer", "prelievo-contanti") in got
    assert ("MPS", -210, "expense", "finanza/commissioni-bancarie") in got
    assert ("Contanti", 5000, "transfer", "prelievo-contanti") in got


def test_balances_match_bank(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    b = {x.name: x for x in balances(conn)}
    assert b["MPS"].balance_cents == b["MPS"].bank_balance_cents
    assert b["Contanti"].balance_cents == 5000


def test_rules_and_review(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    slug = lambda m: conn.execute(  # noqa: E731
        "SELECT c.slug FROM transactions t JOIN categories c ON c.id=t.category_id WHERE t.merchant=? LIMIT 1",
        (m,)).fetchone()["slug"]
    assert slug("Supermercato Esselunga Finto") == "spesa-alimentare/supermercato"
    assert slug("Bar Del Corso Finto") == "bar-e-ristoranti/bar-e-caffe"
    assert slug("Negozio Sconosciuto Xyz") == "da-categorizzare"
    stip = conn.execute("SELECT c.slug FROM transactions t JOIN categories c ON c.id=t.category_id"
                        " WHERE t.bank_category LIKE 'Accredito Emolumenti%'").fetchone()
    assert stip["slug"] == "entrate/stipendio"
    open_items = conn.execute("SELECT COUNT(*) FROM review_queue WHERE resolved_at IS NULL").fetchone()[0]
    assert open_items >= 1


def test_paypal_alias(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    assert conn.execute("SELECT 1 FROM transactions WHERE merchant='PayPal'").fetchone()


def test_no_full_iban_or_card_stored(conn):
    from tests.conftest import DEFAULT_LINES
    giro = ("2026-03-15", "2026-03-15", "Giroconto",
            f"Giroconto. Bon. Ist. A1 A Favore Persona Finta Iban {OTHER_IBAN} Comm. Bon 0,00 Caus: 048 Giroconto",
            -100.0)
    _import(conn, build_mps_xlsx(DEFAULT_LINES + [giro]))
    dump = "\n".join(str(tuple(r)) for r in conn.execute("SELECT * FROM transactions"))
    dump += "\n".join(str(tuple(r)) for r in conn.execute("SELECT * FROM accounts"))
    assert FAKE_IBAN not in dump and OTHER_IBAN not in dump.upper()
    assert "12345678" not in dump
    assert conn.execute("SELECT iban_masked FROM accounts WHERE name='MPS'").fetchone()[0] == "IT** **** 3456"


def test_wrong_account_file_rejected(conn, xlsx_bytes):
    _import(conn, xlsx_bytes)
    with pytest.raises(ImportError_):
        _import(conn, build_mps_xlsx(iban=OTHER_IBAN))


def test_incomplete_file_warning():
    st = parse_file(data=build_mps_xlsx(booked=9999.0), filename="x.xlsx")
    assert st.warnings


def test_csv_same_columns():
    csv_text = (
        "IBAN;;;IT60X0542811101000000123456\n"
        "DATA CONT.;DATA VAL.;CAUSALE;DESCRIZIONE;;IMPORTO(€)\n"
        "02/03/2026;02/03/2026;Pagam. Mastercard/Maestro;Esercente : Bar Finto Imp.in Div.orig -1.50;;-1,50\n"
    )
    st = parse_csv(csv_text.encode())
    assert len(st.lines) == 1 and st.lines[0].amount_cents == -150


def test_atm_without_fee(conn):
    _import(conn, build_mps_xlsx([atm("2026-03-05", 100.0, 0.0)]))
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE account_id=1").fetchone()[0] == 1


def test_wrong_declared_dimension_is_ignored():
    """Gli export MPS dichiarano un <dimension> più piccolo del reale: non deve troncare le righe."""
    import io
    import re
    import zipfile
    from tests.conftest import DEFAULT_LINES
    data = build_mps_xlsx()
    src, out = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for item in src.infolist():
            content = src.read(item.filename)
            if item.filename.startswith("xl/worksheets/sheet"):
                content = re.sub(rb'<dimension ref="[^"]+"', b'<dimension ref="A1:G22"', content)
            z.writestr(item, content)
    st = parse_file(data=out.getvalue(), filename="x.xlsx")
    assert len(st.lines) == len(DEFAULT_LINES)


def test_giroconto_out_is_expense(conn):
    giro = ("2026-03-15", "2026-03-15", "Giroconto",
            f"Giroconto. Bon. Ist. A1 A Favore Persona Finta Iban {OTHER_IBAN} Comm. Bon 0,00 Caus: 048 Giroconto",
            -100.0)
    _import(conn, build_mps_xlsx([giro]))
    row = conn.execute("SELECT t.kind, c.slug FROM transactions t JOIN categories c ON c.id=t.category_id").fetchone()
    assert row["kind"] == "expense" and row["slug"] == "casa/conto-cointestato"
