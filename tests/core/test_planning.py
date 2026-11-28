"""Budget, ricorrenze, previsione, riepiloghi e report: dati FINTI."""
from datetime import date, timedelta

import pytest

from budget.core.db.connection import transaction
from budget.core.planning import recurring as rec
from budget.core.planning.budgets import BudgetError, budget_messages, budget_status, set_budget
from budget.core.planning.forecast import month_end_forecast
from budget.core.reports.queries import cash_vs_electronic, category_trend, covered_months
from budget.core.reports.summary import build_summary
from budget.core.transactions import insert_tx

TODAY = date(2026, 11, 20)


def cat(conn, slug):
    return conn.execute("SELECT id FROM categories WHERE slug=?", (slug,)).fetchone()[0]


_n = [0]


def tx(conn, d, cents, merchant, slug=None, account=1, kind=None):
    _n[0] += 1
    key = f"t:{_n[0]}"
    return insert_tx(conn, account_id=account, booking_date=d if isinstance(d, str) else d.isoformat(),
                     amount_cents=cents, description_clean=merchant, merchant=merchant, line_key=key, dedup_key=key,
                     kind=kind or ("expense" if cents < 0 else "income"), source="test",
                     category_id=cat(conn, slug) if slug else None, category_source="user" if slug else "none")


# ------------------------------------------------------------------ budget

def test_budget_status_and_alerts(conn):
    bar = cat(conn, "bar-e-ristoranti")
    with transaction(conn):
        set_budget(conn, bar, 10000, "2026-01")
        tx(conn, "2026-11-03", -5000, "Pizzeria Finta", "bar-e-ristoranti/ristoranti")
        tx(conn, "2026-11-05", -3500, "Bar Finto", "bar-e-ristoranti/bar-e-caffe")
        tx(conn, "2026-11-06", 500, "Bar Finto", "bar-e-ristoranti/bar-e-caffe")     # rimborso: riduce la spesa
        tx(conn, "2026-10-05", -9000, "Bar Finto", "bar-e-ristoranti/bar-e-caffe")   # altro mese
    st = budget_status(conn, "2026-11")[0]
    assert (st.spent_cents, st.pct, st.level) == (8000, 80, "warn")
    msgs = budget_messages(conn, "2026-11", "http://x/budget")
    assert len(msgs) == 1 and msgs[0].dedup_key.endswith(":80") and "80%" in msgs[0].title
    with transaction(conn):
        tx(conn, "2026-11-07", -2500, "Bar Finto", "bar-e-ristoranti/bar-e-caffe")
    msgs = budget_messages(conn, "2026-11", "http://x")
    assert msgs[0].dedup_key.endswith(":100") and "superato" in msgs[0].title


def test_budget_validity_and_removal(conn):
    sup = cat(conn, "spesa-alimentare/supermercato")
    with transaction(conn):
        set_budget(conn, sup, 30000, "2026-01")
        set_budget(conn, sup, 40000, "2026-10")
        set_budget(conn, sup, 0, "2026-12")
    assert budget_status(conn, "2026-09")[0].limit_cents == 30000
    assert budget_status(conn, "2026-11")[0].limit_cents == 40000
    assert budget_status(conn, "2026-12") == []
    with pytest.raises(BudgetError):
        set_budget(conn, cat(conn, "entrate/stipendio"), 100, "2026-01")


def test_budget_per_account(conn):
    sup = cat(conn, "spesa-alimentare")
    with transaction(conn):
        set_budget(conn, sup, 10000, "2026-01", account_id=1)
        tx(conn, "2026-11-03", -4000, "Super", "spesa-alimentare/supermercato", account=1)
        tx(conn, "2026-11-03", -9000, "Super", "spesa-alimentare/supermercato", account=2)
    assert budget_status(conn, "2026-11", account_id=1)[0].spent_cents == 4000
    assert budget_status(conn, "2026-11", account_id=2) == []


# ------------------------------------------------------------------ ricorrenze

def _monthly(conn, merchant, cents, months, day=5, slug=None, jitter=False):
    for i, m in enumerate(months):
        d = date(2026, m, day + (i % 2 if jitter else 0))
        tx(conn, d, cents + (i * 7 if jitter else 0), merchant, slug)


