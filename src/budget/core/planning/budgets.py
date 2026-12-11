"""Budget mensili per categoria (principale o sottocategoria), con avvisi all'80% e al 100%.

Un budget vale dal mese indicato (valid_from) finché non ne viene impostato uno più recente;
importo 0 = budget rimosso da quel mese. account_id 0 = spesa su tutti i conti.
La spesa è netta: i rimborsi nella stessa categoria la riducono; i trasferimenti sono esclusi.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from budget.core.money import format_eur
from budget.core.ports import Message
from budget.core.reports.queries import month_bounds, month_label

THRESHOLDS = (80, 100)


class BudgetError(ValueError):
    pass


@dataclass
class BudgetStatus:
    budget_id: int
    category_id: int
    category: str
    account_id: int
    account: str | None
    limit_cents: int
    spent_cents: int

    @property
    def pct(self) -> int:
        return int(self.spent_cents * 100 / self.limit_cents) if self.limit_cents else 0

    @property
    def left_cents(self) -> int:
        return self.limit_cents - self.spent_cents

    @property
    def level(self) -> str:
        p = self.pct
        return "over" if p >= 100 else ("warn" if p >= 80 else "ok")


def set_budget(conn: sqlite3.Connection, category_id: int, amount_cents: int, valid_from: str,
               account_id: int = 0) -> None:
    cat = conn.execute("SELECT kind FROM categories WHERE id=?", (category_id,)).fetchone()
    if not cat:
        raise BudgetError("categoria inesistente")
    if cat["kind"] != "expense":
        raise BudgetError("i budget si impostano solo sulle categorie di spesa")
    from budget.core.off_totals import is_off_totals
    if is_off_totals(conn, category_id):
        raise BudgetError("questa categoria è fuori dai totali: non può avere un budget")
    if amount_cents < 0:
        raise BudgetError("importo negativo")
    month_bounds(valid_from)  # valida AAAA-MM
    conn.execute(
        "INSERT INTO budgets(category_id, account_id, valid_from, amount_cents) VALUES (?,?,?,?)"
        " ON CONFLICT(category_id, account_id, valid_from) DO UPDATE SET amount_cents=excluded.amount_cents",
        (category_id, account_id or 0, valid_from, amount_cents))


def _spent(conn: sqlite3.Connection, category_id: int, account_id: int, month: str) -> int:
    start, end = month_bounds(month)
    from budget.core.cards import exclude_cards_sql
    from budget.core.off_totals import off_totals_sql
    acc = " AND t.account_id = ?" if account_id else exclude_cards_sql("t")
    row = conn.execute(
        "SELECT COALESCE(-SUM(t.amount_cents), 0) FROM transactions t JOIN categories c ON c.id = t.category_id"
        " WHERE t.kind != 'transfer' AND t.booking_date >= ? AND t.booking_date < ?"
        " AND (c.id = ? OR c.parent_id = ?)" + off_totals_sql("t") + acc,
        (start, end, category_id, category_id, *([account_id] if account_id else []))).fetchone()
    return max(0, row[0])


def budget_status(conn: sqlite3.Connection, month: str, account_id: int | None = None) -> list[BudgetStatus]:
    """Budget in vigore nel mese. Con account_id: quelli di quel conto + quelli su tutti i conti."""
    rows = conn.execute(
        "SELECT b.* FROM budgets b WHERE b.valid_from <= ? AND b.valid_from = ("
        "  SELECT MAX(b2.valid_from) FROM budgets b2 WHERE b2.category_id=b.category_id"
        "  AND b2.account_id=b.account_id AND b2.valid_from <= ?)", (month, month)).fetchall()
    out = []
    for b in rows:
        if b["amount_cents"] == 0:
            continue
        if account_id and b["account_id"] not in (0, account_id):
            continue
        cat = conn.execute(
            "SELECT CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END n"
            " FROM categories c LEFT JOIN categories p ON p.id=c.parent_id WHERE c.id=?", (b["category_id"],)).fetchone()
        acc = conn.execute("SELECT name FROM accounts WHERE id=?", (b["account_id"],)).fetchone()
        out.append(BudgetStatus(b["id"], b["category_id"], cat["n"], b["account_id"], acc["name"] if acc else None,
                                b["amount_cents"], _spent(conn, b["category_id"], b["account_id"], month)))
    return sorted(out, key=lambda x: (-x.pct, x.category))


def budget_messages(conn: sqlite3.Connection, month: str, link: str) -> list[Message]:
    msgs = []
    for st in budget_status(conn, month):
        hit = [t for t in THRESHOLDS if st.pct >= t]
        if not hit:
            continue
        t = max(hit)
        where = f" ({st.account})" if st.account else ""
        if t >= 100:
            title = f"Budget superato: {st.category}{where}"
            body = (f"{month_label(month)}: speso {format_eur(st.spent_cents)} su {format_eur(st.limit_cents)} "
                    f"({st.pct}%), {format_eur(-st.left_cents)} oltre il budget.")
        else:
            title = f"Budget all'{t}%: {st.category}{where}"
            body = (f"{month_label(month)}: speso {format_eur(st.spent_cents)} su {format_eur(st.limit_cents)} "
                    f"({st.pct}%), restano {format_eur(st.left_cents)}.")
        msgs.append(Message(kind="budget", title=title, body=body, link=link,
                            minimal=f"Budget {st.category}: soglia del {t}% raggiunta.",
                            dedup_key=f"budget:{st.budget_id}:{month}:{t}"))
    return msgs
