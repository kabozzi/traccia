"""Scontrini: lettura del testo, controlli e proposta di categoria. Testi INTERAMENTE INVENTATI (negozi, partite IVA,
codici fiscali e carte non esistono: le partite IVA hanno solo la cifra di controllo giusta)."""
from datetime import date

import pytest

from budget.core import ai_guard
from budget.core.cash import receipt as R
from budget.core.categorize import ai
from budget.core.categorize.engine import save_merchant_rule
from budget.core.db.connection import transaction

TODAY = date(2026, 12, 12)


def vat(first10: str) -> str:
    """Partita IVA finta con la cifra di controllo giusta."""
    return next(first10 + str(d) for d in range(10) if R._is_vat(first10 + str(d)))


V_SUPER, V_BAR, V_FARMA, V_FERRA, V_MERC = vat("0123456001"), vat("0765432002"), vat("0998877003"), vat("0554433004"), vat("0221100005")

SUPER_CASH = f"""SUPERMERCATI FINTI S.R.L.
VIA DELLE PROVE 12
20100 MILANO (MI)
P.IVA {V_SUPER}
DOCUMENTO COMMERCIALE
di vendita o prestazione
DESCRIZIONE IVA Prezzo(€)
LATTE INTERO 1L 4% 1,29
PANE CASERECCIO 4% 2,10
MELE GOLDEN KG 4% 3,45
DETERSIVO PIATTI 22% 1,99
TOTALE COMPLESSIVO 8,83
di cui IVA 0,62
Pagamento contante 10,00
Pagamento elettronico 0,00
Non riscosso 0,00
Resto 1,17
Importo pagato 10,00
12-11-2026 18:45
DOCUMENTO N. 0123-0045
"""

SUPER_CARD = f"""SUPERMERCATI FINTI S.R.L.
VIA DELLE PROVE 12
20100 MILANO (MI)
P.IVA {V_SUPER}
DOCUMENTO COMMERCIALE
PASTA 500G 4% 0,99
OLIO EVO 4% 7,50
TOTALE COMPLESSIVO 8,49
di cui IVA 0,33
Pagamento contante 0,00
Pagamento elettronico 8,49
Non riscosso 0,00
Importo pagato 8,49
CARTA DI DEBITO ************4321
AUT. 123456 TERMINALE 00998877
13/11/2026 09:12
"""

SUPER_MIXED = f"""SUPERMERCATI FINTI S.R.L.
20100 MILANO (MI)
Partita IVA {V_SUPER}
DOCUMENTO COMMERCIALE
SPESA VARIA 22% 30,00
TOTALE COMPLESSIVO 30,00
Pagamento contante 10,00
Pagamento elettronico 20,00
Importo pagato 30,00
14-11-2026 12:00
"""

BAR_UNKNOWN = f"""BAR CENTRALE FINTO SNC
PIAZZA INVENTATA 3
40100 BOLOGNA BO
P. IVA {V_BAR}
DOCUMENTO COMMERCIALE
CAFFE 10% 1.30
BRIOCHE 10% 1.50
TOTALE EURO 2.80
15/11/26 07:58
"""

BAR_CONTANTI = f"""CAFFETTERIA DELLE PROVE
VIA FINTA 9 - 40100 BOLOGNA
P.IVA {V_BAR}
2 X CAFFE 2,60
TOTALE 2,60
CONTANTI 5,00
RESTO 2,40
16-11-2026 08:01
"""

FARMACIA_CF = f"""FARMACIA FINTA DOTT. PROVA
CORSO IMMAGINARIO 45
10100 TORINO (TO)
P.IVA {V_FARMA}
DOCUMENTO COMMERCIALE
TACHIFINTA 500MG 10% 6,90
CEROTTI 22% 3,50
TOTALE COMPLESSIVO 10,40
di cui IVA 1,26
C.F. cliente: RSSMRA80A01H501U
Pagamento contante 10,40
Importo pagato 10,40
17-11-2026 16:20
"""

FERRAMENTA_PERSON = f"""FERRAMENTA PROVA DI BIANCHI LUCA
VIA DEGLI ATTREZZI 7
50100 FIRENZE (FI)
P.IVA {V_FERRA} C.F. BNCLCU75B02D612X
VITI 4X40 CONF. 22% 4,20
TASSELLI 22% 3,10
TOTALE COMPLESSIVO 7,30
Pagamento contante 7,30
18-11-2026 10:33
"""

MERCATO_PERSONA = f"""VERDI GIUSEPPE
POSTEGGIO 14 MERCATO COPERTO
P.IVA {V_MERC}
FRUTTA E VERDURA 4% 12,00
TOTALE COMPLESSIVO 12,00
Pagamento contante 12,00
19-11-2026 11:05
"""

