"""Schede «Da rivedere» divise per verso, entrate da PayPal e abbinamento assistito degli addebiti. Dati FINTI."""
from budget.core.banking import enrich
from budget.core.categorize import engine
from budget.core.db.connection import transaction
from budget.core.reports import queries as q
from budget.core.transactions import get_tx, insert_tx
from tests.core.test_planning import cat

_n = [0]
PP_OUT = "Addebito diretto. Addebito Sdd N. 111 A Favore PayPal Europe S.a.r.l. et Cie S.C.A Codice Mandato ABC"
PP_IN = "Causale: BONIFICO DALL'ESTERO - Descrizione: BON. IST. 123 ORD: PAYPAL BIC: FAKEXXXX"


def bank(conn, day, cents, raw=None, account=1):
    _n[0] += 1
    raw = raw or (PP_OUT if cents < 0 else PP_IN)
    tid = insert_tx(conn, account_id=account, booking_date=day, amount_cents=cents, description_raw=raw,
                    bank_category="Addebito Incasso Direct Debit" if cents < 0 else None,
                    description_clean="PayPal" if cents < 0 else "Bonifico da PayPal",
                    line_key=f"pf{_n[0]}", kind="expense" if cents < 0 else "income", source="enablebanking")
    engine.categorize_tx(conn, tid)
    return tid


def pp(conn, day, cents, name):
    _n[0] += 1
    return conn.execute("INSERT INTO enrichments(provider, external_key, booking_date, amount_cents, merchant)"
                        " VALUES ('PayPal', ?, ?, ?, ?)", (f"ppf{_n[0]}", day, cents, name)).lastrowid


# ------------------------------------------------------------------ 2. schede per chiave e per verso

def test_review_groups_split_by_direction_with_the_right_kind(conn):
    with transaction(conn):
        for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
            bank(conn, d, -2000)
        same = "Bonifico per ordine/conto. Bon. Sepa 1 Ord: PayPal Europe S.a.r.l. et Cie S.C.A Bic: FAKEITMMXXX Caus: Cash"
        bank(conn, "2026-12-04", 5000, same)
        bank(conn, "2026-12-05", 7000, same)
        solo = bank(conn, "2026-12-06", -900, "Pag.pos mastercard. Loc.paese Finto Esercente  : Bar Finto Imp.in Div.orig -9.00")
    groups, total = q.merchant_review_groups(conn)
    by = {(g["key"], g["dir"]): g for g in groups}
    key = get_tx(conn, solo - 1)["merchant_key"]
    assert total == 3 and len(groups) == 3
    out, inc = by[(key, "out")], by[(key, "in")]
    assert (out["n"], out["total"], out["op_kind"], out["mixed"]) == (3, -6000, "sdd", True)
    assert (inc["n"], inc["total"], inc["op_kind"], inc["mixed"]) == (2, 12000, "bonifico_in", True)
    bar = by[("BAR FINTO", "out")]
    assert (bar["n"], bar["op_kind"], bar["mixed"]) == (1, "carta", False)
    # scelta su una scheda di un esercente «misto»: vale solo per quel verso, come scelte a mano, senza regola
    assert engine.key_is_mixed(conn, key) and not engine.key_is_mixed(conn, "BAR FINTO")
    with transaction(conn):
        res = engine.categorize_direction(conn, key, "in", cat(conn, "entrate/rimborsi"))
    assert res.applied == 2
    assert conn.execute("SELECT COUNT(*) FROM merchant_rules").fetchone()[0] == 0
    left, total = q.merchant_review_groups(conn)
    assert total == 2 and {(g["key"], g["dir"]) for g in left} == {(key, "out"), ("BAR FINTO", "out")}
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND amount_cents<0 AND needs_review=1",
                        (key,)).fetchone()[0] == 3


# ------------------------------------------------------------------ 3. entrate da PayPal

