from datetime import date

import pytest

from budget.core.cash.text_parser import CashParseError, parse_cash_text

TODAY = date(2026, 11, 27)  # venerdì


@pytest.mark.parametrize("text,cents,desc,day", [
    ("12,50 caffè", -1250, "Caffè", TODAY),
    ("40 benzina ieri", -4000, "Benzina", date(2026, 11, 26)),
    ("+50 rimborso", 5000, "Rimborso", TODAY),
    ("caffè 1,20 €", -120, "Caffè", TODAY),
    ("12 euro e 50 pranzo", -1250, "Pranzo", TODAY),
    ("pizza 25 sabato", -2500, "Pizza", date(2026, 11, 21)),
    ("spesa 34,80 il 3/11", -3480, "Spesa", date(2026, 11, 3)),
    ("ho speso 3.10 per il giornale", -310, "Il giornale", TODAY),
    ("Entrata 20 regalo nonna", 2000, "Regalo nonna", TODAY),
    ("mercato 15 l'altro ieri", -1500, "Mercato", date(2026, 11, 25)),
    ("parrucchiere 18 il 30", -1800, "Parrucchiere", date(2026, 10, 30)),
    ("cena 1.234,50 il 2 novembre", -123450, "Cena", date(2026, 11, 2)),
    ("15", -1500, "Spesa in contanti", TODAY),
])
def test_parse(text, cents, desc, day):
    r = parse_cash_text(text, TODAY)
    assert (r.amount_cents, r.description, r.on_date) == (cents, desc, day)


def test_future_day_month_goes_to_last_year():
    assert parse_cash_text("regalo 10 il 24/12", TODAY).on_date == date(2025, 12, 24)


@pytest.mark.parametrize("bad", ["", "caffè", "0 caffè", "x" * 400])
def test_invalid(bad):
    with pytest.raises(CashParseError):
        parse_cash_text(bad, TODAY)
