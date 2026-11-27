"""Fixture con dati INTERAMENTE FINTI. Nessun dato reale nei test."""
from __future__ import annotations

import io
from datetime import datetime

import pytest

from budget.core.db import migrate as mig
from budget.core.db.connection import connect

# IBAN di esempio pubblico (non appartiene a nessuno)
FAKE_IBAN = "IT60X0542811101000000123456"
OTHER_IBAN = "IT02L1234512345123456789012"


def pos(day: str, merchant: str, amount: float) -> tuple:
    return (day, day, "Pagam. Mastercard/Maestro",
            f"Pag.pos mastercard. Data {day[8:10]}/{day[5:7]}/{day[2:4]} Ora 12.30 Loc.paese Finto "
            f"Esercente  : {merchant} Imp.in Div.orig -{abs(amount):.2f} Com. E. 0.00 N.carta: 12345678",
            amount)


def atm(day: str, withdrawn: float, fee: float) -> tuple:
    return (day, day, "Prelevamento contante Mastercard da Atm",
            f"Prel.cont.mastercard. Data {day[8:10]}/{day[5:7]}/{day[2:4]} Ora 07.41 Loc.paese Finto "
            f"Banca : Banca Finta Spa Imp.in Div.orig -{withdrawn:.2f} Com. E. -{fee:.2f} N.carta: 12345678",
            -(withdrawn + fee))


def sdd(day: str, creditor: str, amount: float) -> tuple:
    return (day, day, "Addebito Incasso Direct Debit",
            f"Addebito diretto. Addebito Sdd N. 111222333 A Favore {creditor} Codice Mandato ABC123 "
            f"Importo {abs(amount):.2f} Commissioni 0,00 Spese 0,00", amount)


def bonifico_in(day: str, ordinante: str, reason: str, amount: float) -> tuple:
    return (day, day, "Bonifico a tuo favore",
            f"Bonifico per ordine/conto. Bon. Sepa 000111 Ord: {ordinante} Bic: FAKEITMMXXX "
            f"Ind:via Finta 1 Inf:ee: 123 Ri: {reason} Caus: Cash", amount)


def stipendio(day: str, amount: float) -> tuple:
    return (day, day, "Accredito Emolumenti Da Altro Istituto",
            "Accredito emolumenti. Ord: Azienda Finta Srl Bic: FAKEITMMXXX Ri: Stipendio", amount)


DEFAULT_LINES = [
    pos("2026-03-02", "Supermercato Esselunga Finto", -45.20),
    pos("2026-03-02", "Bar Del Corso Finto", -1.50),
    pos("2026-03-02", "Bar Del Corso Finto", -1.50),       # identico: deve restare distinto
    atm("2026-03-05", 50.00, 2.10),
    sdd("2026-03-10", "Paypal Europe S.a.r.l. Et Cie S.c.a", -10.99),
    bonifico_in("2026-03-12", "Mario Rossi Finto", "Rimborso cena", 30.00),
    stipendio("2026-03-27", 1500.00),
    pos("2026-03-28", "Negozio Sconosciuto Xyz", -20.00),
]


def build_mps_xlsx(lines=None, iban: str = FAKE_IBAN, initial: float = 1000.00,
                   as_of: str = "31/03/26", booked: float | None = None) -> bytes:
    from openpyxl import Workbook

    lines = DEFAULT_LINES if lines is None else lines
    total = round(sum(l[4] for l in lines), 2)
    final = round(initial + total, 2) if booked is None else booked
    wb = Workbook()
    ws = wb.active
    ws.title = "Movimenti"
    for _ in range(3):
        ws.append([None] * 7)
    ws.append([None] * 6 + ["Lista movimenti"])
    ws.append([None] * 6 + [f"Dati al {as_of} alle 06:15"])
    for _ in range(4):
        ws.append([None] * 7)
    ws.append([None, "Conto", None, "0000 99999", None, None, None])
    ws.append([None, "Di", None, "INTESTATARIO FINTO", None, None, None])
    ws.append([None, "IBAN", None, iban, "Periodo", None, "Ultimi 3 mesi"])
    ws.append([None, "Saldo Disponibile (€)", None, final, "Movimenti", None, "Tutti i movimenti"])
    ws.append([None, "Non contabilizzati (€)", None, 0.0, "Causale", None, "Tutte le causali"])
    ws.append([None, "Saldo contabile (€)", None, final, "Importo", None, "Tutti gli importi"])
    ws.append([None, "Saldo Iniziale (€)", None, initial, "", None, None])
    ws.append([None, "Saldo Finale (€)", None, final, None, None, None])
    ws.append([None] * 7)
    ws.append([None, "DATA CONT.", "DATA VAL.", "CAUSALE", "DESCRIZIONE", "", "IMPORTO(€)"])
    for booking, value, cat, desc, amount in sorted(lines, key=lambda l: l[0], reverse=True):
        ws.append([None, datetime.fromisoformat(booking), datetime.fromisoformat(value), cat, desc, " ", amount])
    ws.append([None, None, None, None, "Totale (€)", None, total])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def conn():
    c = connect(":memory:")
    mig.migrate(c)
    yield c
    c.close()


@pytest.fixture
def xlsx_bytes():
    return build_mps_xlsx()
