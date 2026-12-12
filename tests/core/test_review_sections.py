"""«Da rivedere» in due sezioni (da confermare / da categorizzare), conferma multipla e annullamento. Dati FINTI."""
from budget.core import review as rv
from budget.core.banking import enrich
from budget.core.categorize import engine
from budget.core.db.connection import transaction
from budget.core.reports import queries as q
from budget.core.transactions import get_tx, set_category
from tests.core.test_paypal_flows import bank, pp

POS = "Pag.pos mastercard. Loc.paese Finto Esercente  : {} Imp.in Div.orig -9.00"


def shop(conn, day, cents, name, account=1):
    tid = bank(conn, day, cents, POS.format(name), account)
    return tid, get_tx(conn, tid)["merchant_key"]


def anycat(conn, n=0):
    return conn.execute("SELECT c.id FROM categories c WHERE c.parent_id IS NOT NULL AND c.kind='expense'"
                        " AND c.slug NOT IN ('prelievo-contanti','trasferimento') ORDER BY c.id LIMIT 1 OFFSET ?", (n,)).fetchone()[0]


def propose(conn, key, category_id, confidence=0.8):
    engine.save_ai_proposal(conn, key, brand=f"Marca {key.title()}", activity="attività finta", category_id=category_id,
                            ai_category="Categoria finta", confidence=confidence, reason="motivo finto",
                            sources_json="[]", grounded=False)


def setup(conn):
    """Bar (2 movimenti, proposta valida), Forno (proposta senza categoria valida), Edicola (nessuna proposta),
    un rimborso da PayPal con categoria proposta, un addebito PayPal con un possibile abbinamento."""
    with transaction(conn):
        a1, bar = shop(conn, "2026-12-01", -900, "Bar Finto")
        a2, _ = shop(conn, "2026-12-02", -700, "Bar Finto")
        b1, forno = shop(conn, "2026-12-03", -500, "Forno Finto")
        c1, edicola = shop(conn, "2026-12-04", -300, "Edicola Finta")
        propose(conn, bar, anycat(conn))
        propose(conn, forno, None)
        pp(conn, "2026-12-05", 1500, "Negozio Online Finto Srl")
        refund = bank(conn, "2026-12-06", 1500)
        assert enrich.label_incoming(conn, "PayPal") == 1
        pp(conn, "2026-12-07", -2050, "Libreria Finta Srl")
        debit = bank(conn, "2026-12-08", -2000)
    return dict(a1=a1, a2=a2, b1=b1, c1=c1, bar=bar, forno=forno, edicola=edicola, refund=refund, debit=debit)


def test_sections_split_and_counts_add_up_to_the_old_total(conn):
    s = setup(conn)
    c = rv.counts(conn)
    assert c == {"confirm": 5, "categorize": 1, "total": 6} and c["total"] == q.review_count(conn)
    assert rv.default_section(c) == "confirm" and rv.default_section({"confirm": 0, "categorize": 3}) == "categorize"
    cards, total = rv.cards(conn, None, "confirm")
    assert total == 4 and [(g["kind"], g["selectable"]) for g in cards] == [
        ("rule", True), ("rule", False), ("tx", True), ("match", False)]
    assert cards[0]["key"] == s["bar"] and cards[0]["n"] == 2
    assert cards[1]["key"] == s["forno"] and cards[1]["prop_category_id"] is None          # categoria non valida
    assert cards[2]["tx_id"] == s["refund"] and cards[2]["prop_category"].endswith("Rimborsi")
    assert cards[3]["tx_id"] == s["debit"] and cards[3]["match"]["merchant"] == "Libreria Finta Srl"
    cat_cards, n = rv.cards(conn, None, "categorize")
    assert n == 1 and cat_cards[0]["key"] == s["edicola"] and cat_cards[0]["kind"] == "none" and not cat_cards[0]["selectable"]
    # elenco «per movimento» dentro ogni sezione
    ids = lambda sec: {t["id"] for t in q.list_transactions(conn, review_only=True, extra_sql=rv.section_sql(conn, sec))}
    assert ids("confirm") == {s["a1"], s["a2"], s["b1"], s["refund"], s["debit"]} and ids("categorize") == {s["c1"]}
    # il filtro per conto vale per conteggi e schede
    with transaction(conn):
        conn.execute("UPDATE transactions SET account_id=2 WHERE id=?", (s["c1"],))
    assert rv.counts(conn, 1) == {"confirm": 5, "categorize": 0, "total": 5}
    assert rv.counts(conn, 2) == {"confirm": 0, "categorize": 1, "total": 1} and rv.cards(conn, 2, "confirm")[1] == 0


