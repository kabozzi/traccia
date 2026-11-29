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


def test_search_words_any_order_accents_notes_causale(conn):
    from budget.core.db.connection import transaction
    from budget.core.reports.queries import list_transactions
    from budget.core.transactions import insert_tx
    with transaction(conn):
        a = insert_tx(conn, account_id=1, booking_date="2026-11-10", amount_cents=-350, description_clean="Caffè Centrale",
                      description_raw="Pag.pos Esercente : Caffè Centrale Loc.Milano", merchant="Caffè Centrale",
                      bank_category="Pagam. Mastercard/Maestro", location="Milano", line_key="s1", dedup_key="s1",
                      kind="expense", source="test")
        insert_tx(conn, account_id=1, booking_date="2026-11-11", amount_cents=-4549, description_clean="Mps",
                  description_raw="ADDEBITO SDD ESTRATTO CONTO DEL 20261031", bank_category="Addebito Carta Monte dei Paschi",
                  line_key="s2", dedup_key="s2", kind="expense", source="test")
        conn.execute("UPDATE transactions SET note='regalo per Anna' WHERE id=?", (a,))
    ids = lambda q: {r["description_clean"] for r in list_transactions(conn, q=q)}
    assert ids("caffe") == {"Caffè Centrale"}                    # senza accenti
    assert ids("milano centrale") == {"Caffè Centrale"}          # più parole, in qualunque ordine
    assert ids("regalo") == {"Caffè Centrale"}                   # nota
    assert ids("addebito carta") == {"Mps"}                      # causale
    assert ids("estratto") == {"Mps"}                            # descrizione completa della banca
    assert ids("caffe estratto") == set()                        # tutte le parole devono esserci
    assert ids("100%") == set()                                  # caratteri speciali: nessun errore
