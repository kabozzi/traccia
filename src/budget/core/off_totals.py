"""Categorie «fuori dai totali»: partite di giro (es. soldi raccolti e spesi per conto di altri).

I movimenti di queste categorie (e delle loro sottocategorie) NON contano in entrate, uscite, risparmio, budget,
previsione, ricorrenze, Report e Statistiche; contano normalmente nel saldo del conto, perché i soldi si sono
mossi davvero. A differenza dei giroconti (kind='transfer', che collegano due conti dell'app) qui il movimento
resta una spesa o un'entrata qualsiasi: basta cambiargli categoria per farlo tornare nei totali.
"""
from __future__ import annotations

import sqlite3

from budget.core.cards import exclude_cards_sql

# categorie segnate + le loro sottocategorie
OFF_TOTALS_IDS_SQL = ("SELECT id FROM categories WHERE off_totals=1"
                      " OR parent_id IN (SELECT id FROM categories WHERE off_totals=1)")


def off_totals_sql(alias: str = "t") -> str:
    """Frammento SQL da aggiungere ai totali: esclude i movimenti delle categorie fuori dai totali.
    COALESCE: con categoria mancante «NULL NOT IN (…)» escluderebbe anche i movimenti normali."""
    col = f"{alias}.category_id" if alias else "category_id"
    return f" AND COALESCE({col}, 0) NOT IN ({OFF_TOTALS_IDS_SQL})"


def off_totals_ids(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute(OFF_TOTALS_IDS_SQL)}


def is_off_totals(conn: sqlite3.Connection, category_id: int | None) -> bool:
    return category_id is not None and category_id in off_totals_ids(conn)


def summary(conn: sqlite3.Connection, start: str, end: str, account_id: int | None = None) -> list[dict]:
    """Per ogni categoria fuori dai totali: entrate, uscite e differenza tra ``start`` (compreso) ed ``end``
    (escluso), con il dettaglio per sottocategoria. Serve a vedere se i conti «tornano» (differenza = 0).
    Elenca anche le categorie senza movimenti nel periodo. Importi in centesimi, uscite positive."""
    acc = " AND t.account_id = ?" if account_id else exclude_cards_sql("t")
    params = (start, end, *([account_id] if account_id else []))
    out = []
    for p in conn.execute("SELECT id, name FROM categories WHERE off_totals=1 AND parent_id IS NULL AND is_active=1"
                          " ORDER BY sort_order, name").fetchall():
        rows = conn.execute(
            "SELECT c.id cid, c.name cname, c.parent_id pid,"
            " SUM(CASE WHEN t.amount_cents > 0 THEN t.amount_cents ELSE 0 END) inc,"
            " SUM(CASE WHEN t.amount_cents < 0 THEN -t.amount_cents ELSE 0 END) exp, COUNT(t.id) n"
            " FROM categories c LEFT JOIN transactions t ON t.category_id = c.id AND t.kind != 'transfer'"
            " AND t.booking_date >= ? AND t.booking_date < ?" + acc +
            " WHERE c.id = ? OR c.parent_id = ? GROUP BY c.id ORDER BY (c.parent_id IS NULL) DESC, c.sort_order, c.name",
            (*params, p["id"], p["id"])).fetchall()
        subs = [{"category_id": r["cid"], "name": r["cname"] if r["pid"] else "Senza sottocategoria",
                 "income_cents": r["inc"] or 0, "expense_cents": r["exp"] or 0,
                 "diff_cents": (r["inc"] or 0) - (r["exp"] or 0), "count": r["n"]}
                for r in rows if r["pid"] or r["n"]]
        inc, exp = sum(s["income_cents"] for s in subs), sum(s["expense_cents"] for s in subs)
        out.append({"category_id": p["id"], "name": p["name"], "income_cents": inc, "expense_cents": exp,
                    "diff_cents": inc - exp, "count": sum(s["count"] for s in subs), "subcategories": subs})
    return out
