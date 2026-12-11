"""Riepiloghi settimanali e mensili (testo + HTML semplice) per email o altri canali."""
from __future__ import annotations
from budget.core.cards import exclude_cards_sql
from budget.core.off_totals import off_totals_sql

import sqlite3
from datetime import date, timedelta
from html import escape

from budget.core.accounts import balances
from budget.core.money import format_eur
from budget.core.planning.budgets import budget_status
from budget.core.ports import Message
from budget.core.reports.queries import month_bounds, month_label, review_count


def _period_totals(conn: sqlite3.Connection, start: date, end: date) -> tuple[int, int, list[tuple[str, int]]]:
    q = ("SELECT SUM(CASE WHEN amount_cents>0 AND kind!='adjustment' THEN amount_cents ELSE 0 END) inc,"
         " SUM(CASE WHEN amount_cents<0 THEN -amount_cents ELSE 0 END) exp FROM transactions"
         " WHERE kind!='transfer' AND booking_date>=? AND booking_date<?" + off_totals_sql("") + exclude_cards_sql(""))
    r = conn.execute(q, (start.isoformat(), end.isoformat())).fetchone()
    cats = conn.execute(
        "SELECT COALESCE(p.name, c.name, 'Senza categoria') n, -SUM(t.amount_cents) s FROM transactions t"
        " LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id"
        " WHERE t.kind!='transfer' AND t.amount_cents<0 AND t.booking_date>=? AND t.booking_date<?"
        + off_totals_sql("t") + exclude_cards_sql("t") + " GROUP BY n ORDER BY s DESC LIMIT 5", (start.isoformat(), end.isoformat())).fetchall()
    return r["inc"] or 0, r["exp"] or 0, [(c["n"], c["s"]) for c in cats]


def build_summary(conn: sqlite3.Connection, kind: str, today: date, link: str) -> tuple[Message, str]:
    """kind: 'weekly' (settimana precedente, lun-dom) o 'monthly' (mese precedente)."""
    if kind == "weekly":
        end = today - timedelta(days=today.weekday())        # lunedì di questa settimana (escluso)
        start = end - timedelta(days=7)
        label = f"settimana {start:%d/%m} – {(end - timedelta(days=1)):%d/%m/%Y}"
        month_for_budget = (end - timedelta(days=1)).strftime("%Y-%m")
    else:
        first = today.replace(day=1)
        prev_last = first - timedelta(days=1)
        ym = prev_last.strftime("%Y-%m")
        s, e = month_bounds(ym)
        start, end = date.fromisoformat(s), date.fromisoformat(e)
        label = month_label(ym)
        month_for_budget = ym
    inc, exp, cats = _period_totals(conn, start, end)
    lines = [f"Riepilogo {label}", "",
             f"Entrate: {format_eur(inc)}", f"Uscite: {format_eur(exp)}", f"Saldo del periodo: {format_eur(inc - exp, signed=True)}", ""]
    if cats:
        lines.append("Dove sono andati i soldi:")
        lines += [f"  · {n}: {format_eur(v)}" for n, v in cats]
        lines.append("")
    bst = [b for b in budget_status(conn, month_for_budget) if b.pct >= 80]
    if bst:
        lines.append("Budget da tenere d'occhio:")
        lines += [f"  · {b.category}: {format_eur(b.spent_cents)} su {format_eur(b.limit_cents)} ({b.pct}%)" for b in bst]
        lines.append("")
    lines.append("Saldi:")
    lines += [f"  · {b.name}: {format_eur(b.balance_cents)}" for b in balances(conn, as_of=today)]
    rv = review_count(conn)
    if rv:
        lines += ["", f"Movimenti da rivedere: {rv}"]
    body = "\n".join(lines)
    html = "<div style=\"font-family:system-ui,-apple-system,sans-serif\">" + "".join(
        f"<p style=\"margin:2px 0\">{escape(l) or '&nbsp;'}</p>" for l in lines) + f"<p><a href=\"{escape(link)}\">Apri la dashboard</a></p></div>"
    title = f"Riepilogo {'settimanale' if kind == 'weekly' else 'mensile'}: {label}"
    return Message(kind=f"summary_{kind}", title=title, body=body, link=link,
                   minimal=f"Budget: riepilogo {'settimanale' if kind == 'weekly' else 'mensile'} disponibile.",
                   dedup_key=f"summary:{kind}:{start.isoformat()}"), html
