"""Importi in centesimi interi. Parsing di formati italiani ("1.234,56", "12,50", "-52.1")."""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


class AmountError(ValueError):
    pass


def euros_to_cents(value: int | float | Decimal | str) -> int:
    if isinstance(value, str):
        return parse_amount(value)
    try:
        d = Decimal(str(value))
    except InvalidOperation as exc:
        raise AmountError(f"importo non valido: {value!r}") from exc
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_amount(text: str) -> int:
    s = (text or "").strip().replace("€", "").replace("EUR", "").replace(" ", "").replace(" ", "")
    if not s:
        raise AmountError("importo vuoto")
    sign = 1
    if s[0] in "+-":
        sign = -1 if s[0] == "-" else 1
        s = s[1:]
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        if s.count(",") > 1:
            raise AmountError(f"importo non valido: {text!r}")
        s = s.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")  # "1.234" = milleduecentotrentaquattro
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        raise AmountError(f"importo non valido: {text!r}")
    d = Decimal(s)
    return sign * int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_eur(cents: int | None, with_symbol: bool = True, signed: bool = False) -> str:
    if cents is None:
        return ""
    sign = "-" if cents < 0 else ("+" if signed and cents > 0 else "")
    c = abs(int(cents))
    euros = f"{c // 100:,}".replace(",", ".")
    out = f"{sign}{euros},{c % 100:02d}"
    return f"{out} €" if with_symbol else out
