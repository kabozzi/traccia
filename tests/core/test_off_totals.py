"""Categorie «fuori dai totali» (partite di giro): non contano nei totali, contano nel saldo. Dati FINTI."""
from datetime import date, timedelta

import pytest

from budget.core import accounts as acc
from budget.core import off_totals
from budget.core.categorize import ai, engine
from budget.core.categorize.learner import propose_rule
from budget.core.db.connection import transaction
from budget.core.planning import recurring as rec
from budget.core.planning.budgets import BudgetError, budget_status, set_budget
from budget.core.planning.forecast import month_end_forecast, variable_daily_spend
from budget.core.reports import queries as q
from budget.core.reports import stats
from budget.core.reports.summary import build_summary
from budget.core.transactions import get_tx, reapply_rules, set_category
from tests.core.test_planning import cat, tx

TODAY = date(2026, 11, 20)
PAY, QUOTE = "rappresentante-di-classe/pagamenti-per-la-classe", "rappresentante-di-classe/quote-dai-genitori"


def test_migration_creates_the_category_without_ai_hint(conn):
    p = conn.execute("SELECT * FROM categories WHERE slug='rappresentante-di-classe'").fetchone()
    assert p["off_totals"] == 1 and p["ai_hint"] is None and p["parent_id"] is None
    kids = conn.execute("SELECT name, off_totals, ai_hint FROM categories WHERE parent_id=? ORDER BY sort_order", (p["id"],)).fetchall()
    assert [(k["name"], k["off_totals"], k["ai_hint"]) for k in kids] == [
        ("Pagamenti per la classe", 1, None), ("Quote dai genitori", 1, None)]
    # nessun'altra categoria è fuori dai totali
    assert off_totals.off_totals_ids(conn) == {p["id"], cat(conn, PAY), cat(conn, QUOTE)}
    # una sottocategoria aggiunta dopo dall'app segue la categoria anche senza il segno
    conn.execute("INSERT INTO categories(parent_id, name, kind, slug) VALUES (?, 'Gita finta', 'expense', 'x/gita')", (p["id"],))
    assert cat(conn, "x/gita") in off_totals.off_totals_ids(conn)


def test_not_counted_in_totals_reports_and_stats_but_counted_in_balance(conn):
    with transaction(conn):
        tx(conn, "2026-11-03", -5000, "Super Finto", "spesa-alimentare/supermercato")
        tx(conn, "2026-11-12", 100000, "Azienda Finta", "entrate/stipendio")
        tx(conn, "2026-11-08", -1000, "Senza Categoria Finto")                    # senza categoria: deve contare
        before_bal = acc.balances(conn)[0].balance_cents
        for _ in range(4):
            tx(conn, "2026-11-10", -26300, "Pagamento Finto", PAY)
        tx(conn, "2026-11-11", 40000, "Genitore Finto", QUOTE)
    m = q.monthly_totals(conn, "2026-11", 1)[0]
    assert (m.income_cents, m.expense_cents) == (100000, 6000)
    assert (q.monthly_totals(conn, "2026-11", 1, account_id=1)[0].expense_cents) == 6000
    names = {c.name: c.amount_cents for c in q.spend_by_category(conn, "2026-11")}
    assert "Rappresentante di classe" not in names and sum(names.values()) == 6000
    _, trend = q.category_trend(conn, "2026-11", 3)
    assert all(r["name"] != "Rappresentante di classe" for r in trend)
    assert q.cash_vs_electronic(conn, "2026-11", 1)[0]["total"] == 6000
    assert not set(q.category_color_slots(conn, "2026-11")) & off_totals.off_totals_ids(conn)
    # elenco Movimenti: restano visibili, con il segno; i filtri entrate/uscite seguono i totali
    rows = q.list_transactions(conn, month="2026-11")
    assert len(rows) == 8 and sum(r["off_totals"] for r in rows) == 5
    assert q.count_transactions(conn, month="2026-11", direction="out") == (2, -6000)
    assert q.count_transactions(conn, month="2026-11", direction="in") == (1, 100000)
    assert q.count_transactions(conn, month="2026-11")[0] == 8
    # Statistiche
    d = stats.compute(conn, ["2026-10", "2026-11"])
    assert (d["expense_total_cents"], d["income_total_cents"], d["expense_count"]) == (6000, 100000, 2)
    assert all(s["parent"] != "Rappresentante di classe" for s in d["by_subcategory"])
    assert stats.transactions(conn, ["2026-11"])[1] == 3
    # riepilogo via email
    msg, _ = build_summary(conn, "monthly", date(2026, 12, 1), "http://x")
    assert "Uscite: 60,00 €" in msg.body and "Entrate: 1.000,00 €" in msg.body and "Rappresentante" not in msg.body
    # saldo: i soldi si sono mossi davvero
    assert acc.balances(conn)[0].balance_cents == before_bal - 4 * 26300 + 40000


