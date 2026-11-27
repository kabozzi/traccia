"""Grafici SVG generati lato server (nessuna libreria JS esterna, compatibile con CSP rigida).

Specifiche: barre sottili con estremità dati arrotondata 4px ancorata alla base, 2px di
spazio tra barre adiacenti, griglia a linea sottile, colori per ruolo via CSS
(--series-1 entrate, --series-2 uscite), tooltip al passaggio tramite data-tip.
"""
from __future__ import annotations

import math
from html import escape

from budget.core.money import format_eur
from budget.core.reports.queries import MonthTotals, month_label


def _nice_max(v: int) -> int:
    if v <= 0:
        return 10000
    exp = 10 ** int(math.floor(math.log10(v)))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * exp:
            return int(m * exp)
    return int(10 * exp)


def _bar_path(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    """Rettangolo con soli angoli superiori arrotondati (estremità dati)."""
    if h <= 0:
        return ""
    r = min(r, w / 2, h)
    return (f"M{x:.1f},{y + h:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
            f"H{x + w - r:.1f} Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} V{y + h:.1f} Z")


def _short_eur(cents: int) -> str:
    e = cents / 100
    if abs(e) >= 1000:
        return f"{e / 1000:.1f}k €".replace(".", ",").replace(",0k", "k")
    return f"{e:.0f} €"


def income_expense_svg(data: list[MonthTotals], width: int = 760, height: int = 260,
                       link_base: str | None = None, current: str | None = None) -> str:
    """link_base: se dato, ogni mese è un link a link_base + "AAAA-MM" (es. "/?month=")."""
    left, right, top, bottom = 56, 8, 12, 28
    pw, ph = width - left - right, height - top - bottom
    vmax = _nice_max(max([max(d.income_cents, d.expense_cents) for d in data] + [0]))
    n = max(len(data), 1)
    group = pw / n
    bar_w = max(4.0, min(18.0, (group - 10) / 2 - 1))
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="Entrate e uscite per mese">']
    for i in range(5):
        v = vmax * i / 4
        y = top + ph - ph * i / 4
        cls = "axis" if i == 0 else "grid"
        parts.append(f'<line class="{cls}" x1="{left}" x2="{width - right}" y1="{y:.1f}" y2="{y:.1f}"/>')
        parts.append(f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{_short_eur(int(v))}</text>')
    for i, d in enumerate(data):
        gx = left + group * i
        cx = gx + group / 2
        if d.month == current:   # sfondo del mese selezionato, sotto le barre
            parts.append(f'<rect class="curmonth" x="{gx + 2:.1f}" y="{top}" width="{group - 4:.1f}" height="{ph}"/>')
        for j, (val, cls) in enumerate(((d.income_cents, "s1"), (d.expense_cents, "s2"))):
            h = ph * val / vmax
            x = cx - bar_w - 1 if j == 0 else cx + 1   # 2px di spazio tra le barre
            path = _bar_path(x, top + ph - h, bar_w, h)
            if path:
                parts.append(f'<path class="{cls}" d="{path}"/>')
        tip = (f"{month_label(d.month)} · Entrate {format_eur(d.income_cents)} · "
               f"Uscite {format_eur(d.expense_cents)} · Saldo {format_eur(d.net_cents, signed=True)}")
        is_cur = d.month == current
        hit = (f'<rect class="hit" x="{gx:.1f}" y="{top}" width="{group:.1f}" height="{ph + bottom}" '
               f'data-tip="{escape(tip)}"/>')
        label = (f'<text class="tick{" cur" if is_cur else ""}" x="{cx:.1f}" y="{height - 8}" text-anchor="middle">'
                 f'{escape(month_label(d.month))}</text>')
        if link_base is not None:
            href = escape(f"{link_base}{d.month}")
            parts.append(f'<a href="{href}" aria-label="{escape(month_label(d.month))}">{label}{hit}</a>')
        else:
            parts.append(label + hit)
    parts.append("</svg>")
    return "".join(parts)