OCR_DIRTY = f"""SUPERMERCATI FINTI S.R.L.
20100 MILANO (MI)
P.1VA {V_SUPER.replace('0', 'O', 1)}
D0CUMENTO C0MMERCIALE
ACQUA 6X1,5 22% 2,4O
BISCOTTI 10% 1,8O
T0TALE C0MPLESSIV0
4,2O
PAGAMENT0 C0NTANTE
5,OO
REST0 O,8O
2O-11-2026 19:3O
"""

SPLIT_ROWS = f"""BAR CENTRALE FINTO SNC
P.IVA {V_BAR}
TRAMEZZINO
3,50
SPREMUTA
4,00
TOTALE COMPLESSIVO
7,50
Pagamento contante
10,00
Resto
2,50
21-11-2026 13:10
"""

RESO = f"""SUPERMERCATI FINTI S.R.L.
P.IVA {V_SUPER}
DOCUMENTO COMMERCIALE
emesso per RESO MERCE
FRULLATORE 22% -29,90
TOTALE COMPLESSIVO -29,90
Documento di riferimento N. 0123-0044 del 20-11-2026
22-11-2026 10:00
"""

ANNULLO = f"""SUPERMERCATI FINTI S.R.L.
P.IVA {V_SUPER}
DOCUMENTO COMMERCIALE
emesso per ANNULLAMENTO
Documento di riferimento N. 0123-0045 del 12-11-2026
TOTALE COMPLESSIVO 8,83
22-11-2026 10:05
"""

NON_RISCOSSO = f"""FERRAMENTA PROVA SRL
P.IVA {V_FERRA}
TRAPANO 22% 89,00
TOTALE COMPLESSIVO 89,00
Pagamento contante 0,00
Non riscosso 89,00
23-11-2026 15:00
"""

TWO_TOTALS = f"""SUPERMERCATI FINTI S.R.L.
P.IVA {V_SUPER}
PROSCIUTTO 10% 6,00
FORMAGGIO 4% 5,00
SUBTOTALE 11,00
SCONTO FEDELTA -1,00
TOTALE 11,00
TOTALE 10,00
Pagamento contante 10,00
24-11-2026 17:00
"""

UNREADABLE_TOTAL = f"""BAR CENTRALE FINTO SNC
P.IVA {V_BAR}
PANINO 5,50
TOTALE 5,00
TOTALE 6,00
25-11-2026 12:00
"""

SATISPAY = f"""BAR CENTRALE FINTO SNC
P.IVA {V_BAR}
APERITIVO 10% 8,00
TOTALE COMPLESSIVO 8,00
SATISPAY 8,00
26-11-2026 19:00
"""

LOYALTY_CASH = f"""SUPERMERCATI FINTI S.R.L.
P.IVA {V_SUPER}
YOGURT 4% 2,00
TOTALE COMPLESSIVO 2,00
CARTA FEDELTA 2990000012345 PUNTI 2
Pagamento contante 2,00
27-11-2026 09:00
"""

NO_TOTAL = """MERCATINO DELLE PROVE
QUALCOSA 3,00
grazie e arrivederci
"""


def p(text):
    return R.parse(text, TODAY)


def test_supermarket_cash_reads_everything():
    r = p(SUPER_CASH)
    assert (r.total_cents, r.on_date, r.at_time) == (883, date(2026, 11, 12), "18:45")
    assert r.merchant.upper().startswith("SUPERMERCATI FINTI") and r.vat == V_SUPER and r.city == "Milano"
    assert r.payment == R.CASH and r.cash_cents == 883 and not r.warnings      # 10,00 meno 1,17 di resto


def test_electronic_is_detected_even_with_zero_cash_line():
    r = p(SUPER_CARD)
    assert r.payment == R.ELECTRONIC and r.total_cents == 849 and r.on_date == date(2026, 11, 13)


def test_mixed_payment_gives_the_cash_share():
    r = p(SUPER_MIXED)
    assert r.payment == R.MIXED and r.total_cents == 3000 and r.cash_cents == 1000


def test_unknown_payment_and_total_with_dot_and_short_year():
    r = p(BAR_UNKNOWN)
    assert r.payment == R.UNKNOWN and r.total_cents == 280
    assert (r.on_date, r.at_time, r.vat, r.city) == (date(2026, 11, 15), "07:58", V_BAR, "Bologna")


def test_plain_contanti_and_resto():
    r = p(BAR_CONTANTI)
    assert r.payment == R.CASH and r.total_cents == 260 and r.cash_cents == 260 and r.merchant == "CAFFETTERIA DELLE PROVE"


