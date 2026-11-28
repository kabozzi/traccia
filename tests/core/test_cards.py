"""Carta di credito come conto a sé (dati FINTI): niente doppioni, acquisti non addebitati come previsione."""
from datetime import date

from budget.core import cards
from budget.core.accounts import balances, total_shown
from budget.core.db.connection import transaction
from budget.core.planning.forecast import month_end_forecast
from budget.core.reports.queries import list_transactions, monthly_totals, spend_by_category
from tests.core.test_planning import cat, tx


def _setup(conn):
    with transaction(conn):
        card = conn.execute("INSERT INTO accounts(name, kind, sort_order, is_active) VALUES ('Carta ****0531','card',6,1)").lastrowid
        s = tx(conn, "2026-10-16", -50000, "Mps", "finanza/saldo-carta-di-credito")
        conn.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (s,))
        tx(conn, "2026-09-16", -40000, "Mps", "finanza/saldo-carta-di-credito")
        tx(conn, "2026-10-03", -30000, "Negozio Finto", "acquisti/online", account=card)
        tx(conn, "2026-10-20", -20000, "Ristorante Finto", "bar-e-ristoranti/ristoranti", account=card)
        tx(conn, "2026-11-05", -12000, "Benzina Finta", "trasporti/carburante", account=card)
        pay = tx(conn, "2026-10-17", 50000, "Pagamento", None, account=card)
        info = cards.link_cards(conn)
    return card, pay, info


def test_card_linked_and_renamed(conn):
    card, _, info = _setup(conn)
    row = conn.execute("SELECT name, settles_to_account_id, settle_day FROM accounts WHERE id=?", (card,)).fetchone()
    assert row["settles_to_account_id"] == 1 and row["settle_day"] == 16 and row["name"] == "Carta MPS"
    assert info and "Carta MPS" in info[0]


def test_no_double_counting_in_all_accounts(conn):
    card, _, _ = _setup(conn)
    oct_all = monthly_totals(conn, "2026-10", 1)[0]
    assert oct_all.expense_cents == 50000                                   # solo l'addebito, non anche gli acquisti
    assert monthly_totals(conn, "2026-10", 1, account_id=card)[0].expense_cents == 50000   # la carta da sola: i suoi acquisti
    assert monthly_totals(conn, "2026-10", 1, account_id=1)[0].expense_cents == 50000      # il conto: l'addebito (spesa)
    names = {c.name for c in spend_by_category(conn, "2026-10")}
    assert "Finanza" in names and "Acquisti" not in names
    assert {c.name for c in spend_by_category(conn, "2026-10", account_id=card)} >= {"Acquisti", "Bar e ristoranti"}
    assert all(r["account_id"] != card for r in list_transactions(conn, month="2026-10"))


def test_pending_purchases_and_forecast(conn):
    card, _, _ = _setup(conn)
    p = cards.pending(conn, card, date(2026, 11, 28))
    assert [(x.cycle_month, x.debit_date, x.amount_cents) for x in p] == [("2026-11", date(2026, 12, 16), -12000)]
    assert cards.pending_for(conn, 1, date(2026, 11, 28)) == p and cards.pending_for(conn, None, date(2026, 11, 28)) == p
    assert cards.pending_for(conn, 2, date(2026, 11, 28)) == []             # Contanti: nessuna carta
    f = month_end_forecast(conn, 1, date(2026, 11, 28))
    assert f.card_cents == 0                                               # addebito a dicembre: non in questo mese
    f = month_end_forecast(conn, 1, date(2026, 12, 5))
    assert f.card_cents == -12000 and f.card_items[0].card == "Carta MPS"
    assert month_end_forecast(conn, None, date(2026, 12, 5)).card_cents == -12000


def test_card_payment_is_transfer_and_balance_not_in_total(conn):
    card, pay, _ = _setup(conn)
    with transaction(conn):
        assert cards.mark_card_payments(conn) == 1
    assert conn.execute("SELECT kind FROM transactions WHERE id=?", (pay,)).fetchone()[0] == "transfer"
    bals = balances(conn)
    assert total_shown(bals) == sum(b.shown_cents for b in bals if b.id != card)



def test_cycle_stays_pending_until_the_real_debit_arrives(conn):
    """Acquisti di novembre, addebito previsto il 16/12: fino all'addebito vero restano nella previsione,
    anche se la banca addebita in ritardo; dopo l'addebito reale non si contano più."""
    card, _, _ = _setup(conn)
    # il 10/12: addebito previsto entro il mese → nella previsione di fine dicembre del conto
    f = month_end_forecast(conn, 1, date(2026, 12, 10))
    assert f.card_cents == -12000 and not f.card_items[0].late
    # il 17/12 l'addebito non è ancora arrivato (ritardo): resta in previsione, «atteso a giorni»
    p = cards.pending(conn, card, date(2026, 12, 17))
    assert p and p[0].late and p[0].debit_date == date(2026, 12, 17)
    # arriva l'addebito reale (il 18/12): il ciclo di novembre non è più in previsione
    with transaction(conn):
        s = tx(conn, "2026-12-18", -12000, "Mps", "finanza/saldo-carta-di-credito")
        conn.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (s,))
    assert cards.pending(conn, card, date(2026, 12, 18)) == []
    assert month_end_forecast(conn, 1, date(2026, 12, 18)).card_cents == 0


def test_early_debit_is_not_counted_twice(conn):
    card, _, _ = _setup(conn)
    with transaction(conn):   # addebito anticipato al 14/12 (previsto il 16)
        s = tx(conn, "2026-12-14", -12000, "Mps", "finanza/saldo-carta-di-credito")
        conn.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (s,))
    assert cards.pending(conn, card, date(2026, 12, 15)) == []



def test_unused_card_does_not_hide_bank_debits(conn):
    """Carta collegata ma mai usata: gli «Addebito Carta» sul conto restano spese normali anche nella previsione
    (non vengono tolti in attesa di acquisti che non ci sono)."""
    with transaction(conn):
        card = conn.execute("INSERT INTO accounts(name, kind, sort_order, is_active) VALUES ('Carta ****0531','card',6,1)").lastrowid
        for d in ("2026-09-16", "2026-10-15", "2026-11-16"):
            s = tx(conn, d, -4999, "Mps", "finanza/saldo-carta-di-credito")
            conn.execute("UPDATE transactions SET bank_category='Addebito Carta Monte dei Paschi' WHERE id=?", (s,))
        cards.link_cards(conn)
    assert conn.execute("SELECT settles_to_account_id FROM accounts WHERE id=?", (card,)).fetchone()[0] == 1
    assert not cards.has_linked_card(conn, 1) and cards.settled_card_ids(conn) == set()
    assert cards.pending_for(conn, 1, date(2026, 11, 28)) == []
    assert monthly_totals(conn, "2026-10", 1)[0].expense_cents == 4999          # resta spesa in «Tutti i conti»
