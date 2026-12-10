"""Statistiche di spesa su un periodo, con filtri per categoria, sottocategoria ed esercente.

Stesse regole del Report e dei Movimenti (vedi queries): i trasferimenti non contano, le rettifiche positive
non sono entrate, su «tutti i conti» le carte sono escluse perché già nell'addebito mensile sul conto.
Una sola funzione, usata sia dall'API JSON (app iOS) sia dalla pagina Report del sito.
"""
from __future__ import annotations

import sqlite3

from budget.core.reports import queries as q

PERIODS = (3, 6, 12, 24)        # «ultimi N mesi»
MAX_RANGE_MONTHS = 60           # intervallo libero: al massimo 5 anni
TOP_MERCHANTS = 8
MERCHANT_OPTIONS = 200

_LABEL_SQL = ("COALESCE((SELECT mr.brand FROM merchant_rules mr WHERE mr.merchant_key = t.merchant_key"
              " AND mr.status = 'confermata'), NULLIF(t.merchant, ''), NULLIF(t.counterparty, ''), t.description_clean)")


def month_range(month_from: str, month_to: str) -> list[str]:
    """Mesi da month_from a month_to compresi (scambiati se in ordine inverso, tagliati a MAX_RANGE_MONTHS)."""
    if month_from > month_to:
        month_from, month_to = month_to, month_from
    out, m = [], month_from
    while m <= month_to:
        out.append(m)
        m = q.shift_month(m, 1)
    return out[-MAX_RANGE_MONTHS:]


def last_months(end_month: str, months: int) -> list[str]:
    return [q.shift_month(end_month, -i) for i in range(months - 1, -1, -1)]


def resolve_period(conn, months: int | None, month_from: str | None, month_to: str | None,
                   account_id: int | None) -> tuple[list[str], int | None]:
    """Mesi del periodo: l'intervallo libero se ci sono entrambi gli estremi, altrimenti gli ultimi N mesi
    fino all'ultimo mese con movimenti (come il Report). Ritorna (mesi, N) con N = None per l'intervallo libero."""
    if month_from and month_to:
        return month_range(month_from, month_to), None
    n = months if months in PERIODS else 6
    return last_months(q.latest_month(conn, account_id), n), n


def resolve_categories(conn, category_id: int | None, subcategory_id: int | None) -> tuple[int | None, int | None]:
    """Controlla categoria e sottocategoria: la sottocategoria deve stare sotto la categoria (che ne viene dedotta
    se manca). ValueError se non esistono."""
    if subcategory_id:
        row = conn.execute("SELECT parent_id FROM categories WHERE id=?", (subcategory_id,)).fetchone()
        if not row or row["parent_id"] is None:
            raise ValueError("sottocategoria non trovata")
        if category_id and category_id != row["parent_id"]:
            raise ValueError("la sottocategoria non appartiene alla categoria")
        category_id = row["parent_id"]
    if category_id:
        row = conn.execute("SELECT parent_id FROM categories WHERE id=?", (category_id,)).fetchone()
        if not row or row["parent_id"] is not None:
            raise ValueError("categoria non trovata")
    return category_id, subcategory_id


def _merchants(conn, where: str, params: list, limit: int) -> list[dict]:
    rows = conn.execute(
        f"SELECT {q.MERCHANT_KEY_SQL} mkey, MAX({_LABEL_SQL}) label, -SUM(t.amount_cents) spent, COUNT(*) n"
        + q._TX_FROM + f" WHERE {where} AND {q.MERCHANT_KEY_SQL} IS NOT NULL"
        " GROUP BY mkey ORDER BY spent DESC, mkey LIMIT ?", [*params, limit]).fetchall()
    return [{"key": r["mkey"], "label": r["label"] or r["mkey"], "amount_cents": r["spent"], "count": r["n"]}
            for r in rows]


