"""Giroconti tra due conti bancari propri e regola per i versamenti da un conto esterno. Dati FINTI."""
from budget.core import accounts as acc
from budget.core import own_transfers as ot
from budget.core.categorize.learner import create_rule
from budget.core.db.connection import transaction
from budget.core.reports import queries as q
from budget.core.transactions import get_tx, insert_tx, reapply_rules, set_category
from tests.core.test_planning import cat

REF_A, REF_B, REF_C = "A107000000001030346252262520IT", "A107000000002030346252262520IT", "A107000000003030346252262520IT"
_n = [0]


def _second_bank(conn) -> int:
    return conn.execute("INSERT INTO accounts(name, kind, sort_order, is_active, opening_balance_cents)"
                        " VALUES ('Conto Famiglia Finto', 'bank', 3, 1, 0)").lastrowid


def _tx(conn, account, day, cents, raw, bank_category=None, slug=None, source="user"):
    _n[0] += 1
    key = f"g:{_n[0]}"
    return insert_tx(conn, account_id=account, booking_date=day, amount_cents=cents, description_raw=raw,
                     description_clean=raw[:30], bank_category=bank_category, line_key=key, dedup_key=key,
                     kind="expense" if cents < 0 else "income", source="test",
                     category_id=cat(conn, slug) if slug else None, category_source=source if slug else "none")


def out_leg(ref, who="Rossi Maria Finta, Bianchi Luca Finto"):
    return f"Giroconto. Bon. Ist. {ref.lower().replace('it', 'it')} Data Accett. 22.09.26 * Data Esec. 22.09.26 A Favore {who} Caus: 034 Giroconto"


def in_leg(ref, who="LUCA FI"):
    return f"Causale: ACC.X GIROC.FRA NOMIN.DIV - Descrizione: FILIALE DISPONENTE 9999 BON. IST. {ref} DEL 22.09.26 ORD: {who}"


def test_pair_by_bank_reference_and_ignore_a_twin_from_someone_else(conn):
    fam = _second_bank(conn)
    with transaction(conn):
        o = _tx(conn, 1, "2026-09-22", -10000, out_leg(REF_A), "Giroconto", "casa/conto-cointestato", source="rule")
        i = _tx(conn, fam, "2026-09-22", 10000, in_leg(REF_A))
        other = _tx(conn, fam, "2026-09-22", 10000, in_leg(REF_B, "MARIA FI"))    # stesso giorno e importo, altra persona
        late = _tx(conn, fam, "2026-09-30", 10000, in_leg(REF_A))                 # stesso codice ma oltre 3 giorni
        spend = _tx(conn, fam, "2026-09-23", -4000, "Spesa finta", slug="spesa-alimentare/supermercato")
        bal = [b.balance_cents for b in acc.balances(conn)]
    pairs = ot.find_pairs(conn)
    assert [(p.out_id, p.in_id, p.amount_cents, p.by, p.manual) for p in pairs] == [(o, i, 10000, "codice", False)]
    before = q.monthly_totals(conn, "2026-09", 1)[0]
    assert (before.income_cents, before.expense_cents) == (30000, 14000)
    with transaction(conn):
        assert ot.pair_own_transfers(conn) == 1
    a, b = get_tx(conn, o), get_tx(conn, i)
    assert a["kind"] == b["kind"] == "transfer" and a["transfer_group"] == b["transfer_group"] is not None
    assert a["category_id"] == b["category_id"] == cat(conn, "trasferimento") and a["category_source"] == "system"
    assert a["needs_review"] == b["needs_review"] == 0
    assert get_tx(conn, other)["kind"] == "income" and get_tx(conn, late)["kind"] == "income"
    after = q.monthly_totals(conn, "2026-09", 1)[0]
    assert (after.income_cents, after.expense_cents) == (20000, 4000)           # né entrata né uscita
    assert q.monthly_totals(conn, "2026-09", 1, account_id=1)[0].expense_cents == 0
    assert q.monthly_totals(conn, "2026-09", 1, account_id=fam)[0].income_cents == 20000
    assert [b.balance_cents for b in acc.balances(conn)] == bal                 # i saldi non cambiano
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 5  # nessuna riga creata o cancellata
    assert get_tx(conn, spend)["kind"] == "expense"
    # ripetere non cambia nulla; riapplicare le regole non lo disfa
    with transaction(conn):
        assert ot.pair_own_transfers(conn) == 0
        reapply_rules(conn)
    assert get_tx(conn, o)["kind"] == "transfer"


def test_both_directions_and_manual_choices_are_left_alone(conn):
    fam = _second_bank(conn)
    with transaction(conn):
        o1 = _tx(conn, fam, "2026-11-04", -29000, out_leg(REF_A))                          # famiglia → personale
        i1 = _tx(conn, 1, "2026-11-05", 29000, in_leg(REF_A), "Bonifico a vostro favore / Giroconto")
        o2 = _tx(conn, 1, "2026-11-27", -80000, out_leg(REF_B), slug="casa/conto-cointestato")   # scelta a mano
        i2 = _tx(conn, fam, "2026-11-27", 80000, in_leg(REF_B))
    assert [(p.out_id, p.in_id) for p in ot.find_pairs(conn)] == [(o1, i1)]
    every = ot.find_pairs(conn, include_manual=True)
    assert [(p.out_id, p.in_id, p.manual) for p in every] == [(o1, i1, False), (o2, i2, True)]
    with transaction(conn):
        assert ot.pair_own_transfers(conn) == 1
    assert get_tx(conn, o2)["category_source"] == "user" and get_tx(conn, o2)["kind"] == "expense"
    assert get_tx(conn, i2)["kind"] == "income"
    with transaction(conn):       # solo su richiesta esplicita
        assert ot.apply_pairs(conn, ot.find_pairs(conn, include_manual=True)) == 1
    assert get_tx(conn, o2)["kind"] == get_tx(conn, i2)["kind"] == "transfer"
    # cambio idea su una riga: anche l'altra torna un movimento normale da rivedere, e non viene ricollegata da sola
    with transaction(conn):
        set_category(conn, i1, cat(conn, "entrate/rimborsi"))
    back = get_tx(conn, o1)
    assert get_tx(conn, i1)["kind"] == "income" and get_tx(conn, i1)["transfer_group"] is None
    assert (back["kind"], back["transfer_group"], back["needs_review"], back["category_source"]) == ("expense", None, 1, "none")
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 4
    with transaction(conn):
        assert ot.pair_own_transfers(conn) == 0


