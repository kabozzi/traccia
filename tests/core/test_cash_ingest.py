import json
from datetime import datetime, timezone, timedelta

import pytest

from budget.core.accounts import balances
from budget.core.cash.ingest import CashEntryError, ingest_entry, parse_entry, process_inbox_item
from budget.core.db.connection import transaction
from budget.core.reports.queries import monthly_totals

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 11, 27, 9, 30, tzinfo=TZ)


def entry(**kw):
    base = {"v": 1, "id": "test-0001-abcd", "type": "expense", "text": "12,50 caffè",
            "occurred_at": NOW.isoformat(), "source": "test"}
    base.update(kw)
    return base


def ingest(conn, **kw):
    with transaction(conn):
        return ingest_entry(conn, parse_entry(entry(**kw), NOW), today=NOW.date())


def cash(conn):
    return {b.name: b for b in balances(conn)}["Contanti"].balance_cents


def slug_of(conn, tx_id):
    return conn.execute("SELECT c.slug FROM transactions t JOIN categories c ON c.id=t.category_id WHERE t.id=?",
                        (tx_id,)).fetchone()[0]


def test_expense_with_rule(conn):
    r = ingest(conn)
    assert r.status == "imported" and not r.needs_review
    assert slug_of(conn, r.transaction_id) == "bar-e-ristoranti/bar-e-caffe"
    assert cash(conn) == -1250


def test_idempotent(conn):
    ingest(conn)
    assert ingest(conn).status == "duplicate"
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1


def test_explicit_category_wins(conn):
    r = ingest(conn, text="5 regalino", category="Acquisti › Regali")
    assert slug_of(conn, r.transaction_id) == "acquisti/regali" and not r.needs_review
    r2 = ingest(conn, id="test-0002-abcd", text="5 boh", category="Regali")
    assert slug_of(conn, r2.transaction_id) == "acquisti/regali"


def test_unknown_goes_to_review(conn):
    r = ingest(conn, text="7 cosa strana")
    assert r.needs_review and slug_of(conn, r.transaction_id) == "da-categorizzare"
    r2 = ingest(conn, id="test-0003-abcd", text="7 altra cosa", category="Categoria Inesistente")
    assert r2.needs_review


def test_income_and_amount_field(conn):
    r = ingest(conn, text=None, amount=20, description="mancia", type="income")
    assert conn.execute("SELECT amount_cents FROM transactions WHERE id=?", (r.transaction_id,)).fetchone()[0] == 2000


def test_yesterday_from_text(conn):
    r = ingest(conn, text="40 benzina ieri")
    assert conn.execute("SELECT booking_date FROM transactions WHERE id=?", (r.transaction_id,)).fetchone()[0] == "2026-11-26"


def test_large_amount_needs_review_and_limits(conn):
    assert ingest(conn, text="600 divano usato").needs_review
    with pytest.raises(CashEntryError):
        ingest(conn, id="test-big-0001", text="20000 auto")


@pytest.mark.parametrize("bad", [
    b"non json", json.dumps({"v": 2, "id": "abcdefgh"}).encode(), json.dumps({"v": 1}).encode(),
    json.dumps({"v": 1, "id": "abcdefgh", "type": "boh", "text": "1 x"}).encode(),
    json.dumps({"v": 1, "id": "abcdefgh"}).encode(),
])
def test_invalid_entries(bad):
    with pytest.raises(CashEntryError):
        parse_entry(bad, NOW)


def test_reconcile_untracked_and_surplus(conn):
    ingest(conn, text="+100 prelievo finto")       # saldo previsto 100
    ingest(conn, id="test-0005-abcd", text="10 caffè")   # 90
    with transaction(conn):
        r = ingest_entry(conn, parse_entry(entry(id="rec-0001-abcd", type="reconcile", text=None, amount="70"), NOW))
    assert r.reconciliation.diff_cents == -2000 and cash(conn) == 7000
    assert slug_of(conn, r.transaction_id) == "contanti-non-tracciati"
    with transaction(conn):
        r2 = ingest_entry(conn, parse_entry(entry(id="rec-0002-abcd", type="reconcile", text="95", amount=None), NOW))
    assert r2.reconciliation.diff_cents == 2500 and slug_of(conn, r2.transaction_id) == "rettifica"
    # la rettifica positiva non conta come entrata; i non tracciati contano come uscita
    m = {x.month: x for x in monthly_totals(conn, "2026-11", 1)}["2026-11"]
    assert m.income_cents == 10000 and m.expense_cents == 1000 + 2000


def test_reconcile_matches_no_adjustment(conn):
    ingest(conn, text="+30 x")
    with transaction(conn):
        r = ingest_entry(conn, parse_entry(entry(id="rec-0003-abcd", type="reconcile", text=None, amount=30), NOW))
    assert r.reconciliation.diff_cents == 0 and r.transaction_id is None


def test_process_inbox_item_records(conn):
    with transaction(conn):
        ok = process_inbox_item(conn, "a.json", json.dumps(entry()).encode(), "test", NOW)
        bad = process_inbox_item(conn, "b.json", b"{", "test", NOW)
    assert ok.ok and not bad.ok
    rows = {r["filename"]: r["status"] for r in conn.execute("SELECT * FROM inbox_files")}
    assert rows == {"a.json": "imported", "b.json": "error"}


def test_dry_run(conn):
    with transaction(conn, dry_run=True):
        ingest_entry(conn, parse_entry(entry(), NOW))
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_version_as_text_from_shortcuts():
    assert parse_entry(entry(v="1"), NOW).id == "test-0001-abcd"
    assert parse_entry(entry(v=1.0), NOW).id == "test-0001-abcd"