def compute(conn: sqlite3.Connection, ms: list[str], *, account_id: int | None = None,
            category_id: int | None = None, subcategory_id: int | None = None,
            merchant: str | None = None) -> dict:
    """Statistiche sui mesi ``ms`` (consecutivi, dal più vecchio). Importi in centesimi, spese positive."""
    f = {"account_id": account_id, "category_id": category_id, "month_from": ms[0], "month_to": ms[-1],
         "subcategory_id": subcategory_id, "merchant": merchant}
    where_out, p_out = q._tx_where(direction="out", **f)

    # entrate e uscite per mese (grafico)
    where_all, p_all = q._tx_where(no_transfers=True, **f)
    rows = conn.execute(
        "SELECT substr(t.booking_date,1,7) ym,"
        " SUM(CASE WHEN t.amount_cents > 0 AND t.kind != 'adjustment' THEN t.amount_cents ELSE 0 END) inc,"
        " SUM(CASE WHEN t.amount_cents < 0 THEN -t.amount_cents ELSE 0 END) exp,"
        " SUM(CASE WHEN t.amount_cents < 0 THEN 1 ELSE 0 END) n"
        + q._TX_FROM + f" WHERE {where_all} GROUP BY ym", p_all).fetchall()
    by = {r["ym"]: r for r in rows}
    monthly = [{"month": m, "income_cents": (by[m]["inc"] if m in by else 0) or 0,
                "expense_cents": (by[m]["exp"] if m in by else 0) or 0} for m in ms]
    expense_total = sum(r["expense_cents"] for r in monthly)
    income_total = sum(r["income_cents"] for r in monthly)
    count = sum((by[m]["n"] or 0) for m in ms if m in by)

    # media mensile: sui mesi coperti dai dati (come il Report: esclusi i mesi senza dati e il primo mese parziale)
    cov = q.coverage(conn, ms, account_id)
    covered = set(cov["covered"])
    covered_spent = sum(r["expense_cents"] for r in monthly if r["month"] in covered)
    average = round(covered_spent / len(covered)) if covered else 0

    # spesa più alta
    top = conn.execute(
        "SELECT t.*, a.name account,"
        " (SELECT mr.brand FROM merchant_rules mr WHERE mr.merchant_key=t.merchant_key AND mr.status='confermata') brand,"
        " CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category_path"
        + q._TX_FROM + f" WHERE {where_out} ORDER BY t.amount_cents ASC, t.booking_date DESC, t.id DESC LIMIT 1",
        p_out).fetchone()

    # ripartizione per sottocategoria
    subs = conn.execute(
        "SELECT c.id cid, c.name cname, p.id pid, p.name pname, -SUM(t.amount_cents) spent, COUNT(*) n"
        + q._TX_FROM + f" WHERE {where_out} GROUP BY c.id ORDER BY spent DESC, cid", p_out).fetchall()
    by_sub = []
    for r in subs:
        if r["cid"] is None:
            name, parent_id, parent = "Senza categoria", None, None
        elif r["pid"] is None:          # spesa messa direttamente sulla categoria principale
            name, parent_id, parent = r["cname"], r["cid"], r["cname"]
        else:
            name, parent_id, parent = r["cname"], r["pid"], r["pname"]
        by_sub.append({"category_id": r["cid"], "name": name, "parent_id": parent_id, "parent": parent,
                       "is_parent": r["cid"] is not None and r["pid"] is None,
                       "amount_cents": r["spent"], "count": r["n"],
                       "pct": round(r["spent"] * 100 / expense_total) if expense_total else 0})

    # esercenti tra cui scegliere: quelli del periodo con gli altri filtri, senza il filtro esercente
    where_opt, p_opt = q._tx_where(direction="out", **{**f, "merchant": None})
    options = _merchants(conn, where_opt, p_opt, MERCHANT_OPTIONS)
    if merchant and not any(o["key"] == merchant for o in options):
        options.append({"key": merchant, "label": merchant.split(":", 1)[-1], "amount_cents": 0, "count": 0})

    return {
        "period": ms, "month_from": ms[0], "month_to": ms[-1], "account_id": account_id,
        "category_id": category_id, "subcategory_id": subcategory_id, "merchant": merchant,
        "expense_total_cents": expense_total, "income_total_cents": income_total, "expense_count": count,
        "monthly_average_cents": average, "average_months": len(covered),
        "coverage": {"nodata": sorted(cov["nodata"]), "partial_first": cov["partial_first"],
                     "in_progress": cov["in_progress"]},
        "max_expense": dict(top) if top else None,
        "top_merchants": _merchants(conn, where_out, p_out, TOP_MERCHANTS),
        "by_subcategory": by_sub,
        "monthly": monthly,
        "merchant_options": [{"key": o["key"], "label": o["label"]} for o in options],
    }


def transactions(conn: sqlite3.Connection, ms: list[str], *, account_id: int | None = None,
                 category_id: int | None = None, subcategory_id: int | None = None, merchant: str | None = None,
                 limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    """Movimenti del periodo con gli stessi filtri (entrate e uscite, senza trasferimenti), dal più recente."""
    f = {"account_id": account_id, "category_id": category_id, "month_from": ms[0], "month_to": ms[-1],
         "subcategory_id": subcategory_id, "merchant": merchant, "no_transfers": True}
    total, _ = q.count_transactions(conn, **f)
    return q.list_transactions(conn, limit=limit, offset=offset, **f), total
