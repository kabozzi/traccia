import csv
import io

from budget.core.db.connection import transaction
from budget.core.importing.mps_file import parse_file
from budget.core.importing.service import import_statement
from budget.core.reports.export import prepare_tx_rows, to_csv, to_xlsx
from budget.core.reports.queries import TX_COLUMNS, list_transactions, monthly_totals, shift_month, spend_by_category


def _setup(conn, xlsx_bytes):
    with transaction(conn):
        import_statement(conn, parse_file(data=xlsx_bytes, filename="x.xlsx"), "MPS")


def test_monthly_totals_exclude_transfers(conn, xlsx_bytes):
    _setup(conn, xlsx_bytes)
    m = {x.month: x for x in monthly_totals(conn, "2026-03", 3)}
    assert m["2026-03"].income_cents == 153000
    # uscite: 45,20 + 1,50 + 1,50 + 2,10 (commissione) + 10,99 + 20,00 ; il prelievo NO
    assert m["2026-03"].expense_cents == 8129
    assert m["2026-01"].expense_cents == 0


def test_spend_by_category(conn, xlsx_bytes):
    _setup(conn, xlsx_bytes)
    names = {c.name: c.amount_cents for c in spend_by_category(conn, "2026-03")}
    assert names["Spesa alimentare"] == 4520
    assert names["Bar e ristoranti"] == 300


def test_shift_month():
    assert shift_month("2026-01", -1) == "2025-12"
    assert shift_month("2026-12", 1) == "2027-01"


def test_export_csv_and_xlsx(conn, xlsx_bytes):
    _setup(conn, xlsx_bytes)
    rows = prepare_tx_rows(list_transactions(conn, month="2026-03", limit=None))
    data = to_csv(TX_COLUMNS, rows).decode("utf-8-sig")
    parsed = list(csv.reader(io.StringIO(data), delimiter=";"))
    assert parsed[0][0] == "Data" and len(parsed) == len(rows) + 1
    assert any("-45,20" == r[7] for r in parsed[1:])
    assert to_xlsx(TX_COLUMNS, rows)[:2] == b"PK"


def test_csv_formula_injection_neutralized():
    data = to_csv([("x", "X")], [{"x": "=HYPERLINK(\"http://evil\")"}]).decode("utf-8-sig")
    assert "'=HYPERLINK" in data
