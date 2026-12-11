"""Giroconti tra conti bancari propri seguiti dall'app (es. conto personale → conto di famiglia).

Lo stesso spostamento arriva due volte: come uscita da un conto e come entrata sull'altro. Non è né una spesa né
un'entrata: le due righe vengono collegate (stesso transfer_group) e diventano trasferimenti, come i prelievi ATM.

Una coppia è riconosciuta se: conti bancari attivi diversi, stesso importo con segno opposto, date contabili a non
più di 3 giorni, e
 - le due descrizioni riportano lo stesso codice bonifico della banca («BON. IST. A1076…»): prova certa; oppure
 - manca il codice in una delle due, entrambe parlano di giroconto e non c'è nessun'altra riga compatibile.
Con due codici diversi non si collega mai (es. due bonifici uguali nello stesso giorno da persone diverse).
I movimenti con una categoria scelta a mano non vengono toccati, salvo richiesta esplicita (include_manual).
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date

MAX_DAYS = 3
REF_RE = re.compile(r"\bBON\.?\s*(?:IST|SEPA)\.?\s+([A-Z0-9]{14,})", re.I)
GIRO_RE = re.compile(r"giroc", re.I)


@dataclass
class Pair:
    out_id: int
    in_id: int
    amount_cents: int        # positivo
    out_account_id: int
    in_account_id: int
    out_date: str
    in_date: str
    by: str                  # «codice» (stesso codice bonifico) | «unico» (unica riga compatibile)
    manual: bool             # almeno una delle due righe ha una categoria scelta a mano


def _ref(row) -> str | None:
    m = REF_RE.search(row["description_raw"] or "")
    return m.group(1).upper() if m else None


def _is_giro(row) -> bool:
    return bool(GIRO_RE.search((row["description_raw"] or "") + " " + (row["bank_category"] or "")))


def _days(a, b) -> int:
    return abs((date.fromisoformat(a["booking_date"]) - date.fromisoformat(b["booking_date"])).days)


def find_pairs(conn: sqlite3.Connection, include_manual: bool = False) -> list[Pair]:
    """Coppie uscita/entrata non ancora collegate. Non modifica nulla."""
    rows = conn.execute(
        "SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.description_raw, t.bank_category, t.category_source"
        " FROM transactions t JOIN accounts a ON a.id = t.account_id"
        " WHERE a.kind = 'bank' AND a.is_active = 1 AND t.kind IN ('expense','income') AND t.amount_cents != 0"
        " AND t.source NOT IN ('system','reconcile') AND t.transfer_group IS NULL"
        + ("" if include_manual else " AND t.category_source != 'user'") +
        " ORDER BY t.booking_date, t.id").fetchall()
    if len({r["account_id"] for r in rows}) < 2:
        return []
    outs = [r for r in rows if r["amount_cents"] < 0]
    ins_by_amount: dict[int, list] = {}
    for r in rows:
        if r["amount_cents"] > 0:
            ins_by_amount.setdefault(r["amount_cents"], []).append(r)

    def compatible(o, i) -> bool:
        return i["account_id"] != o["account_id"] and _days(o, i) <= MAX_DAYS

    used: set[int] = set()
    pairs: list[Pair] = []

    def add(o, i, by):
        used.update((o["id"], i["id"]))
        pairs.append(Pair(o["id"], i["id"], i["amount_cents"], o["account_id"], i["account_id"], o["booking_date"],
                          i["booking_date"], by, "user" in (o["category_source"], i["category_source"])))

    # 1) stesso codice bonifico nelle due descrizioni
    for o in outs:
        ro = _ref(o)
        if not ro:
            continue
        for i in ins_by_amount.get(-o["amount_cents"], []):
            if i["id"] not in used and compatible(o, i) and _ref(i) == ro:
                add(o, i, "codice")
                break
    # 2) senza codice in almeno una delle due: solo se entrambe sono giroconti e l'abbinamento è l'unico possibile
    for o in outs:
        if o["id"] in used or not _is_giro(o):
            continue
        ro = _ref(o)
        cands = [i for i in ins_by_amount.get(-o["amount_cents"], [])
                 if i["id"] not in used and compatible(o, i) and _is_giro(i) and not (ro and _ref(i))]
        if len(cands) != 1:
            continue
        i = cands[0]
        ri = _ref(i)
        rivals = [x for x in outs if x["id"] not in used and x["id"] != o["id"] and x["amount_cents"] == o["amount_cents"]
                  and compatible(x, i) and _is_giro(x) and not (ri and _ref(x))]
        if not rivals:
            add(o, i, "unico")
    return sorted(pairs, key=lambda p: (p.out_date, p.out_id))


def apply_pairs(conn: sqlite3.Connection, pairs: list[Pair]) -> int:
    """Collega le coppie: le due righe diventano trasferimenti. Da chiamare in una transazione."""
    from budget.core.transactions import _update_tx, audit, category_by_slug, get_tx, resolve_review
    cat = category_by_slug(conn, "trasferimento")
    for p in pairs:
        group = uuid.uuid4().hex
        for tx_id in (p.out_id, p.in_id):
            before = get_tx(conn, tx_id)
            _update_tx(conn, tx_id, kind="transfer", transfer_group=group, category_id=cat, category_source="system",
                       rule_id=None, needs_review=0)
            resolve_review(conn, "tx_category", tx_id, "giroconto tra conti")
            audit(conn, "transaction", tx_id, "pair_transfer",
                  {"category_id": before["category_id"], "kind": before["kind"], "category_source": before["category_source"],
                   "rule_id": before["rule_id"], "needs_review": before["needs_review"]},
                  {"kind": "transfer", "transfer_group": group, "pair": p.in_id if tx_id == p.out_id else p.out_id})
    return len(pairs)


def pair_own_transfers(conn: sqlite3.Connection) -> int:
    """Riconoscimento automatico (dopo ogni sincronizzazione o importazione): mai sulle scelte fatte a mano."""
    return apply_pairs(conn, find_pairs(conn))
