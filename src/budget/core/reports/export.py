"""Esportazione di qualsiasi vista in CSV (Excel italiano: ';' e virgola decimale) o XLSX."""
from __future__ import annotations

import csv
import io
from decimal import Decimal


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value  # evita l'esecuzione di formule in Excel
    return value


def to_csv(columns: list[tuple[str, str]], rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL)
    w.writerow([label for _, label in columns])
    for r in rows:
        out = []
        for key, _ in columns:
            v = r.get(key)
            if isinstance(v, Decimal):
                out.append(f"{v:.2f}".replace(".", ","))
            else:
                out.append(_cell(v))
        w.writerow(out)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def to_xlsx(columns: list[tuple[str, str]], rows: list[dict], sheet: str = "Dati") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    ws.append([label for _, label in columns])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([float(v) if isinstance(v, Decimal) else _cell(v) for v in (r.get(k) for k, _ in columns)])
    for idx, (key, _) in enumerate(columns, start=1):
        if key == "amount":
            for row in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
                row[0].number_format = '#,##0.00 "€";-#,##0.00 "€"'
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def prepare_tx_rows(rows: list[dict]) -> list[dict]:
    kinds = {"expense": "uscita", "income": "entrata", "transfer": "trasferimento", "adjustment": "rettifica"}
    out = []
    for r in rows:
        r = dict(r)
        r["amount"] = Decimal(r["amount_cents"]) / 100
        r["kind"] = kinds.get(r["kind"], r["kind"])
        out.append(r)
    return out
