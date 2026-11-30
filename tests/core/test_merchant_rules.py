"""Livelli 1 e 2: chiave esercente, regole per esercente, priorità. Solo dati FINTI."""
import pytest

from budget.core.categorize import engine
from budget.core.categorize.merchant_key import (ATM, CARD, SDD, TRANSFER_IN, key_for_text, normalize_key,
                                                 operation_kind)
from budget.core.categorize.rules import load_rules
from budget.core.db.connection import transaction
from budget.core.transactions import get_tx, insert_tx, set_category

POS = "Pagam. Mastercard/Maestro"


def pos_desc(merchant, city="Paese Finto", day="02/03/26", hour="12.30"):
    return (f"Pag.pos mastercard. Data {day} Ora {hour} Loc.{city} Esercente  : {merchant} Imp.in "
            f"Div.orig -10.00 Com. E. 0.00 N.carta: ****5678")


@pytest.mark.parametrize("raw,city,key", [
    ("PAGAMENTO POS 12/11 ABC SRL VIA ROMA PADOVA CARTA *1234", None, "ABC SRL"),
    ("ABC S.R.L.", None, "ABC SRL"),
    ("Abc Srl", None, "ABC SRL"),
    ("SUMUP *BAR DA MARIO 14:32", None, "BAR DA MARIO"),
    ("SATISPAY*PANIFICIO LUCA S.N.C.", None, "PANIFICIO LUCA SNC"),
    ("AMZN MKTP IT*1A2B3C4D5", None, "AMZN MKTP"),
    ("Esso Stazione N. 4521 Aut. 123456", None, "ESSO STAZIONE"),
    ("Q8 PV 1234 ROMA", "Roma", "Q8"),
    ("ENEL ENERGIA S.P.A. ADDEBITO SDD", None, "ENEL ENERGIA SPA"),
    ("Bar Del Corso Finto", None, "BAR DEL CORSO FINTO"),          # «Corso» qui è parte del nome
    ("Caffè Città", None, "CAFFE CITTA"),
    ("", None, None),
])
def test_normalize_key(raw, city, key):
    assert normalize_key(raw, city) == key


def test_same_shop_on_different_days_has_same_key():
    a = key_for_text(POS, pos_desc("Supermercato Finto 2", day="02/03/26", hour="09.10"), -1000)
    b = key_for_text(POS, pos_desc("SUPERMERCATO FINTO 2", day="15/04/26", hour="18.45"), -2350)
    assert a.key == b.key == "SUPERMERCATO FINTO 2" and a.kind == CARD and a.city == "Paese Finto" and a.ai_eligible


def test_operation_kinds_and_ai_eligibility():
    assert operation_kind("Addebito Incasso Direct Debit", "") == SDD
    assert operation_kind("Bonifico a tuo favore", "", 3000) == TRANSFER_IN
    atm = key_for_text("Prelevamento contante", "Prelevamento contante Mastercard da Atm Loc.Finto Banca : Finta Imp.in 50.00", -5000)
    assert atm.kind == ATM and atm.key is None and not atm.ai_eligible
    bon = key_for_text("Bonifico a tuo favore", "Bonifico per ordine/conto. Ord: Mario Rossi Finto Bic: X Ri: cena", 3000)
    assert bon.kind == TRANSFER_IN and bon.key and not bon.ai_eligible        # nomi di persone: mai all'AI


def _pos(conn, merchant, cents=-1000, n=[0]):
    n[0] += 1
    tid = insert_tx(conn, account_id=1, booking_date="2026-03-02", amount_cents=cents, bank_category=POS,
                    description_raw=pos_desc(merchant), description_clean=merchant, merchant=merchant,
                    line_key=f"mk{n[0]}", kind="expense", source="enablebanking")
    engine.categorize_tx(conn, tid)
    return tid


def _cat(conn, slug):
    return conn.execute("SELECT id FROM categories WHERE slug=?", (slug,)).fetchone()[0]


def test_unknown_merchant_goes_to_review_then_manual_rule_applies_to_all(conn):
    with transaction(conn):
        a, b = _pos(conn, "Ditta Finta Uno Srl"), _pos(conn, "DITTA FINTA UNO S.R.L.")
    assert get_tx(conn, a)["merchant_key"] == get_tx(conn, b)["merchant_key"] == "DITTA FINTA UNO SRL"
    assert get_tx(conn, a)["needs_review"] == 1
    sport = _cat(conn, "tempo-libero/sport")
    with transaction(conn):
        res = engine.save_merchant_rule(conn, "DITTA FINTA UNO SRL", category_id=sport, brand="Palestra Finta")
        c = _pos(conn, "Ditta Finta Uno Srl")                                 # movimento futuro
    assert res.applied == 2
    for t in (a, b, c):
        tx = get_tx(conn, t)
        assert tx["category_id"] == sport and tx["needs_review"] == 0 and tx["category_source"] == "rule"


def test_manual_choice_on_a_transaction_is_never_overwritten(conn):
    with transaction(conn):
        a, b = _pos(conn, "Ditta Finta Due"), _pos(conn, "Ditta Finta Due")
        set_category(conn, a, _cat(conn, "salute/farmacia"))
        engine.save_merchant_rule(conn, "DITTA FINTA DUE", category_id=_cat(conn, "tempo-libero/hobby"))
    assert get_tx(conn, a)["category_id"] == _cat(conn, "salute/farmacia")     # scelta tua sul movimento
    assert get_tx(conn, b)["category_id"] == _cat(conn, "tempo-libero/hobby")