def test_customer_tax_code_is_masked_before_anything_else():
    masked = R.mask_text(FARMACIA_CF)
    assert "RSSMRA80A01H501U" not in masked and V_FARMA in masked      # la partita IVA dell'esercente resta
    r = p(FARMACIA_CF)
    assert r.payment == R.CASH and r.total_cents == 1040 and r.vat == V_FARMA and r.city == "Torino"


def test_card_numbers_and_pos_codes_are_masked():
    t = "CARTA 4539 1488 0343 6467\nMASTERCARD ************4321\nAUT. 123456\nTERMINALE 00998877\nA.I.D. A0000000041010"
    m = R.mask_text(t)
    for secret in ("4539", "6467", "4321", "123456", "00998877", "A0000000041010"):
        assert secret not in m, secret


def test_owner_name_is_removed_from_the_business_name():
    r = p(FERRAMENTA_PERSON)
    assert r.merchant == "FERRAMENTA PROVA" and not r.merchant_is_person
    assert r.vat == V_FERRA and r.total_cents == 730 and r.payment == R.CASH
    assert "BNCLCU75B02D612X" not in R.mask_text(FERRAMENTA_PERSON)


def test_market_stall_with_a_person_name_is_not_used_as_merchant():
    r = p(MERCATO_PERSONA)
    assert r.merchant is None and r.merchant_is_person
    assert r.vat == V_MERC and r.total_cents == 1200 and r.payment == R.CASH
    assert R.ai_item(r) is None                                        # niente da mandare all'AI


def test_dirty_ocr_with_swapped_letters():
    r = p(OCR_DIRTY)
    assert r.total_cents == 420 and r.payment == R.CASH and r.cash_cents == 420
    assert r.vat == V_SUPER and (r.on_date, r.at_time) == (date(2026, 11, 20), "19:30")


def test_rows_split_in_two_lines():
    r = p(SPLIT_ROWS)
    assert r.total_cents == 750 and r.payment == R.CASH and r.cash_cents == 750


def test_return_and_void_need_explicit_confirmation():
    r = p(RESO)
    assert "reso" in {w["code"] for w in r.warnings} and r.needs_confirmation
    r = p(ANNULLO)
    assert "annullo" in {w["code"] for w in r.warnings} and r.needs_confirmation


def test_not_collected_amount_is_flagged():
    r = p(NON_RISCOSSO)
    assert "non_riscosso" in {w["code"] for w in r.warnings} and r.needs_confirmation
    assert not p(SUPER_CASH).needs_confirmation                       # «Non riscosso 0,00» non è un avviso


def test_two_totals_the_one_matching_the_payment_wins():
    r = p(TWO_TOTALS)
    assert r.total_cents == 1000 and r.payment == R.CASH


def test_conflicting_totals_leave_the_field_empty():
    for text in (UNREADABLE_TOTAL, NO_TOTAL):
        r = p(text)
        assert r.total_cents is None and "totale" in {w["code"] for w in r.warnings}


def test_satispay_is_electronic_and_loyalty_card_is_not():
    assert p(SATISPAY).payment == R.ELECTRONIC
    assert p(LOYALTY_CASH).payment == R.CASH


def test_future_or_absurd_dates_are_ignored():
    r = p(SUPER_CASH.replace("12-11-2026", "12-11-2031"))
    assert r.on_date is None


# ------------------------------------------------------------------ doppioni, regole, AI

def _cfg(**kw):
    c = dict(ai.DEFAULTS, enabled=True, free_only=False)
    c.update(kw)
    return c


def _cash_tx(conn, amount, day, desc="Spesa finta"):
    from budget.core.cash.ingest import cash_account_id
    from budget.core.transactions import insert_tx
    return insert_tx(conn, account_id=cash_account_id(conn), booking_date=day, value_date=day, amount_cents=amount,
                              description_raw=desc, description_clean=desc, line_key=f"t:{desc}:{day}:{amount}",
                              dedup_key=f"t:{desc}:{day}:{amount}", kind="expense", source="cash_test")


def test_duplicate_same_amount_same_day(conn):
    with transaction(conn):
        _cash_tx(conn, -883, "2026-11-12")
        _cash_tx(conn, -883, "2026-11-13", "Altro giorno")
    out = R.analyse(conn, SUPER_CASH, today=TODAY)
    assert [d["booking_date"] for d in out["duplicates"]] == ["2026-11-12"]
    assert R.analyse(conn, BAR_CONTANTI, today=TODAY)["duplicates"] == []


def test_electronic_is_blocked_and_never_reaches_the_ai(conn):
    fake = ai.FakeProvider()
    out = R.analyse(conn, SUPER_CARD, cfg=_cfg(), provider=fake, today=TODAY)
    assert out["blocked"] and out["block_message"] == R.ELECTRONIC_MESSAGE and fake.requests == []