def test_budget_forecast_and_recurring_ignore_them(conn):
    with transaction(conn):
        with pytest.raises(BudgetError):
            set_budget(conn, cat(conn, "rappresentante-di-classe"), 10000, "2026-01")
        # un budget rimasto da prima (o messo a mano nel DB) non segna mai spesa né avvisi
        conn.execute("INSERT INTO budgets(category_id, account_id, valid_from, amount_cents) VALUES (?, 0, '2026-01', 10000)",
                     (cat(conn, "rappresentante-di-classe"),))
        tx(conn, "2026-11-10", -26300, "Pagamento Finto", PAY)
        for d in range(0, 90, 3):
            tx(conn, TODAY - timedelta(days=d), -1000, f"Negozio {d}")
        base = variable_daily_spend(conn, 1, TODAY)
        for d in range(0, 90, 3):     # piccole spese per la classe: non devono alzare la media giornaliera
            tx(conn, TODAY - timedelta(days=d), -2000, f"Cartoleria Finta {d}", PAY)
        for month in (7, 8, 9, 10):   # stesso importo ogni mese: sembrerebbe una ricorrenza
            tx(conn, date(2026, month, 15), -3000, "Scuola Finta", PAY)
            tx(conn, date(2026, month, 16), 3000, "Genitori Finti", QUOTE)
        rec.refresh(conn, TODAY)
    assert [b.spent_cents for b in budget_status(conn, "2026-11")] == [0]
    assert variable_daily_spend(conn, 1, TODAY) == base
    assert not [c for c in rec.detect(conn, TODAY) if c.match_value in ("scuola finta", "genitori finti")]
    f = month_end_forecast(conn, 1, TODAY)
    assert f.recurring_in_cents == 0 and f.recurring_out_cents == 0
    assert f.balance_cents == acc.balances(conn)[0].shown_cents      # la previsione parte dal saldo vero


def test_summary_income_expense_difference(conn):
    with transaction(conn):
        for _ in range(4):
            tx(conn, "2026-12-01", -26300, "Pagamento Finto", PAY)
        tx(conn, "2026-12-02", 50000, "Genitore Uno Finto", QUOTE)
        tx(conn, "2026-12-03", 45000, "Genitore Due Finto", QUOTE)
        tx(conn, "2026-11-27", -5290, "Pagamento Finto", PAY)            # fuori dal periodo
        tx(conn, "2026-12-04", -900, "Altro Finto", "rappresentante-di-classe")   # direttamente sulla categoria
        tx(conn, "2026-12-05", -700, "Sul conto 2", PAY, account=2)
    s = off_totals.summary(conn, "2026-12-01", "2027-01-01")
    assert len(s) == 1 and s[0]["name"] == "Rappresentante di classe"
    assert (s[0]["income_cents"], s[0]["expense_cents"], s[0]["diff_cents"], s[0]["count"]) == (95000, 106800, -11800, 8)
    by = {x["name"]: x for x in s[0]["subcategories"]}
    assert (by["Pagamenti per la classe"]["expense_cents"], by["Pagamenti per la classe"]["count"]) == (105900, 5)
    assert (by["Quote dai genitori"]["income_cents"], by["Quote dai genitori"]["diff_cents"]) == (95000, 95000)
    assert by["Senza sottocategoria"]["expense_cents"] == 900
    one = off_totals.summary(conn, "2026-12-01", "2027-01-01", account_id=1)[0]
    assert (one["expense_cents"], one["diff_cents"]) == (106100, -11100)
    # periodo senza movimenti: la categoria c'è lo stesso, a zero
    empty = off_totals.summary(conn, "2026-01-01", "2026-02-01")[0]
    assert (empty["income_cents"], empty["expense_cents"], empty["diff_cents"], empty["count"]) == (0, 0, 0, 0)
    assert [x["name"] for x in empty["subcategories"]] == ["Pagamenti per la classe", "Quote dai genitori"]


def test_manual_choice_is_never_overwritten_and_no_rule_is_proposed(conn):
    with transaction(conn):
        a = tx(conn, "2026-12-01", -26300, "Paypal Finto")
        b = tx(conn, "2026-12-02", -1500, "Paypal Finto")
        conn.execute("UPDATE transactions SET merchant_key='paypal finto'")
        set_category(conn, a, cat(conn, PAY))
        assert get_tx(conn, a)["category_source"] == "user" and get_tx(conn, a)["kind"] == "expense"
        assert propose_rule(conn, a) is None                      # mai una regola dall'esercente per le partite di giro
        assert engine.learn_from_history(conn, apply=True) == []  # né una regola imparata dalle scelte passate
        res = engine.save_merchant_rule(conn, "paypal finto", category_id=cat(conn, "tempo-libero"))
        assert (res.applied, res.skipped_user) == (1, 1)
        reapply_rules(conn)
    assert get_tx(conn, a)["category_id"] == cat(conn, PAY) and get_tx(conn, a)["category_source"] == "user"
    assert get_tx(conn, b)["category_id"] == cat(conn, "tempo-libero")
    assert q.monthly_totals(conn, "2026-12", 1)[0].expense_cents == 1500
    with transaction(conn):       # cambiando categoria il movimento torna nei totali
        set_category(conn, a, cat(conn, "tempo-libero"))
    assert q.monthly_totals(conn, "2026-12", 1)[0].expense_cents == 27800


def test_ai_never_sees_nor_accepts_the_category(conn):
    text, idx = ai.category_catalog(conn)
    assert "Rappresentante" not in text and "Quote dai genitori" not in text and "Pagamenti per la classe" not in text
    assert not set(idx.values()) & off_totals.off_totals_ids(conn)
    for c, s in (("Rappresentante di classe", "Pagamenti per la classe"), ("Rappresentante di classe › Quote dai genitori", ""),
                 ("", "Pagamenti per la classe"), ("Rappresentante di classe", "Rappresentante di classe")):
        assert ai.resolve_category(idx, c, s) is None
