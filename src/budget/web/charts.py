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
    """Etichette dell'asse: per intero sotto i 10.000 € (1.500 €), compatte oltre (12,5k €)."""
    e = cents / 100
    if abs(e) >= 10000:
        return f"{e / 1000:.1f}k €".replace(".", ",").replace(",0k", "k")
    return f"{e:,.0f} €".replace(",", ".")


def income_expense_svg(data: list[MonthTotals], width: int = 760, height: int = 260,
                       link_base: str | None = None, current: str | None = None) -> str:
    """link_base: se dato, ogni mese è un link a link_base + "AAAA-MM" (es. "/?month=")."""
    left, right, top, bottom = 64, 8, 12, 28
    pw, ph = width - left - right, height - top - bottom
    vmax = _nice_max(max([max(d.income_cents, d.expense_cents) for d in data] + [0]))
    n = max(len(data), 1)
    group = pw / n
    bar_w = max(4.0, min(16.0, (group - 16) / 2 - 1))   # barre sottili: il resto dello spazio è aria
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
            parts.append(f'<rect class="curmonth" x="{gx + 4:.1f}" y="{top}" width="{group - 8:.1f}" height="{ph}" rx="6"/>')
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


def donut_svg(slices: list[dict], size: int = 220, hole: float = 0.64) -> str:
    """slices: [{label, cents, slot (1-7 o None=«Altro»), href, tip}]. Spazio di 2px tra le fette (bordo colore
    superficie), dettaglio al passaggio, ogni fetta è un link."""
    total = sum(x["cents"] for x in slices) or 1
    cx = cy = size / 2
    r_out, r_in = size / 2 - 2, (size / 2 - 2) * hole
    parts = [f'<svg class="donut" viewBox="0 0 {size} {size}" role="img" aria-label="Spesa per categoria">']
    angle = -math.pi / 2
    if len(slices) == 1:
        x = slices[0]
        cls = f"c{x['slot']}" if x["slot"] else "cother"
        parts.append(f'<a href="{escape(x["href"])}"><circle class="{cls} slice" cx="{cx}" cy="{cy}" r="{(r_out + r_in) / 2:.1f}" '
                     f'fill="none" stroke-width="{r_out - r_in:.1f}" data-tip="{escape(x["tip"])}"/></a>')
    else:
        for x in slices:
            frac = x["cents"] / total
            if frac <= 0:
                continue
            a2 = angle + frac * 2 * math.pi
            large = 1 if (a2 - angle) > math.pi else 0
            p1 = (cx + r_out * math.cos(angle), cy + r_out * math.sin(angle))
            p2 = (cx + r_out * math.cos(a2), cy + r_out * math.sin(a2))
            p3 = (cx + r_in * math.cos(a2), cy + r_in * math.sin(a2))
            p4 = (cx + r_in * math.cos(angle), cy + r_in * math.sin(angle))
            d = (f"M{p1[0]:.2f},{p1[1]:.2f} A{r_out:.2f},{r_out:.2f} 0 {large} 1 {p2[0]:.2f},{p2[1]:.2f} "
                 f"L{p3[0]:.2f},{p3[1]:.2f} A{r_in:.2f},{r_in:.2f} 0 {large} 0 {p4[0]:.2f},{p4[1]:.2f} Z")
            cls = f"c{x['slot']}" if x["slot"] else "cother"
            parts.append(f'<a href="{escape(x["href"])}"><path class="{cls} slice" d="{d}" data-tip="{escape(x["tip"])}"/></a>')
            angle = a2
    parts.append(f'<text class="donut-total" x="{cx}" y="{cy - 4}" text-anchor="middle">{escape(format_eur(total))}</text>')
    parts.append(f'<text class="donut-sub" x="{cx}" y="{cy + 14}" text-anchor="middle">uscite del mese</text>')
    parts.append("</svg>")
    return "".join(parts)


def ai_days_svg(days: list[dict], cap: int = 0, width: int = 760, height: int = 180) -> str:
    """Richieste AI per giorno del mese: una barra per giorno (errori compresi nella barra, in ambra sopra)."""
    left, right, top, bottom = 34, 8, 10, 24
    pw, ph = width - left - right, height - top - bottom
    peak = max([d["calls"] for d in days] + [cap, 4])
    vmax = 4 * math.ceil(peak / 4)
    n = max(len(days), 1)
    group = pw / n
    bar_w = max(3.0, min(14.0, group - 4))
    parts = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="Richieste AI per giorno">']
    for i in range(5):
        y = top + ph - ph * i / 4
        parts.append(f'<line class="{"axis" if i == 0 else "grid"}" x1="{left}" x2="{width - right}" y1="{y:.1f}" y2="{y:.1f}"/>')
        parts.append(f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{vmax * i // 4}</text>')
    if cap > 0:
        y = top + ph - ph * cap / vmax
        parts.append(f'<line class="capline" x1="{left}" x2="{width - right}" y1="{y:.1f}" y2="{y:.1f}"/>')
    for i, d in enumerate(days):
        gx = left + group * i
        x = gx + (group - bar_w) / 2
        bad = min(d["calls"], d["errors"])
        ok_h, bad_h = ph * (d["calls"] - bad) / vmax, ph * bad / vmax
        if ok_h > 0:
            parts.append(f'<path class="s1" d="{_bar_path(x, top + ph - ok_h, bar_w, ok_h, 0 if bad_h else 3)}"/>')
        if bad_h > 0:
            parts.append(f'<path class="s2" d="{_bar_path(x, top + ph - ok_h - bad_h, bar_w, bad_h, 3)}"/>')
        num = int(d["day"][8:10])
        if num == 1 or num % 5 == 0:
            parts.append(f'<text class="tick" x="{gx + group / 2:.1f}" y="{height - 7}" text-anchor="middle">{num}</text>')
        tip = (f'{num}/{d["day"][5:7]} · {d["calls"]} richieste · {d["errors"]} errori · {d["rate_limited"]} risposte 429 · '
               f'{d["tokens_in"] + d["tokens_out"]} token')
        parts.append(f'<rect class="hit" x="{gx:.1f}" y="{top}" width="{group:.1f}" height="{ph + bottom}" data-tip="{escape(tip)}"/>')
    parts.append("</svg>")
    return "".join(parts)