def test_ai_request_contains_only_name_vat_city_and_rounded_total(conn):
    fake = ai.FakeProvider()
    text = SUPER_CASH + "C.F. cliente RSSMRA80A01H501U\nCARTA 4539 1488 0343 6467\nCassiere: Mario Rossi\n"
    out = R.analyse(conn, text, cfg=_cfg(), provider=fake, today=TODAY)
    assert len(fake.requests) == 1 and fake.requests[0]["grounding"] is False
    (item,) = fake.requests[0]["items"]
    assert set(item) == {"id", "chiave", "tipo", "partita_iva", "citta", "importo"}
    assert item["partita_iva"] == V_SUPER and item["citta"] == "Milano" and item["importo"] == "circa 9 €"
    sent = repr(fake.requests)
    for secret in ("RSSMRA", "4539", "6467", "Mario", "Rossi", "LATTE", "8,83", "18:45", "VIA DELLE PROVE", "Resto"):
        assert secret not in sent, secret
    assert out["category_source"] == "ai" and out["category"] == "Spesa alimentare › Supermercato"
    # la proposta non diventa una regola finché non la confermo
    assert conn.execute("SELECT COUNT(*) FROM receipt_vat_rules").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM merchant_rules WHERE merchant_key = ?",
                        (R.merchant_key(out["merchant"], 883),)).fetchone()[0] == 0


def test_ai_is_not_called_when_disabled_or_when_the_merchant_is_known(conn):
    fake = ai.FakeProvider()
    assert R.analyse(conn, SUPER_CASH, cfg=_cfg(enabled=False), provider=fake, today=TODAY)["category"] is None
    cat = conn.execute("SELECT id FROM categories WHERE slug = 'spesa-alimentare/supermercato'").fetchone()[0]
    with transaction(conn):
        conn.execute("INSERT INTO receipt_vat_rules(vat, name, category_id) VALUES (?,?,?)", (V_SUPER, "Supermercati Finti", cat))
    out = R.analyse(conn, SUPER_CASH, cfg=_cfg(), provider=fake, today=TODAY)
    assert fake.requests == [] and out["category_id"] == cat and out["category_how"] == "partita IVA"
    assert out["merchant"] == "Supermercati Finti"


def test_known_merchant_by_name_rule(conn):
    cat = conn.execute("SELECT id FROM categories WHERE slug = 'bar-e-ristoranti/bar-e-caffe'").fetchone()[0]
    with transaction(conn):
        save_merchant_rule(conn, R.merchant_key("CAFFETTERIA DELLE PROVE", 260), category_id=cat, brand="Caffetteria delle Prove")
    out = R.analyse(conn, BAR_CONTANTI.replace(V_BAR, "00000000000"), cfg=_cfg(), provider=ai.FakeProvider(), today=TODAY)
    assert out["category_id"] == cat and out["category_how"] == "esercente" and out["category_source"] == "regola"


def test_ai_goes_through_the_free_only_guard(conn):
    fake = ai.FakeProvider()
    cfg = _cfg(free_only=True)
    with transaction(conn):
        ai_guard.suspend(conn, "prova", ai_guard.Guard(conn, cfg).now())
    out = R.analyse(conn, SUPER_CASH, cfg=cfg, provider=fake, today=TODAY)
    assert fake.requests == [] and out["category"] is None and out["ai_note"]            # sospesa: nessuna richiesta
    assert out["total_cents"] == 883 and out["payment"] == R.CASH                        # il resto funziona lo stesso


def test_ai_failure_gives_no_proposal_and_counts_usage(conn):
    before = ai.usage(conn)["calls"]
    out = R.analyse(conn, SUPER_CASH, cfg=_cfg(), provider=ai.FakeProvider(fail=True), today=TODAY)
    assert out["category"] is None and out["ai_note"] and ai.usage(conn)["calls"] == before + 1


def test_check_save_rules():
    with pytest.raises(R.ReceiptError, match="arriverà dalla banca"):
        R.check_save({"paid_with": "elettronico"})
    with pytest.raises(R.ReceiptError, match="Conferma"):
        R.check_save({"paid_with": "sconosciuto"})
    info = R.check_save({"paid_with": "sconosciuto", "cash_confirmed": True, "vat": "123", "merchant": "Ferramenta Prova di Bianchi Luca",
                         "note": "C.F. cliente RSSMRA80A01H501U carta 4539 1488 0343 6467"})
    assert info["vat"] is None and info["merchant"] == "Ferramenta Prova"
    assert "RSSMRA" not in info["note"] and "4539" not in info["note"]