def test_without_reference_only_when_unambiguous_and_never_for_ordinary_transfers(conn):
    fam = _second_bank(conn)
    plain_out = "Causale: GIROCONTO - Descrizione: A FAVORE CONTO FINTO"
    plain_in = "Causale: ACC.X GIROC.FRA NOMIN.DIV - Descrizione: ORD: LUCA FI"
    with transaction(conn):
        o = _tx(conn, 1, "2026-10-08", -5000, plain_out)
        i = _tx(conn, fam, "2026-10-09", 5000, plain_in)
        # ambiguo: due uscite uguali per una sola entrata → nessun collegamento
        _tx(conn, 1, "2026-10-20", -7000, plain_out)
        _tx(conn, 1, "2026-10-21", -7000, plain_out)
        _tx(conn, fam, "2026-10-21", 7000, plain_in)
        # stesso importo e giorno ma non sono giroconti (pagamento e stipendio)
        _tx(conn, 1, "2026-10-27", -150000, "Pag.pos mastercard Esercente : Negozio Finto")
        _tx(conn, fam, "2026-10-27", 150000, "Accredito emolumenti. Ord: Azienda Finta Srl")
        # codici diversi: mai
        _tx(conn, 1, "2026-10-28", -9000, out_leg(REF_B))
        _tx(conn, fam, "2026-10-28", 9000, in_leg(REF_C))
        # stesso conto: mai
        _tx(conn, 1, "2026-10-29", -1000, out_leg(REF_A))
        _tx(conn, 1, "2026-10-29", 1000, in_leg(REF_A))
    assert [(p.out_id, p.in_id, p.by) for p in ot.find_pairs(conn)] == [(o, i, "unico")]
    # con un solo conto bancario attivo non c'è nulla da collegare
    conn.execute("UPDATE accounts SET is_active=0 WHERE id=?", (fam,))
    assert ot.find_pairs(conn) == []


def test_rule_for_deposits_from_an_outside_account(conn):
    """Versamenti dal conto di un familiare (non seguito dall'app): entrate vere, categoria dedicata, da regola."""
    fam = _second_bank(conn)
    p = conn.execute("SELECT * FROM categories WHERE slug='trasferimenti-di-famiglia'").fetchone()
    child = conn.execute("SELECT * FROM categories WHERE slug='trasferimenti-di-famiglia/da-anna'").fetchone()
    assert p["kind"] == child["kind"] == "income" and p["ai_hint"] is None and child["ai_hint"] is None
    assert child["parent_id"] == p["id"] and child["name"] == "Da Anna" and p["off_totals"] == 0
    with transaction(conn):
        mine_out = _tx(conn, 1, "2026-09-22", -10000, out_leg(REF_A))
        mine_in = _tx(conn, fam, "2026-09-22", 10000, in_leg(REF_A))
        hers = _tx(conn, fam, "2026-09-22", 10000, in_leg(REF_B, "MARIA FI"))
        hers2 = _tx(conn, fam, "2026-10-29", 94000, in_leg(REF_C, "MARIA FI"))
        chosen = _tx(conn, fam, "2026-11-01", 5000, in_leg(REF_C, "MARIA FI"), slug="entrate/rimborsi")   # scelta a mano
        payout = _tx(conn, fam, "2026-11-02", -5000, "Bonifico a favore di MARIA FI ORD: MARIA FI")        # uscita: no
        ot.pair_own_transfers(conn)
        _, applied = create_rule(conn, field="description", match_type="regex", pattern=r"\bORD:\s*MARIA\s+FI",
                                 category_id=child["id"], direction="in", name="Versamenti di famiglia")
    assert applied == 2
    for t in (hers, hers2):
        x = get_tx(conn, t)
        assert (x["category_id"], x["category_source"], x["kind"], x["needs_review"]) == (child["id"], "rule", "income", 0)
    assert get_tx(conn, chosen)["category_id"] == cat(conn, "entrate/rimborsi")
    assert get_tx(conn, payout)["category_id"] != child["id"]
    assert get_tx(conn, mine_in)["kind"] == "transfer" and get_tx(conn, mine_out)["kind"] == "transfer"
    t = q.monthly_totals(conn, "2026-09", 1)[0]
    assert (t.income_cents, t.expense_cents) == (10000, 0)        # il versamento è un'entrata vera, il giroconto no
    # l'AI propone solo categorie di spesa
    from budget.core.categorize import ai
    text, idx = ai.category_catalog(conn)
    assert "Trasferimenti di famiglia" not in text and child["id"] not in idx.values()