def test_confirm_many_creates_rules_and_skips_what_is_not_selectable(conn):
    s = setup(conn)
    items = [{"kind": "rule", "key": s["bar"], "dir": "out"}, {"kind": "rule", "key": s["forno"], "dir": "out"},
             {"kind": "tx", "tx_id": s["refund"]}, {"kind": "tx", "tx_id": s["debit"]},      # abbinamento: non è una categoria
             {"kind": "rule", "key": s["edicola"], "dir": "out"}, {"kind": "rule", "key": s["bar"], "dir": "out"},
             {"kind": "match", "tx_id": s["debit"]}, {"kind": "tx", "tx_id": "x"}]
    with transaction(conn):
        res = rv.confirm_items(conn, items, now=1000.0)
    assert (res["merchants"], res["movements"], res["skipped"]) == (2, 3, 6)
    rule = engine.merchant_rule(conn, s["bar"])
    assert rule["source"] == "manuale" and rule["status"] == "confermata"                # regola come la conferma singola
    for i in (s["a1"], s["a2"]):
        t = get_tx(conn, i)
        assert t["category_id"] == rule["category_id"] and t["category_source"] == "rule" and not t["needs_review"]
    assert get_tx(conn, s["refund"])["category_source"] == "user" and not get_tx(conn, s["refund"])["needs_review"]
    assert get_tx(conn, s["b1"])["needs_review"] and get_tx(conn, s["debit"])["needs_review"]
    assert engine.merchant_rule(conn, s["forno"], confirmed_only=False)["status"] == "da_rivedere"
    assert rv.counts(conn) == {"confirm": 2, "categorize": 1, "total": 3}
    # un nuovo movimento dello stesso esercente prende la regola
    with transaction(conn):
        new, _ = shop(conn, "2026-12-09", -400, "Bar Finto")
    assert get_tx(conn, new)["category_id"] == rule["category_id"] and not get_tx(conn, new)["needs_review"]


def test_confirm_many_is_limited_to_the_account_filter(conn):
    with transaction(conn):
        a, bar = shop(conn, "2026-12-01", -900, "Bar Finto", account=1)
        b, forno = shop(conn, "2026-12-02", -500, "Forno Finto", account=2)
        propose(conn, bar, anycat(conn))
        propose(conn, forno, anycat(conn))
    # «Seleziona tutti» riguarda solo le schede visibili con il filtro corrente…
    visible = [g for g in rv.cards(conn, 1, "confirm")[0] if g["selectable"]]
    assert [g["key"] for g in visible] == [bar]
    # …e anche il server ignora una scheda che non appartiene al conto filtrato
    with transaction(conn):
        res = rv.confirm_items(conn, [{"kind": "rule", "key": bar, "dir": "out"}, {"kind": "rule", "key": forno, "dir": "out"}], 1)
    assert (res["merchants"], res["skipped"]) == (1, 1)
    assert not get_tx(conn, a)["needs_review"] and get_tx(conn, b)["needs_review"]
    assert engine.merchant_rule(conn, forno, confirmed_only=False)["status"] == "da_rivedere"