def test_detect_monthly_subscription_and_salary(conn):
    with transaction(conn):
        _monthly(conn, "Streaming Finto", -1299, [6, 7, 8, 9, 10, 11], slug="tempo-libero/abbonamenti-digitali")
        _monthly(conn, "Azienda Finta Srl", 180000, [7, 8, 9, 10], day=27, jitter=True)
        _monthly(conn, "Bar Finto", -150, [8, 11])   # troppo poche occorrenze
        for d in (1, 2, 9, 30, 41, 47):              # irregolare
            tx(conn, date(2026, 8, 1) + timedelta(days=d), -2000, "Negozio Irregolare")
    with transaction(conn):
        stats = rec.refresh(conn, TODAY)
    rows = {r["match_value"]: dict(r) for r in conn.execute("SELECT * FROM recurring")}
    assert set(rows) == {"streaming finto", "azienda finta srl"} and stats["new"] == 2
    s = rows["streaming finto"]
    assert s["cadence"] == "monthly" and s["expected_amount_cents"] == -1299 and s["next_due"] == "2026-12-05"
    assert s["category_id"] == cat(conn, "tempo-libero/abbonamenti-digitali")
    assert rows["azienda finta srl"]["direction"] == "in"


def test_paypal_split_by_amount(conn):
    with transaction(conn):
        _monthly(conn, "PayPal", -1099, [7, 8, 9, 10, 11], day=10)
        _monthly(conn, "PayPal", -3342, [8, 9, 10, 11], day=20)
        tx(conn, "2026-09-14", -4500, "PayPal")
        rec.refresh(conn, TODAY)
    amounts = sorted(r["expected_amount_cents"] for r in conn.execute("SELECT * FROM recurring"))
    assert amounts == [-3342, -1099]


def test_ignored_stays_ignored_and_stale_dropped(conn):
    with transaction(conn):
        _monthly(conn, "Palestra Finta", -4000, [3, 4, 5, 6])    # finita a giugno
        _monthly(conn, "Streaming Finto", -1299, [8, 9, 10, 11])
        rec.refresh(conn, TODAY)
    rows = {r["match_value"]: r for r in conn.execute("SELECT * FROM recurring")}
    assert "palestra finta" not in rows
    with transaction(conn):
        rec.set_status(conn, rows["streaming finto"]["id"], "ignored")
        rec.refresh(conn, TODAY)
    assert conn.execute("SELECT status FROM recurring").fetchone()[0] == "ignored"


def test_upcoming_occurrences(conn):
    with transaction(conn):
        _monthly(conn, "Streaming Finto", -1299, [8, 9, 10], day=25)      # novembre: atteso il 25
        _monthly(conn, "Affitto Finto", -60000, [8, 9, 10, 11], day=1)     # novembre già pagato
        rec.refresh(conn, TODAY)
    occ = rec.upcoming(conn, date(2026, 11, 1), date(2026, 11, 30))
    assert [o.name for o in occ] == ["Streaming Finto"] and occ[0].due == date(2026, 11, 25)
    dec = rec.upcoming(conn, date(2026, 12, 1), date(2026, 12, 31))
    assert [(o.name, o.due) for o in dec] == [("Affitto Finto", date(2026, 12, 1)), ("Streaming Finto", date(2026, 12, 25))]


def test_add_months_end_of_month():
    assert rec.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert rec.next_date(date(2026, 2, 28), "monthly", 30, anchor_day=31) == date(2026, 3, 31)


# ------------------------------------------------------------------ previsione

def test_forecast(conn):
    with transaction(conn):
        _monthly(conn, "Streaming Finto", -1300, [7, 8, 9, 10], day=25)
        _monthly(conn, "Azienda Finta", 200000, [7, 8, 9, 10], day=27)
        for d in range(0, 90, 3):    # spese variabili: 10 € ogni 3 giorni
            tx(conn, TODAY - timedelta(days=d), -1000, f"Negozio {d}")
        rec.refresh(conn, TODAY)
    f = month_end_forecast(conn, 1, TODAY)
    assert f.month_end == date(2026, 11, 30) and f.days_left == 10
    assert f.recurring_in_cents == 200000 and f.recurring_out_cents == -1300
    assert 300 <= f.daily_variable_cents <= 400        # ~3,33 €/giorno
    assert f.projected_cents == f.balance_cents + 200000 - 1300 + f.variable_cents
    assert f.bills_cents == 0