def test_incoming_from_paypal_refund_from_merchant_vs_private(conn):
    with transaction(conn):
        refund = bank(conn, "2026-12-09", 2999)
        pp(conn, "2026-12-07", 2999, "Negozio Finto S.r.l.")
        private = bank(conn, "2026-12-10", 6000)
        pp(conn, "2026-12-08", 6000, "Mario Rossi Finto")
        late = bank(conn, "2026-12-20", 1500)
        pp(conn, "2026-12-10", 1500, "Negozio Finto S.r.l.")          # 10 giorni prima: troppo lontano
        nomatch = bank(conn, "2026-12-11", 4321)
        chosen = bank(conn, "2026-12-12", 1000)
        conn.execute("UPDATE transactions SET category_id=?, category_source='user', needs_review=0 WHERE id=?",
                     (cat(conn, "entrate/altre-entrate"), chosen))
        pp(conn, "2026-12-11", 1000, "Negozio Finto S.r.l.")
        assert enrich.label_incoming(conn, "PayPal") == 2
    r = get_tx(conn, refund)
    assert r["description_clean"] == "Rimborso da Negozio Finto S.r.l. (via PayPal)"
    assert (r["category_id"], r["category_source"], r["needs_review"], r["kind"]) == (cat(conn, "entrate/rimborsi"), "llm", 1, "income")
    assert r["transfer_group"] is None
    p = get_tx(conn, private)
    assert p["description_clean"] == "Dal saldo PayPal al conto" and "Mario" not in str(p) and "Rossi" not in str(p)
    assert (p["needs_review"], p["kind"], p["category_source"]) == (1, "income", "none")
    audit = conn.execute("SELECT after_json FROM audit_log WHERE entity_id=? AND action='enrich_in:PayPal'", (private,)).fetchone()
    assert "Mario" not in audit[0]
    for t in (late, nomatch):
        assert get_tx(conn, t)["description_clean"] == "Bonifico da PayPal"
    assert get_tx(conn, chosen)["category_source"] == "user" and get_tx(conn, chosen)["description_clean"] == "Bonifico da PayPal"
    with transaction(conn):       # ripetere non cambia nulla
        assert enrich.label_incoming(conn, "PayPal") == 0
        assert enrich.match(conn, "PayPal").matched == 0
    assert get_tx(conn, refund)["description_clean"].startswith("Rimborso da")


# ------------------------------------------------------------------ 4. abbinamento assistito

def test_near_amount_is_suggested_never_applied_and_can_be_confirmed_or_chosen_by_hand(conn):
    with transaction(conn):
        debit = bank(conn, "2026-12-01", -26300)
        near = pp(conn, "2026-11-29", -26450, "Scuola Finta Srl")       # 1,50 € di differenza, 2 giorni prima
        far = pp(conn, "2026-11-25", -9900, "Altro Finto Srl")          # vicino per data, importo diverso
        pp(conn, "2026-10-01", -26300, "Vecchio Finto Srl")             # stesso importo ma due mesi prima
        st = enrich.match(conn, "PayPal")
    assert st.matched == 0 and get_tx(conn, debit)["description_clean"] == "PayPal"     # mai da solo
    c = enrich.candidates(conn, debit)
    assert c["provider"] == "PayPal"
    assert (c["suggested"]["id"], c["suggested"]["merchant"], c["suggested"]["diff_cents"]) == (near, "Scuola Finta Srl", 150)
    assert [o["id"] for o in c["options"]] == [near, far]
    with transaction(conn):
        assert not enrich.link(conn, debit, 999999)
        assert enrich.link(conn, debit, near)
    t = get_tx(conn, debit)
    assert t["description_clean"] == "Scuola Finta Srl (via PayPal)" and t["merchant_key"] == "SCUOLA FINTA SRL"
    assert t["amount_cents"] == -26300                                   # l'importo resta quello della banca
    assert enrich.candidates(conn, debit) == {"provider": None, "suggested": None, "options": []}
    with transaction(conn):
        assert not enrich.link(conn, debit, far)                         # già abbinato
        assert enrich.undo(conn, debit)                                  # si può annullare come gli altri
    assert get_tx(conn, debit)["description_clean"] == "PayPal"
    c = enrich.candidates(conn, debit)                                   # rifiutato: non viene riproposto
    assert c["suggested"] is None and [o["id"] for o in c["options"]] == [far]
    with transaction(conn):       # scelta a mano di un pagamento con importo diverso
        assert enrich.link(conn, debit, far)
    assert get_tx(conn, debit)["description_clean"] == "Altro Finto Srl (via PayPal)"


def test_no_suggestion_beyond_two_euros_or_for_other_movements(conn):
    with transaction(conn):
        debit = bank(conn, "2026-12-01", -5000)
        pp(conn, "2026-11-30", -5201, "Lontano Finto Srl")              # 2,01 €: oltre la soglia
        pp(conn, "2026-12-02", -5000, "Dopo Finto Srl")                 # pagamento DOPO l'addebito: non suggerito
        other = bank(conn, "2026-12-01", -5000, "Pag.pos mastercard. Esercente  : Bar Finto Imp.in Div.orig -50.00")
        income = bank(conn, "2026-12-01", 5000)
    c = enrich.candidates(conn, debit)
    assert c["suggested"] is None and len(c["options"]) == 2
    for t in (other, income):
        assert enrich.candidates(conn, t)["options"] == [] and enrich.candidates(conn, t)["provider"] is None