def test_undo_brings_proposals_back_without_touching_later_manual_choices(conn):
    s = setup(conn)
    before = {i: get_tx(conn, i) for i in (s["a1"], s["a2"], s["refund"])}
    prop = dict(engine.merchant_rule(conn, s["bar"], confirmed_only=False))
    assert rv.pending_undo(conn) is None and rv.undo_last(conn) is None
    with transaction(conn):
        res = rv.confirm_items(conn, [{"kind": "rule", "key": s["bar"], "dir": "out"}, {"kind": "tx", "tx_id": s["refund"]}],
                               now=1000.0)
    pend = rv.pending_undo(conn, now=1060.0)
    assert pend["id"] == res["id"] and pend["merchants"] == 2 and pend["movements"] == 3 and pend["seconds_left"] == 540
    assert rv.pending_undo(conn, now=1000.0 + rv.UNDO_SECONDS + 1) is None               # scaduto
    other = anycat(conn, 3)
    with transaction(conn):
        set_category(conn, s["a2"], other)                                              # scelta a mano fatta nel frattempo
        out = rv.undo_last(conn, now=1100.0)
    assert out["restored"] == 2 and out["kept"] == 1
    for i in (s["a1"], s["refund"]):
        t = get_tx(conn, i)
        assert all(t[k] == before[i][k] for k in ("category_id", "category_source", "needs_review", "kind", "merchant"))
    assert get_tx(conn, s["a2"])["category_id"] == other and get_tx(conn, s["a2"])["category_source"] == "user"
    back = dict(engine.merchant_rule(conn, s["bar"], confirmed_only=False))
    assert {k: back[k] for k in ("source", "status", "category_id", "confidence", "brand")} == \
           {k: prop[k] for k in ("source", "status", "category_id", "confidence", "brand")}
    assert rv.counts(conn)["confirm"] == 4 and q.review_count(conn) == 5                 # tornati in coda
    cards = rv.cards(conn, None, "confirm")[0]
    assert cards[0]["key"] == s["bar"] and cards[0]["selectable"] and cards[0]["n"] == 1
    assert rv.pending_undo(conn, now=1100.0) is None and rv.undo_last(conn, now=1100.0) is None     # una volta sola


def test_mixed_merchant_is_confirmed_only_for_that_direction_and_undone(conn):
    with transaction(conn):
        o1, key = shop(conn, "2026-12-01", -900, "Bar Finto")
        o2, _ = shop(conn, "2026-12-02", -700, "Bar Finto")
        conn.execute("INSERT INTO transactions(account_id, booking_date, amount_cents, description_raw, description_clean,"
                     " line_key, dedup_key, kind, source, merchant_key, needs_review, category_id)"
                     " SELECT account_id, '2026-12-03', 900, description_raw, 'Storno', 'mix1', 'mix1', 'income', source,"
                     " merchant_key, 1, category_id FROM transactions WHERE id=?", (o1,))
        storno = conn.execute("SELECT id FROM transactions WHERE line_key='mix1'").fetchone()[0]
        conn.execute("INSERT INTO review_queue(item_type, ref_id, reason) VALUES ('tx_category', ?, 'finto')", (storno,))
        propose(conn, key, anycat(conn))
    cards, total = rv.cards(conn, None, "confirm")
    assert total == 1 and cards[0]["dir"] == "out" and cards[0]["mixed"] and cards[0]["selectable"]
    assert rv.counts(conn) == {"confirm": 2, "categorize": 1, "total": 3}                # l'entrata non ha proposta
    with transaction(conn):
        res = rv.confirm_items(conn, [{"kind": "rule", "key": key, "dir": "out"}, {"kind": "rule", "key": key, "dir": "in"}],
                               now=50.0)
    assert (res["merchants"], res["movements"], res["skipped"]) == (1, 2, 1)
    assert get_tx(conn, o1)["category_source"] == "user" and not get_tx(conn, o2)["needs_review"]
    assert get_tx(conn, storno)["needs_review"]                                           # l'altro verso non è toccato
    assert engine.merchant_rule(conn, key) is None                                        # nessuna regola per l'esercente
    assert engine.merchant_rule(conn, key, confirmed_only=False)["status"] == "da_rivedere"
    with transaction(conn):
        assert rv.undo_last(conn, now=60.0)["restored"] == 2
    assert get_tx(conn, o1)["needs_review"] and get_tx(conn, o1)["category_source"] == "none"
    assert rv.counts(conn) == {"confirm": 2, "categorize": 1, "total": 3}