def test_forecast_includes_bills_when_table_exists(conn):
    conn.execute("CREATE TABLE bills (id INTEGER PRIMARY KEY, provider TEXT, amount_cents INTEGER, due_date TEXT, status TEXT)")
    conn.execute("INSERT INTO bills(provider, amount_cents, due_date, status) VALUES ('Acqua Finta', 4500, '2026-11-28', 'da_pagare')")
    conn.execute("INSERT INTO bills(provider, amount_cents, due_date, status) VALUES ('Luce Finta', 9000, '2026-12-10', 'da_pagare')")
    f = month_end_forecast(conn, 1, TODAY)
    assert f.bills_cents == -4500 and len(f.bills) == 1
    assert month_end_forecast(conn, 2, TODAY).bills_cents == 0   # contanti: niente bollette


# ------------------------------------------------------------------ report e riepiloghi

def test_category_trend_and_cash_split(conn):
    with transaction(conn):
        tx(conn, "2026-10-03", -3000, "Super", "spesa-alimentare/supermercato")
        tx(conn, "2026-11-03", -5000, "Super", "spesa-alimentare/supermercato")
        tx(conn, "2026-11-04", -1000, "Caffè", "bar-e-ristoranti/bar-e-caffe", account=2)
    ms, rows = category_trend(conn, "2026-11", 3)
    assert ms == ["2026-09", "2026-10", "2026-11"]
    top = rows[0]
    assert top["name"] == "Spesa alimentare" and top["months"]["2026-10"] == 3000 and top["total"] == 8000
    assert top["average"] == 4000 and top["avg_months"] == 2       # media dei mesi con spesa
    split = {r["month"]: r for r in cash_vs_electronic(conn, "2026-11", 2)}
    assert split["2026-11"]["cash"] == 1000 and split["2026-11"]["electronic"] == 5000 and split["2026-11"]["cash_pct"] == 17


def test_weekly_and_monthly_summary(conn):
    with transaction(conn):
        tx(conn, "2026-11-10", -2500, "Super", "spesa-alimentare/supermercato")
        tx(conn, "2026-11-12", 100000, "Azienda", "entrate/stipendio")
        tx(conn, "2026-10-12", -7000, "Ristorante", "bar-e-ristoranti/ristoranti")
    msg, html = build_summary(conn, "weekly", date(2026, 11, 16), "http://127.0.0.1:8766/")
    assert "settimana 09/11 – 15/11/2026" in msg.title and "Uscite: 25,00 €" in msg.body and "Entrate: 1.000,00 €" in msg.body
    assert msg.dedup_key == "summary:weekly:2026-11-09" and "<a href=" in html
    msg, _ = build_summary(conn, "monthly", date(2026, 11, 1), "http://x")
    assert "ott 26" in msg.title and "Uscite: 70,00 €" in msg.body and "Bar e ristoranti" in msg.body


def test_late_occurrence_is_skipped_and_system_rows_ignored(conn):
    with transaction(conn):
        for d in (date(2026, 10, 27), date(2026, 11, 3), date(2026, 11, 10)):     # settimanale, ultima il 10/11
            tx(conn, d, -2200, "Trattoria Finta")
        for d in (date(2026, 10, 1), date(2026, 10, 8), date(2026, 10, 15), date(2026, 10, 22)):
            i = tx(conn, d, -210, "Prelievo ATM")
            conn.execute("UPDATE transactions SET category_source='system' WHERE id=?", (i,))
        rec.refresh(conn, TODAY)
    names = [r["match_value"] for r in conn.execute("SELECT * FROM recurring")]
    assert names == ["trattoria finta"]
    occ = rec.upcoming(conn, date(2026, 11, 1), date(2026, 11, 30), today=TODAY)
    # il 17/11 è in ritardo di 3 giorni (tolleranza settimanale 3): ancora atteso; il 24/11 è futuro
    assert [o.due for o in occ] == [date(2026, 11, 17), date(2026, 11, 24)]
    occ = rec.upcoming(conn, date(2026, 11, 1), date(2026, 11, 30), today=date(2026, 11, 22))
    assert [o.due for o in occ] == [date(2026, 11, 24)]


def test_lumpy_expenses_excluded_from_variable(conn):
    from budget.core.planning.forecast import variable_daily_spend
    with transaction(conn):
        for d in range(0, 30):
            tx(conn, TODAY - timedelta(days=d), -1000, f"Spesa {d}")
        tx(conn, TODAY - timedelta(days=5), -90000, "Saldo carta finto")
    assert variable_daily_spend(conn, 1, TODAY) == 1000