def test_merchant_rule_beats_text_rules(conn):
    # «Bar» per testo → Bar e caffè; ma questa chiave l'hai decisa tu come Ristoranti
    rist = _cat(conn, "bar-e-ristoranti/ristoranti")
    with transaction(conn):
        engine.save_merchant_rule(conn, "BAR FINTO GRILL", category_id=rist)
        t = _pos(conn, "Bar Finto Grill")
    assert get_tx(conn, t)["category_id"] == rist


def test_ai_proposal_never_overwrites_manual_and_is_never_applied(conn):
    hobby, farm = _cat(conn, "tempo-libero/hobby"), _cat(conn, "salute/farmacia")
    with transaction(conn):
        t = _pos(conn, "Ditta Finta Tre")
        assert engine.save_ai_proposal(conn, "DITTA FINTA TRE", brand="X", activity="y", category_id=hobby, ai_category="Hobby",
                                       confidence=0.95, reason="r", sources_json="[]", grounded=False)
        engine.categorize_tx(conn, t)
    assert get_tx(conn, t)["needs_review"] == 1                                 # proposta: mai applicata da sola
    with transaction(conn):
        engine.save_merchant_rule(conn, "DITTA FINTA TRE", category_id=farm)
        assert not engine.save_ai_proposal(conn, "DITTA FINTA TRE", brand="X", activity="y", category_id=hobby,
                                           ai_category="Hobby", confidence=0.99, reason="r", sources_json="[]", grounded=True)
    mr = engine.merchant_rule(conn, "DITTA FINTA TRE")
    assert mr["source"] == "manuale" and mr["category_id"] == farm


def test_learn_from_history_only_consistent_and_not_generic(conn):
    bar, rist = _cat(conn, "bar-e-ristoranti/bar-e-caffe"), _cat(conn, "bar-e-ristoranti/ristoranti")
    with transaction(conn):
        x1, x2, x3 = _pos(conn, "Ditta Finta Coerente"), _pos(conn, "Ditta Finta Coerente"), _pos(conn, "Ditta Finta Coerente")
        set_category(conn, x1, bar)                       # scelta una volta a mano
        y1, y2 = _pos(conn, "Ditta Finta Incerta"), _pos(conn, "Ditta Finta Incerta")
        set_category(conn, y1, bar); set_category(conn, y2, rist)       # scelte diverse: non si impara
        p1, p2 = _pos(conn, "Paypal"), _pos(conn, "Paypal")
        set_category(conn, p1, bar)                       # chiave generica: non si impara
    dry = engine.learn_from_history(conn, apply=False)
    assert [(l.key, l.to_apply) for l in dry] == [("DITTA FINTA COERENTE", 2)]
    assert get_tx(conn, x2)["needs_review"] == 1                                # dry-run: nulla salvato
    with transaction(conn):
        engine.learn_from_history(conn, apply=True)
    assert get_tx(conn, x2)["category_id"] == bar and get_tx(conn, x3)["needs_review"] == 0
    assert get_tx(conn, y1)["category_id"] == bar and get_tx(conn, p2)["needs_review"] == 1
    assert engine.merchant_rule(conn, "DITTA FINTA COERENTE")["source"] == "manuale"


def test_reapply_rules_keeps_merchant_rule_category(conn):
    from budget.core.transactions import reapply_rules
    sport = _cat(conn, "tempo-libero/sport")
    with transaction(conn):
        t = _pos(conn, "Ditta Finta Quattro")
        engine.save_merchant_rule(conn, "DITTA FINTA QUATTRO", category_id=sport)
        reapply_rules(conn)
    assert get_tx(conn, t)["category_id"] == sport


def test_pipeline_dry_run_saves_nothing(conn):
    from budget.core.categorize.pipeline import run_rules
    with transaction(conn):
        a, b = _pos(conn, "Ditta Finta Cinque"), _pos(conn, "Ditta Finta Cinque")
        set_category(conn, a, _cat(conn, "tempo-libero/sport"))
    with transaction(conn, dry_run=True):
        s = run_rules(conn)
    assert s.resolved == 1 and len(s.learned) == 1
    assert get_tx(conn, b)["needs_review"] == 1
    assert conn.execute("SELECT COUNT(*) FROM merchant_rules").fetchone()[0] == 0


def test_learning_skips_choices_that_contradict_text_rules(conn):
    # «Bar …» per testo → Bar e caffè; una volta l'hai messo in Regali: caso particolare, non si impara
    regali = _cat(conn, "acquisti/regali")
    with transaction(conn):
        a, b = _pos(conn, "Bar Finto Centrale"), _pos(conn, "Bar Finto Centrale")
        set_category(conn, a, regali)
    assert get_tx(conn, b)["needs_review"] == 0
    assert engine.learn_from_history(conn) == []


def test_api_format_accredito_is_transfer():
    d = "CAUSALE: ACC. BONIFICO. DIV - X: 1 BON. SEPA. A 2 X DEL 3 ORD: Mario Finto"
    assert operation_kind(None, d, 5000) == TRANSFER_IN
