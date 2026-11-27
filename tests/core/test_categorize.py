from budget.core.categorize.learner import create_rule, propose_rule
from budget.core.categorize.rules import RuleError, validate
from budget.core.db.connection import transaction
from budget.core.importing.mps_file import parse_file
from budget.core.importing.service import import_statement
from budget.core.transactions import TxError, reapply_rules, set_category
from tests.conftest import DEFAULT_LINES, build_mps_xlsx, pos

import pytest


def _setup(conn, lines=None):
    st = parse_file(data=build_mps_xlsx(lines), filename="x.xlsx")
    with transaction(conn):
        import_statement(conn, st, "MPS")


def cat_id(conn, slug):
    return conn.execute("SELECT id FROM categories WHERE slug=?", (slug,)).fetchone()[0]


def tx_by_merchant(conn, m):
    return conn.execute("SELECT * FROM transactions WHERE merchant=? ORDER BY id", (m,)).fetchall()


def test_manual_category_proposes_rule_and_applies(conn):
    lines = DEFAULT_LINES + [pos("2026-03-29", "Negozio Sconosciuto Xyz", -5.00)]
    _setup(conn, lines)
    first, second = tx_by_merchant(conn, "Negozio Sconosciuto Xyz")
    hobby = cat_id(conn, "tempo-libero/hobby")
    with transaction(conn):
        set_category(conn, first["id"], hobby)
        prop = propose_rule(conn, first["id"])
    assert prop and prop.field == "merchant" and prop.other_matches == 1
    with transaction(conn):
        _, applied = create_rule(conn, field=prop.field, match_type=prop.match_type, pattern=prop.pattern,
                                 category_id=prop.category_id, direction=prop.direction, origin="learned")
    assert applied == 1
    row = conn.execute("SELECT category_id, category_source FROM transactions WHERE id=?", (second["id"],)).fetchone()
    assert row["category_id"] == hobby and row["category_source"] == "rule"
    # la coda Da rivedere per quei movimenti è risolta
    assert conn.execute("SELECT COUNT(*) FROM review_queue WHERE ref_id IN (?,?) AND resolved_at IS NULL",
                        (first["id"], second["id"])).fetchone()[0] == 0
    # già coperta da una regola: nessuna nuova proposta
    assert propose_rule(conn, second["id"]) is None


def test_user_choice_not_overwritten_by_rules(conn):
    _setup(conn)
    bar = tx_by_merchant(conn, "Bar Del Corso Finto")[0]
    ristoranti = cat_id(conn, "bar-e-ristoranti/ristoranti")
    with transaction(conn):
        set_category(conn, bar["id"], ristoranti)
        reapply_rules(conn)
    assert conn.execute("SELECT category_id FROM transactions WHERE id=?", (bar["id"],)).fetchone()[0] == ristoranti


def test_manual_atm_toggle(conn):
    _setup(conn, [pos("2026-03-03", "Negozio Sconosciuto Xyz", -20.00)])
    tx = tx_by_merchant(conn, "Negozio Sconosciuto Xyz")[0]
    with transaction(conn):
        set_category(conn, tx["id"], cat_id(conn, "prelievo-contanti"))
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE account_id=2").fetchone()[0] == 1
    with transaction(conn):
        set_category(conn, tx["id"], cat_id(conn, "acquisti/regali"))
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE account_id=2").fetchone()[0] == 0
    assert conn.execute("SELECT kind FROM transactions WHERE id=?", (tx["id"],)).fetchone()[0] == "expense"


def test_system_rows_cannot_be_edited(conn):
    _setup(conn)
    cash_leg = conn.execute("SELECT id FROM transactions WHERE account_id=2").fetchone()[0]
    with pytest.raises(TxError):
        set_category(conn, cash_leg, cat_id(conn, "acquisti/regali"))


def test_invalid_regex_rejected():
    with pytest.raises(RuleError):
        validate("merchant", "regex", "(unclosed")


def test_new_rule_does_not_override_higher_priority(conn):
    _setup(conn)
    # regola generica a bassa priorità: non deve battere la regola ATM (priorità 10)
    with transaction(conn):
        create_rule(conn, field="description", match_type="contains", pattern="mastercard",
                    category_id=cat_id(conn, "acquisti/online"), priority=900)
    atm_row = conn.execute("SELECT kind FROM transactions WHERE merchant='Prelievo ATM' AND account_id=1"
                           " AND amount_cents=-5000").fetchone()
    assert atm_row["kind"] == "transfer"
