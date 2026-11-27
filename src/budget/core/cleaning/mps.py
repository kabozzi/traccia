"""Estrazione di esercente/controparte dalle descrizioni MPS (spesso illeggibili)."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from budget.core.masking import mask_sensitive_text

WS = re.compile(r"\s+")


@dataclass
class Cleaned:
    description_clean: str
    merchant: str | None = None
    counterparty: str | None = None
    location: str | None = None
    operation_at: str | None = None
    atm_withdrawn_cents: int | None = None   # importo prelevato (senza commissioni)


def _s(text: str | None) -> str | None:
    if not text:
        return None
    t = WS.sub(" ", text).strip(" .,:;-")
    return t or None


def _title(text: str | None) -> str | None:
    t = _s(text)
    if not t:
        return None
    if t.isupper() or t.islower():
        t = t.title()
    return t


def _op_datetime(desc: str) -> str | None:
    m = re.search(r"Data\s+(\d{2}/\d{2}/\d{2,4})\s+Ora\s+(\d{1,2})[.:](\d{2})", desc, re.I)
    if not m:
        return None
    d = m.group(1)
    fmt = "%d/%m/%y" if len(d) == 8 else "%d/%m/%Y"
    try:
        dt = datetime.strptime(f"{d} {m.group(2)}:{m.group(3)}", f"{fmt} %H:%M")
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M")


def _cents(s: str) -> int:
    return int(round(float(s.replace(",", ".")) * 100))


def clean(bank_category: str, description: str) -> Cleaned:
    desc = WS.sub(" ", description or "").strip()
    cat = (bank_category or "").strip()
    lcat = cat.lower()
    out = Cleaned(description_clean=cat or desc[:80], operation_at=_op_datetime(desc))

    loc = re.search(r"Loc\.\s*(.+?)\s+(?:Esercente|Banca)\s*:", desc, re.I)
    if loc:
        out.location = _title(loc.group(1))

    if m := re.search(r"Esercente\s*:\s*(.+?)\s+Imp\.\s*in\b", desc, re.I):
        out.merchant = _title(m.group(1))
        out.description_clean = out.merchant
    elif re.search(r"prel\.?\s*cont|prelevamento contante|prelievo", desc + " " + lcat, re.I):
        bank = re.search(r"Banca\s*:\s*(.+?)\s+Imp\.\s*in\b", desc, re.I)
        out.counterparty = _s(bank.group(1)) if bank else None
        out.merchant = "Prelievo ATM"
        out.description_clean = "Prelievo ATM" + (f" – {out.location}" if out.location else "")
        if w := re.search(r"Div\.?\s*orig\.?\s*-?\s*(\d+[.,]\d{2})", desc, re.I):
            out.atm_withdrawn_cents = _cents(w.group(1))
    elif m := re.search(r"A Favore\s+(.+?)\s+(?:Codice Mandato|Iban\b|Bic\b|Comm\.)", desc, re.I):
        out.counterparty = _s(m.group(1))
        out.description_clean = f"{cat} – {out.counterparty}" if cat else out.counterparty
    elif m := re.search(r"Ord:\s*(.+?)\s+(?:Bic:|Ind:|Inf:|Ri:)", desc, re.I):
        out.counterparty = _s(m.group(1))
        ri = re.search(r"\bRi:\s*(.+?)(?:\s+Caus:|$)", desc, re.I)
        reason = _s(ri.group(1)) if ri else None
        out.description_clean = f"Bonifico da {out.counterparty}" + (f": {reason}" if reason else "")

    out.description_clean = mask_sensitive_text(out.description_clean)
    if out.counterparty:
        out.counterparty = mask_sensitive_text(out.counterparty)
    return out


def apply_aliases(conn: sqlite3.Connection, cleaned: Cleaned) -> Cleaned:
    """Applica merchant_patterns: rinomina esercente/controparte con nomi leggibili."""
    rows = conn.execute(
        "SELECT pattern, match_type, merchant_name FROM merchant_patterns ORDER BY priority, id"
    ).fetchall()
    for attr in ("merchant", "counterparty"):
        value = getattr(cleaned, attr)
        if not value:
            continue
        for r in rows:
            if _match(r["match_type"], r["pattern"], value):
                if attr == "counterparty" and not cleaned.merchant:
                    cleaned.merchant = r["merchant_name"]
                    if cleaned.description_clean.endswith(value):
                        cleaned.description_clean = cleaned.description_clean[: -len(value)] + r["merchant_name"]
                elif attr == "merchant":
                    cleaned.merchant = r["merchant_name"]
                    cleaned.description_clean = r["merchant_name"]
                break
    return cleaned


def _match(match_type: str, pattern: str, value: str) -> bool:
    v, p = value.lower(), pattern.lower()
    if match_type == "equals":
        return v == p
    if match_type == "starts_with":
        return v.startswith(p)
    if match_type == "regex":
        return re.search(pattern, value, re.I) is not None
    return p in v
