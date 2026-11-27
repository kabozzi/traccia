"""Testo libero per le spese in contanti, anche dettato a Siri.

Esempi: "12,50 caffè", "40 benzina ieri", "+50 rimborso", "caffè 1,20 €",
"12 euro e 50 pranzo", "pizza 25 sabato", "spesa 34,80 il 3/11".
Senza segno = uscita; "+" iniziale (o "entrata"/"incasso") = entrata.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from budget.core.money import AmountError, parse_amount


class CashParseError(ValueError):
    pass


@dataclass
class ParsedCash:
    amount_cents: int        # con segno: negativo = uscita
    description: str
    on_date: date
    date_from_text: bool = False
    warnings: list[str] = field(default_factory=list)


WEEKDAYS = {"lunedi": 0, "lunedì": 0, "martedi": 1, "martedì": 1, "mercoledi": 2, "mercoledì": 2,
            "giovedi": 3, "giovedì": 3, "venerdi": 4, "venerdì": 4, "sabato": 5, "domenica": 6}
MONTHS = {"gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7,
          "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12}
INCOME_WORDS = re.compile(r"^\s*(entrata|incasso|incassato|ricevuto|ricevuti)\b[:\s]*", re.I)
FILLER = re.compile(r"\b(ho speso|speso|spesi|pagato|pagati|per|di|euro|eur)\b|€", re.I)

# "12 euro e 50" / "12 e 50" (Siri) prima del formato numerico normale
SIRI_AMOUNT = re.compile(r"(?<![\d.,])([+-]?)\s*(\d{1,5})\s*(?:euro|€)?\s+e\s+(\d{1,2})\b(?:\s*(?:centesimi|cent))?", re.I)
AMOUNT = re.compile(r"(?<![\w/])([+-]?)\s*(?:€\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?![\d/])\s*(?:€|euro|eur)?", re.I)

DATE_NUM = re.compile(r"\b(?:il\s+)?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", re.I)  # solo "/": "3.10" è un importo
DATE_MONTH = re.compile(r"\b(?:il\s+)?(\d{1,2})\s+(" + "|".join(MONTHS) + r")(?:\s+(\d{4}))?\b", re.I)
DATE_DAY = re.compile(r"\bil\s+(\d{1,2})\b", re.I)
REL = [
    (re.compile(r"\b(l'altro ieri|l altro ieri|altroieri|avantieri)\b", re.I), 2),
    (re.compile(r"\bieri\b", re.I), 1),
    (re.compile(r"\boggi\b", re.I), 0),
]
WEEKDAY_RE = re.compile(r"\b(?:lo\s+scorso\s+|scorso\s+|la\s+scorsa\s+)?(" + "|".join(WEEKDAYS) + r")(?:\s+scors[oa])?\b", re.I)


def _past(d: date, today: date) -> date:
    return d.replace(year=d.year - 1) if d > today + timedelta(days=1) else d


def _extract_date(text: str, today: date) -> tuple[date | None, str]:
    for rx, days in REL:
        if m := rx.search(text):
            return today - timedelta(days=days), text[:m.start()] + " " + text[m.end():]
    if m := WEEKDAY_RE.search(text):
        wd = WEEKDAYS[m.group(1).lower()]
        delta = (today.weekday() - wd) % 7
        return today - timedelta(days=delta), text[:m.start()] + " " + text[m.end():]
    if m := DATE_MONTH.search(text):
        y = int(m.group(3)) if m.group(3) else today.year
        try:
            d = date(y, MONTHS[m.group(2).lower()], int(m.group(1)))
        except ValueError:
            return None, text
        return (d if m.group(3) else _past(d, today)), text[:m.start()] + " " + text[m.end():]
    if m := DATE_NUM.search(text):
        y = m.group(3)
        year = (2000 + int(y) if len(y) == 2 else int(y)) if y else today.year
        try:
            d = date(year, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None, text
        return (d if y else _past(d, today)), text[:m.start()] + " " + text[m.end():]
    if m := DATE_DAY.search(text):
        day = int(m.group(1))
        try:
            d = today.replace(day=day)
        except ValueError:
            return None, text
        if d > today:
            prev = (today.replace(day=1) - timedelta(days=1))
            try:
                d = prev.replace(day=day)
            except ValueError:
                return None, text
        return d, text[:m.start()] + " " + text[m.end():]
    return None, text


def _clean_description(text: str) -> str:
    t = FILLER.sub(" ", text)
    t = re.sub(r"\s+", " ", t).strip(" ,.;:-+")
    return t[:1].upper() + t[1:] if t else ""


def parse_cash_text(text: str, today: date) -> ParsedCash:
    raw = (text or "").strip()
    if not raw:
        raise CashParseError("testo vuoto")
    if len(raw) > 300:
        raise CashParseError("testo troppo lungo")
    work = raw
    income = False
    if m := INCOME_WORDS.match(work):
        income = True
        work = work[m.end():]

    on_date, work = _extract_date(work, today)

    cents = None
    sign = ""
    if m := SIRI_AMOUNT.search(work):
        sign = m.group(1)
        cents = int(m.group(2)) * 100 + int(m.group(3).ljust(2, "0"))
        work = work[:m.start()] + " " + work[m.end():]
    else:
        for m in AMOUNT.finditer(work):
            try:
                cents = parse_amount(m.group(2))
            except AmountError:
                continue
            sign = m.group(1)
            work = work[:m.start()] + " " + work[m.end():]
            break
    if cents is None:
        raise CashParseError("importo non trovato (es. «12,50 caffè»)")
    if cents == 0:
        raise CashParseError("importo pari a zero")
    if sign == "+" or (income and sign != "-"):
        signed = cents
    else:
        signed = -cents

    desc = _clean_description(work)
    out = ParsedCash(signed, desc or ("Entrata in contanti" if signed > 0 else "Spesa in contanti"),
                     on_date or today, date_from_text=on_date is not None)
    if not desc:
        out.warnings.append("descrizione mancante")
    return out
