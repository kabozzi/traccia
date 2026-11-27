import logging

import pytest

from budget.core.masking import mask_iban, mask_sensitive_text, redact_text
from budget.core.money import AmountError, euros_to_cents, format_eur, parse_amount
from budget.logging_setup import RedactingFilter
from tests.conftest import FAKE_IBAN


@pytest.mark.parametrize("text,cents", [
    ("12,50", 1250), ("12.50", 1250), ("1.234,56", 123456), ("1,234.56", 123456),
    ("-52.1", -5210), ("+50", 5000), ("1.234", 123400), ("0,99 €", 99), ("  7 ", 700),
])
def test_parse_amount(text, cents):
    assert parse_amount(text) == cents


@pytest.mark.parametrize("bad", ["", "abc", "1,2,3", "12,5x"])
def test_parse_amount_invalid(bad):
    with pytest.raises(AmountError):
        parse_amount(bad)


def test_euros_to_cents_float_rounding():
    assert euros_to_cents(-52.1) == -5210
    assert euros_to_cents(0.1 + 0.2) == 30


def test_format_eur():
    assert format_eur(123456) == "1.234,56 €"
    assert format_eur(-5210) == "-52,10 €"
    assert format_eur(5000, signed=True) == "+50,00 €"


def test_mask_iban():
    assert mask_iban(FAKE_IBAN) == "IT** **** 3456"
    assert FAKE_IBAN not in mask_sensitive_text(f"Iban {FAKE_IBAN} Comm.")
    # IBAN scritto con maiuscole/minuscole miste come nelle descrizioni MPS
    assert "123456" not in mask_sensitive_text("A Favore Tizio Iban It60x0542811101000000123456 Comm.")


def test_mask_card():
    out = mask_sensitive_text("Com. E. 0.00 N.carta: 12345678")
    assert "12345678" not in out and "****5678" in out
    assert "4111111111111111" not in mask_sensitive_text("pan 4111111111111111")


def test_redact_secrets():
    out = redact_text("token=abcdefghijklmnop password: hunter2hunter2 Authorization: Bearer xyzxyzxyzxyz")
    assert "abcdefghijklmnop" not in out and "hunter2hunter2" not in out and "xyzxyzxyzxyz" not in out


def test_logging_filter_redacts(caplog):
    logger = logging.getLogger("test.redact")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="test.redact"):
        logger.info("conto %s token=%s", FAKE_IBAN, "supersegretissimo")
    assert FAKE_IBAN not in caplog.text and "supersegretissimo" not in caplog.text