def test_stale_proposals_removed_but_choices_kept(conn):
    with transaction(conn):
        _monthly(conn, "Streaming Finto", -1299, [8, 9, 10, 11])
        _monthly(conn, "Rata Finta", -15000, [8, 9, 10, 11], day=3)
        rec.refresh(conn, TODAY)
        ids = {r["match_value"]: r["id"] for r in conn.execute("SELECT * FROM recurring")}
        rec.set_status(conn, ids["rata finta"], "confirmed")
        conn.execute("DELETE FROM transactions")
        st = rec.refresh(conn, TODAY)
    assert st["removed"] == 1
    assert [r["match_value"] for r in conn.execute("SELECT * FROM recurring")] == ["rata finta"]


def test_matching_transactions_and_note(conn):
    with transaction(conn):
        _monthly(conn, "PayPal", -1099, [8, 9, 10], day=25)
        _monthly(conn, "PayPal", -899, [8, 9, 10, 11], day=12)
        rec.refresh(conn, TODAY)
    r = conn.execute("SELECT * FROM recurring WHERE amount_key_cents=-1099").fetchone()
    txs = rec.matching_transactions(conn, r, TODAY)
    assert [t["booking_date"] for t in txs] == ["2026-08-25", "2026-09-25", "2026-10-25"]   # non i -8,99 €
    assert all(t["amount_cents"] == -1099 for t in txs) and txs[1]["gap_days"] == 31
    assert rec.regularity_note(r, txs).startswith("sempre il giorno 25")


def test_confirmed_generic_paypal_moves_to_real_merchant(conn):
    with transaction(conn):
        _monthly(conn, "PayPal", -1099, [8, 9, 10], day=25)
        rec.refresh(conn, TODAY)
        rid = conn.execute("SELECT id FROM recurring").fetchone()[0]
        rec.set_status(conn, rid, "confirmed")
        conn.execute("UPDATE transactions SET merchant='Streaming Finto AB' WHERE merchant='PayPal'")   # arricchimento
        st = rec.refresh(conn, TODAY)
    rows = conn.execute("SELECT * FROM recurring").fetchall()
    assert st["renamed"] == 1 and len(rows) == 1
    assert (rows[0]["id"], rows[0]["status"], rows[0]["match_value"]) == (rid, "confirmed", "streaming finto ab")



def test_trend_average_only_months_with_spending(conn):
    """Come nelle segnalazioni: dati dal 31 agosto, Casa da settembre, Bollette solo a novembre.
    Media = media dei mesi con spesa; agosto (parziale) e i mesi prima dei dati non contano."""
    from budget.core.reports.queries import coverage
    with transaction(conn):
        tx(conn, "2026-08-31", -23376, "Negozio", None)                                  # primo dato: agosto parziale
        tx(conn, "2026-09-10", -130919, "Affitto", "casa/affitto-mutuo")
        tx(conn, "2026-10-10", -104000, "Affitto", "casa/affitto-mutuo")
        tx(conn, "2026-11-10", -80000, "Affitto", "casa/affitto-mutuo")
        tx(conn, "2026-11-12", -3342, "Luce", "bollette-e-utenze/luce")
        tx(conn, "2026-09-12", -79431, "Negozio", None)
    ms, rows = category_trend(conn, "2026-11", 6)
    cov = coverage(conn, ms, today=date(2026, 11, 28))
    assert cov["covered"] == ["2026-09", "2026-10", "2026-11"] and cov["partial_first"] == "2026-08"
    assert cov["nodata"] == ["2026-06", "2026-07"] and cov["in_progress"] == "2026-11"
    by = {r["name"]: r for r in rows}
    assert by["Casa"]["average"] == 104973 and by["Casa"]["avg_months"] == 3        # (1309,19 + 1040 + 800) / 3
    assert by["Bollette e utenze"]["average"] == 3342 and by["Bollette e utenze"]["avg_months"] == 1
    assert by["Senza categoria"]["average"] == 79431                                 # agosto parziale escluso
    assert by["Casa"]["vs_prev"] == -23                       # 800 rispetto a 1040: -23%
    assert by["Bollette e utenze"]["vs_prev"] is None and by["Bollette e utenze"]["vs_prev_new"]   # ottobre 0 → «nuova»
    ms2, rows2 = category_trend(conn, "2026-09", 3)            # settembre vs agosto parziale: nessun confronto
    assert {r["name"]: r for r in rows2}["Casa"]["vs_prev"] is None and not {r["name"]: r for r in rows2}["Casa"]["vs_prev_new"]
    with transaction(conn):
        tx(conn, "2026-08-02", -500, "Bar", "bar-e-ristoranti/bar-e-caffe")           # ora agosto è coperto
    assert covered_months(conn, ms) == ["2026-08", "2026-09", "2026-10", "2026-11"]
