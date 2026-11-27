"""Parser dell'export "Lista movimenti" del Digital Banking MPS (XLSX; CSV con le stesse colonne).

Struttura osservata nell'XLSX:
  - blocco intestazione con etichette in colonna B e valori in colonna D
    (Conto, IBAN, Saldo Disponibile, Saldo contabile, Saldo Iniziale, Saldo Finale)
    e "Dati al gg/mm/aa alle hh:mm";
  - riga di intestazione tabella: DATA CONT. | DATA VAL. | CAUSALE | DESCRIZIONE | | IMPORTO(€);
  - riga finale "Totale (€)".
Il nome dell'intestatario NON viene letto né salvato.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from budget.core.money import AmountError, euros_to_cents, parse_amount


class ParseError(ValueError):
    pass


@dataclass
class ParsedLine:
    row_number: int
    booking_date: date
    value_date: date | None
    bank_category: str
    description: str
    amount_cents: int


@dataclass
class ParsedStatement:
    format: str
    account_number: str | None = None
    iban: str | None = None          # solo in memoria: viene salvato hash + mascherato
    as_of: date | None = None
    balance_available_cents: int | None = None
    balance_booked_cents: int | None = None
    balance_initial_cents: int | None = None
    balance_final_cents: int | None = None
    lines: list[ParsedLine] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def period(self) -> tuple[date | None, date | None]:
        if not self.lines:
            return None, None
        ds = [ln.booking_date for ln in self.lines]
        return min(ds), max(ds)


HEADER_KEYS = {
    "data cont.": "booking", "data contabile": "booking",
    "data val.": "value", "data valuta": "value",
    "causale": "category",
    "descrizione": "description",
    "importo(€)": "amount", "importo (€)": "amount", "importo": "amount",
}
LABELS = {
    "conto": "account_number",
    "iban": "iban",
    "saldo disponibile (€)": "balance_available_cents",
    "saldo contabile (€)": "balance_booked_cents",
    "saldo iniziale (€)": "balance_initial_cents",
    "saldo finale (€)": "balance_final_cents",
}
AS_OF_RE = re.compile(r"dati al\s+(\d{1,2}/\d{1,2}/\d{2,4})", re.I)


def _norm(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""


def _to_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ParseError(f"data non riconosciuta: {s!r}")


def _to_cents(v) -> int:
    if isinstance(v, (int, float)):
        return euros_to_cents(v)
    return parse_amount(str(v))


def _parse_rows(rows: list[tuple], fmt: str) -> ParsedStatement:
    st = ParsedStatement(format=fmt)
    header_idx = None
    colmap: dict[str, int] = {}
    for i, row in enumerate(rows):
        cells = [_norm(c) for c in row]
        found = {HEADER_KEYS[c]: j for j, c in enumerate(cells) if c in HEADER_KEYS}
        if {"booking", "description", "amount"} <= set(found):
            header_idx, colmap = i, found
            break
        # blocco intestazione: etichetta seguita dal primo valore non vuoto
        for j, c in enumerate(cells):
            if c in LABELS:
                val = next((row[k] for k in range(j + 1, len(row)) if row[k] not in (None, "")), None)
                attr = LABELS[c]
                if val is None:
                    continue
                if attr.endswith("_cents"):
                    try:
                        setattr(st, attr, _to_cents(val))
                    except AmountError:
                        st.warnings.append(f"saldo non leggibile: {c}")
                else:
                    setattr(st, attr, re.sub(r"\s+", "", str(val)) if attr == "iban" else str(val).strip())
            m = AS_OF_RE.search(c)
            if m:
                st.as_of = _to_date(m.group(1))
    if header_idx is None:
        raise ParseError("intestazione della tabella movimenti non trovata (DATA CONT./DESCRIZIONE/IMPORTO)")

    total_declared = None
    for i in range(header_idx + 1, len(rows)):
        row = rows[i]
        get = lambda k: row[colmap[k]] if k in colmap and colmap[k] < len(row) else None  # noqa: E731
        desc = get("description")
        if _norm(desc).startswith("totale"):
            try:
                total_declared = _to_cents(get("amount"))
            except (AmountError, TypeError):
                pass
            break
        if all(c in (None, "") for c in row):
            continue
        try:
            booking = _to_date(get("booking"))
            if booking is None:
                continue
            st.lines.append(ParsedLine(
                row_number=i + 1,
                booking_date=booking,
                value_date=_to_date(get("value")),
                bank_category=str(get("category") or "").strip(),
                description=str(desc or "").strip(),
                amount_cents=_to_cents(get("amount")),
            ))
        except (ParseError, AmountError) as exc:
            st.errors.append(f"riga {i + 1}: {exc}")

    total = sum(ln.amount_cents for ln in st.lines)
    if total_declared is not None and total_declared != total and not st.errors:
        st.warnings.append("il totale del file non coincide con la somma delle righe")
    if (st.balance_initial_cents is not None and st.balance_final_cents is not None and not st.errors
            and st.balance_initial_cents + total != st.balance_final_cents):
        st.warnings.append("saldo iniziale + movimenti ≠ saldo finale: il file potrebbe essere incompleto")
    if st.as_of is None and st.lines:
        st.as_of = max(ln.booking_date for ln in st.lines)
    return st


def parse_xlsx(data: bytes) -> ParsedStatement:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError("file Excel non leggibile") from exc
    ws = wb.worksheets[0]
    # l'export MPS dichiara dimensioni del foglio errate: in read_only verrebbero troncate le righe
    ws.reset_dimensions()
    rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    return _parse_rows(rows, "mps_xlsx")


def parse_csv(data: bytes) -> ParsedStatement:
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";"
    rows = [tuple(r) for r in csv.reader(io.StringIO(text), dialect)]
    return _parse_rows(rows, "mps_csv")


def parse_file(path: Path | None = None, data: bytes | None = None, filename: str = "") -> ParsedStatement:
    if data is None:
        assert path is not None
        data = path.read_bytes()
        filename = filename or path.name
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        return parse_xlsx(data)
    if name.endswith((".csv", ".txt")):
        return parse_csv(data)
    raise ParseError("formato non supportato: usa .xlsx o .csv esportati da MPS")
