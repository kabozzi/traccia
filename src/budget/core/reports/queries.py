"""Interrogazioni per dashboard ed esportazioni. I trasferimenti e le categorie «fuori dai totali» sono esclusi
da entrate/uscite."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from budget.core.cards import exclude_cards_sql
from budget.core.off_totals import OFF_TOTALS_IDS_SQL, off_totals_sql

MONTHS_IT = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]


def month_bounds(ym: str) -> tuple[str, str]:
    y, m = map(int, ym.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1)
    return start.isoformat(), end.isoformat()


def shift_month(ym: str, delta: int) -> str:
    y, m = map(int, ym.split("-"))
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def month_label(ym: str) -> str:
    y, m = ym.split("-")
    return f"{MONTHS_IT[int(m) - 1]} {y[2:]}"


@dataclass
class MonthTotals:
    month: str
    income_cents: int
    expense_cents: int   # positivo

    @property
    def net_cents(self) -> int:
        return self.income_cents - self.expense_cents


def monthly_totals(conn: sqlite3.Connection, end_month: str, months: int = 12,
                   account_id: int | None = None) -> list[MonthTotals]:
    start_month = shift_month(end_month, -(months - 1))
    start, _ = month_bounds(start_month)
    _, end = month_bounds(end_month)
    rows = conn.execute(
        "SELECT substr(booking_date,1,7) ym,"
        " SUM(CASE WHEN amount_cents > 0 AND kind != 'adjustment' THEN amount_cents ELSE 0 END) inc,"
        " SUM(CASE WHEN amount_cents < 0 THEN -amount_cents ELSE 0 END) exp"
        " FROM transactions WHERE kind != 'transfer' AND booking_date >= ? AND booking_date < ?" + off_totals_sql("")
        + (" AND account_id = ?" if account_id else exclude_cards_sql("")) +
        " GROUP BY ym", (start, end, *([account_id] if account_id else [])),
    ).fetchall()
    by = {r["ym"]: r for r in rows}
    out = []
    for i in range(months):
        ym = shift_month(start_month, i)
        r = by.get(ym)
        out.append(MonthTotals(ym, r["inc"] if r else 0, r["exp"] if r else 0))
    return out


@dataclass
class CategorySpend:
    category_id: int | None
    name: str
    amount_cents: int  # spesa netta positiva


def spend_by_category(conn: sqlite3.Connection, month: str, top_level: bool = True,
                      account_id: int | None = None) -> list[CategorySpend]:
    start, end = month_bounds(month)
    group = "COALESCE(p.id, c.id)" if top_level else "c.id"
    name = "COALESCE(p.name, c.name)" if top_level else "c.name"
    rows = conn.execute(
        f"SELECT {group} cid, {name} cname, -SUM(t.amount_cents) spent"
        " FROM transactions t LEFT JOIN categories c ON c.id = t.category_id"
        " LEFT JOIN categories p ON p.id = c.parent_id"
        " WHERE t.kind != 'transfer' AND t.amount_cents < 0 AND t.booking_date >= ? AND t.booking_date < ?"
        + off_totals_sql("t") + (" AND t.account_id = ?" if account_id else exclude_cards_sql("t")) +
        f" GROUP BY {group} ORDER BY spent DESC", (start, end, *([account_id] if account_id else [])),
    ).fetchall()
    return [CategorySpend(r["cid"], r["cname"] or "Senza categoria", r["spent"]) for r in rows]


def review_count(conn: sqlite3.Connection, account_id: int | None = None) -> int:
    if not account_id:
        return conn.execute("SELECT COUNT(*) FROM review_queue WHERE resolved_at IS NULL").fetchone()[0]
    return conn.execute(
        "SELECT COUNT(*) FROM review_queue r JOIN transactions t ON t.id = r.ref_id"
        " WHERE r.resolved_at IS NULL AND r.item_type = 'tx_category' AND t.account_id = ?", (account_id,)).fetchone()[0]


def latest_month(conn: sqlite3.Connection, account_id: int | None = None) -> str:
    if account_id:
        row = conn.execute("SELECT MAX(booking_date) d FROM transactions WHERE account_id=?", (account_id,)).fetchone()
    else:
        row = conn.execute("SELECT MAX(booking_date) d FROM transactions").fetchone()
    return (row["d"] or date.today().isoformat())[:7]


def months_with_data(conn: sqlite3.Connection, account_id: int | None = None) -> list[str]:
    sql = "SELECT DISTINCT substr(booking_date,1,7) ym FROM transactions"
    rows = conn.execute(sql + (" WHERE account_id=?" if account_id else "") + " ORDER BY ym",
                        (account_id,) if account_id else ()).fetchall()
    return [r["ym"] for r in rows]


TX_COLUMNS = [
    ("booking_date", "Data"), ("account", "Conto"), ("description_clean", "Descrizione"),
    ("merchant", "Esercente"), ("counterparty", "Controparte"), ("category_path", "Categoria"),
    ("kind", "Tipo"), ("amount", "Importo"), ("bank_category", "Causale"), ("note", "Nota"),
]


# Esercente di un movimento, per raggruppare e filtrare: la chiave esercente se c'è, altrimenti il nome
# dell'esercente o della controparte (senza maiuscole e accenti). NULL se il movimento non ne ha.
MERCHANT_KEY_SQL = ("COALESCE(t.merchant_key, 'm:' || NULLIF(norm(t.merchant), ''),"
                    " 'c:' || NULLIF(norm(t.counterparty), ''))")


def _tx_where(month=None, account_id=None, category_id=None, q=None, review_only=False, direction=None,
              month_from=None, month_to=None, subcategory_id=None, merchant=None, no_transfers=False,
              extra_sql=None):
    where, params = ["1=1"], []
    if extra_sql:        # condizione già pronta (alias «t»), es. la sezione di «Da rivedere»
        where.append(extra_sql)
    if month:
        start, end = month_bounds(month)
        where.append("t.booking_date >= ? AND t.booking_date < ?")
        params += [start, end]
    if month_from and month_to:      # periodo di più mesi (Statistiche)
        where.append("t.booking_date >= ? AND t.booking_date < ?")
        params += [month_bounds(month_from)[0], month_bounds(month_to)[1]]
    if subcategory_id:
        where.append("t.category_id = ?")
        params.append(subcategory_id)
    if merchant:
        where.append(MERCHANT_KEY_SQL + " = ?")
        params.append(merchant)
    if no_transfers:
        where.append("t.kind != 'transfer'" + off_totals_sql("t"))
    if account_id:
        where.append("t.account_id = ?")
        params.append(account_id)
    elif not review_only:   # «Tutti i conti»: le carte sono già nell'addebito mensile sul conto
        where.append("1=1" + exclude_cards_sql("t"))
    if category_id:
        where.append("(t.category_id = ? OR c.parent_id = ?)")
        params += [category_id, category_id]
    if q:
        # ogni parola deve comparire (in qualunque ordine) in descrizione, descrizione completa della banca,
        # esercente, controparte, nota, causale o località; senza distinguere maiuscole e accenti
        from budget.core.db.connection import norm_text
        hay = ("norm(COALESCE(t.description_clean,'') || ' ' || COALESCE(t.description_raw,'') || ' ' ||"
               " COALESCE((SELECT mr.brand FROM merchant_rules mr WHERE mr.merchant_key=t.merchant_key),'') || ' ' ||"
               " COALESCE(t.merchant,'') || ' ' || COALESCE(t.counterparty,'') || ' ' || COALESCE(t.note,'') || ' ' ||"
               " COALESCE(t.bank_category,'') || ' ' || COALESCE(t.location,'') || ' ' || COALESCE(t.merchant_key,''))")
        for word in norm_text(q).split()[:8]:
            where.append(f"instr({hay}, ?) > 0")
            params.append(word)
    if review_only:
        where.append("t.needs_review = 1")
    # stesse regole dei totali della panoramica: trasferimenti esclusi, rettifiche positive non sono entrate
    if direction == "in":
        where.append("t.amount_cents > 0 AND t.kind NOT IN ('transfer','adjustment')" + off_totals_sql("t"))
    elif direction == "out":
        where.append("t.amount_cents < 0 AND t.kind != 'transfer'" + off_totals_sql("t"))
    return " AND ".join(where), params


_TX_FROM = (" FROM transactions t JOIN accounts a ON a.id = t.account_id"
            " LEFT JOIN categories c ON c.id = t.category_id LEFT JOIN categories p ON p.id = c.parent_id")


def list_transactions(conn: sqlite3.Connection, *, month: str | None = None, account_id: int | None = None,
                      category_id: int | None = None, q: str | None = None, review_only: bool = False,
                      direction: str | None = None, limit: int | None = 500, offset: int = 0,
                      sort: str = "data", desc: bool = True, **extra) -> list[dict]:
    where, params = _tx_where(month, account_id, category_id, q, review_only, direction, **extra)
    sql = (
        "SELECT t.*, a.name account, c.name category_name, c.slug category_slug,"
        " (SELECT mr.brand FROM merchant_rules mr WHERE mr.merchant_key=t.merchant_key AND mr.status='confermata') brand,"
        " (SELECT e.provider FROM enrichments e WHERE e.matched_tx_id = t.id LIMIT 1) enriched_by,"
        f" (COALESCE(t.category_id, 0) IN ({OFF_TOTALS_IDS_SQL})) off_totals,"
        " CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category_path"
        + _TX_FROM + f" WHERE {where} ORDER BY "
        + TX_SORTS.get(sort, TX_SORTS["data"]).format(d="DESC" if desc else "ASC")
    )
    if limit:
        sql += f" LIMIT {int(limit)} OFFSET {max(0, int(offset))}"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def count_transactions(conn: sqlite3.Connection, *, month: str | None = None, account_id: int | None = None,
                       category_id: int | None = None, q: str | None = None, review_only: bool = False,
                       direction: str | None = None, **extra) -> tuple[int, int]:
    """Numero e somma di TUTTI i movimenti filtrati (non solo quelli mostrati nella pagina)."""
    where, params = _tx_where(month, account_id, category_id, q, review_only, direction, **extra)
    r = conn.execute("SELECT COUNT(*), COALESCE(SUM(t.amount_cents),0)" + _TX_FROM + f" WHERE {where}", params).fetchone()
    return r[0], r[1]


def category_tree(conn: sqlite3.Connection, include_inactive: bool = False) -> list[dict]:
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM categories " + ("" if include_inactive else "WHERE is_active=1 ")
        + "ORDER BY sort_order, name").fetchall()]
    parents = [r for r in rows if r["parent_id"] is None]
    for p in parents:
        p["children"] = [r for r in rows if r["parent_id"] == p["id"]]
        for ch in p["children"]:      # le sottocategorie seguono la categoria: fuori dai totali insieme a lei
            ch["off_totals"] = int(bool(ch["off_totals"] or p["off_totals"]))
    return parents


PARTIAL_FIRST_MONTH_DAY = 5   # se i dati iniziano dopo il 5 del mese, quel primo mese è parziale e non entra nella media


def coverage(conn: sqlite3.Connection, ms: list[str], account_id: int | None = None,
             today: date | None = None) -> dict:
    """Copertura dei dati nel periodo: «covered» = mesi completi o in corso con dati del conto (o di tutti i conti);
    «partial_first» = primo mese con dati iniziati a mese inoltrato (dopo il giorno 5); «nodata» = mesi prima dei dati;
    «in_progress» = mese di oggi, se nel periodo."""
    row = conn.execute("SELECT MIN(booking_date) d FROM transactions" + (" WHERE account_id=?" if account_id else ""),
                       (account_id,) if account_id else ()).fetchone()
    first = row["d"] if row else None
    this_month = (today or date.today()).strftime("%Y-%m")
    info = {"covered": [], "partial_first": None, "nodata": list(ms),
            "in_progress": this_month if this_month in ms else None}
    if not first:
        return info
    first_month, first_day = first[:7], int(first[8:10])
    partial = first_day > PARTIAL_FIRST_MONTH_DAY
    start = shift_month(first_month, 1) if partial else first_month
    info["covered"] = [m for m in ms if m >= start]
    info["partial_first"] = first_month if partial and first_month in ms else None
    info["nodata"] = [m for m in ms if m < first_month]
    return info


def covered_months(conn: sqlite3.Connection, ms: list[str], account_id: int | None = None) -> list[str]:
    return coverage(conn, ms, account_id)["covered"]


def category_trend(conn: sqlite3.Connection, end_month: str, months: int = 6,
                   account_id: int | None = None) -> tuple[list[str], list[dict]]:
    """Spesa netta per categoria principale negli ultimi N mesi. Ritorna (mesi, righe ordinate per totale).
    La media («average») è quella dei mesi con spesa nella categoria, tra i mesi coperti dai dati (vedi coverage):
    esclusi i mesi senza dati, il primo mese parziale e i mesi senza spesa."""
    ms = [shift_month(end_month, -i) for i in range(months - 1, -1, -1)]
    covered = covered_months(conn, ms, account_id)
    start, _ = month_bounds(ms[0])
    _, end = month_bounds(ms[-1])
    acc = " AND t.account_id = ?" if account_id else exclude_cards_sql("t")
    rows = conn.execute(
        "SELECT COALESCE(p.id, c.id) cid, COALESCE(p.name, c.name, 'Senza categoria') name,"
        " substr(t.booking_date,1,7) ym, -SUM(t.amount_cents) spent FROM transactions t"
        " LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id"
        " WHERE t.kind != 'transfer' AND t.amount_cents < 0 AND t.booking_date >= ? AND t.booking_date < ?" + off_totals_sql("t") + acc +
        " GROUP BY cid, ym", (start, end, *([account_id] if account_id else []))).fetchall()
    table: dict = {}
    for r in rows:
        d = table.setdefault(r["cid"], {"category_id": r["cid"], "name": r["name"], "months": {m: 0 for m in ms}})
        d["months"][r["ym"]] = r["spent"]
    out = []
    for d in table.values():
        vals = [d["months"][m] for m in ms]
        d["total"] = sum(vals)
        base = [d["months"][m] for m in covered if d["months"][m] > 0]
        d["average"] = round(sum(base) / len(base)) if base else 0
        d["avg_months"] = len(base)
        d["last"] = vals[-1]
        # ultimo mese rispetto al precedente: solo se il precedente è coperto dai dati (non «n/d» né parziale)
        prev = vals[-2] if len(vals) > 1 else None
        d["prev"] = prev
        d["vs_prev_new"] = False
        d["vs_prev"] = None
        if prev is not None and ms[-2] in covered:
            if prev > 0:
                d["vs_prev"] = round((vals[-1] - prev) * 100 / prev)
            elif vals[-1] > 0:
                d["vs_prev_new"] = True
        out.append(d)
    return ms, sorted(out, key=lambda x: -x["total"])


def cash_vs_electronic(conn: sqlite3.Connection, end_month: str, months: int = 6) -> list[dict]:
    """Spese per mese: pagate in contanti (conto Contanti) vs elettroniche (conti bancari/carte)."""
    ms = [shift_month(end_month, -i) for i in range(months - 1, -1, -1)]
    start, _ = month_bounds(ms[0])
    _, end = month_bounds(ms[-1])
    rows = conn.execute(
        "SELECT substr(t.booking_date,1,7) ym, SUM(CASE WHEN a.kind='cash' THEN -t.amount_cents ELSE 0 END) cash,"
        " SUM(CASE WHEN a.kind!='cash' THEN -t.amount_cents ELSE 0 END) elec FROM transactions t"
        " JOIN accounts a ON a.id=t.account_id WHERE t.kind != 'transfer' AND t.amount_cents < 0"
        " AND t.booking_date >= ? AND t.booking_date < ?" + off_totals_sql("t") + exclude_cards_sql("t") + " GROUP BY ym", (start, end)).fetchall()
    by = {r["ym"]: r for r in rows}
    out = []
    for m in ms:
        r = by.get(m)
        cash, elec = (r["cash"] or 0, r["elec"] or 0) if r else (0, 0)
        tot = cash + elec
        out.append({"month": m, "cash": cash, "electronic": elec, "total": tot,
                    "cash_pct": round(cash * 100 / tot) if tot else 0})
    return out


COLOR_SLOTS = 7   # 7 colori fissi + «Altro» (grigio): mai colori generati oltre la palette


def category_color_slots(conn: sqlite3.Connection, end_month: str, account_id: int | None = None) -> dict[int, int]:
    """Colore stabile per categoria principale: le 7 con più spesa negli ultimi 12 mesi ricevono gli slot 1..7
    (in ordine di spesa); così la stessa categoria ha lo stesso colore cambiando mese."""
    start, _ = month_bounds(shift_month(end_month, -11))
    _, end = month_bounds(end_month)
    acc = " AND t.account_id = ?" if account_id else exclude_cards_sql("t")
    rows = conn.execute(
        "SELECT COALESCE(p.id, c.id) cid, -SUM(t.amount_cents) s FROM transactions t"
        " LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN categories p ON p.id=c.parent_id"
        " WHERE t.kind != 'transfer' AND t.amount_cents < 0 AND t.booking_date >= ? AND t.booking_date < ?" + off_totals_sql("t") + acc +
        " GROUP BY cid HAVING s > 0 ORDER BY s DESC, cid LIMIT ?",
        (start, end, *([account_id] if account_id else []), COLOR_SLOTS)).fetchall()
    return {r["cid"]: i + 1 for i, r in enumerate(rows) if r["cid"] is not None}


TX_SORTS = {
    "data": "t.booking_date {d}, t.id {d}",
    "conto": "a.name {d}, t.booking_date DESC",
    "descrizione": "lower(COALESCE(t.description_clean, t.bank_category, '')) {d}, t.booking_date DESC",
    "categoria": "lower(COALESCE(p.name || ' › ' || c.name, c.name, '')) {d}, t.booking_date DESC",
    "importo": "t.amount_cents {d}, t.booking_date DESC",
}


# ------------------------------------------------------------------ revisione per esercente

def merchant_review_groups(conn: sqlite3.Connection, account_id: int | None = None, limit: int = 40,
                           offset: int = 0, extra_where: str | None = None) -> tuple[list[dict], int]:
    """Esercenti con movimenti da rivedere: una scheda per chiave E per verso (uscite / entrate), così il tipo
    mostrato è quello giusto e i rimborsi non si mescolano ai pagamenti. Prima le proposte (confidenza
    decrescente), poi gli esercenti senza proposta (più movimenti prima). «mixed»: l'esercente ha movimenti in
    entrambi i versi (la categoria scelta su una scheda vale solo per i movimenti di quel verso)."""
    acc = " AND t.account_id = ?" if account_id else ""
    params = (account_id,) if account_id else ()
    base = (" FROM transactions t WHERE t.needs_review=1 AND t.source != 'system' AND t.merchant_key IS NOT NULL" + acc
            + (f" AND {extra_where}" if extra_where else ""))
    total = conn.execute("SELECT COUNT(*) FROM (SELECT DISTINCT t.merchant_key, t.amount_cents < 0" + base + ")",
                         params).fetchone()[0]
    rows = conn.execute(
        "SELECT g.*, mr.brand, mr.activity, mr.category_id prop_category_id, mr.source prop_source, mr.status prop_status,"
        " mr.confidence, mr.reason, mr.sources_json, mr.ai_category, mr.grounded,"
        " CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END prop_category"
        " FROM (SELECT t.merchant_key key, CASE WHEN t.amount_cents < 0 THEN 'out' ELSE 'in' END dir, COUNT(*) n,"
        "  SUM(t.amount_cents) total, MIN(t.booking_date) first,"
        "  MAX(t.booking_date) last, MAX(t.op_kind) op_kind, MAX(t.location) city, MAX(t.id) sample_id" + base +
        "  GROUP BY t.merchant_key, t.amount_cents < 0) g"
        " LEFT JOIN merchant_rules mr ON mr.merchant_key = g.key"
        " LEFT JOIN categories c ON c.id = mr.category_id LEFT JOIN categories p ON p.id = c.parent_id"
        " ORDER BY (mr.status = 'da_rivedere' AND mr.category_id IS NOT NULL) DESC, mr.confidence DESC, g.n DESC, g.key, g.dir DESC"
        " LIMIT ? OFFSET ?", params + (limit, offset)).fetchall()
    out = []
    import json as _json
    for r in rows:
        d = dict(r)
        s = conn.execute("SELECT description_clean, description_raw, bank_category FROM transactions WHERE id=?",
                         (d["sample_id"],)).fetchone()
        d["sample"] = dict(s)
        d["mixed"] = conn.execute(
            "SELECT 1 FROM transactions WHERE merchant_key=? AND source != 'system' AND amount_cents " +
            ("> 0" if d["dir"] == "out" else "< 0") + " LIMIT 1", (d["key"],)).fetchone() is not None
        if d["mixed"] and d["dir"] == "in" and d["prop_status"] == "da_rivedere":
            # le proposte dell'AI riguardano solo pagamenti (carta, addebito diretto): mai sulla scheda delle entrate
            for k in ("prop_category_id", "prop_category", "confidence", "reason", "ai_category", "prop_status"):
                d[k] = None
            d["sources_json"] = None
        try:
            d["sources"] = [u for u in _json.loads(d["sources_json"] or "[]") if isinstance(u, str) and u.startswith("https://")][:5]
        except ValueError:
            d["sources"] = []
        out.append(d)
    return out, total


def confident_proposals(conn: sqlite3.Connection, threshold: float) -> list[sqlite3.Row]:
    """Proposte AI in attesa con categoria valida e confidenza >= soglia."""
    return conn.execute("SELECT * FROM merchant_rules WHERE status='da_rivedere' AND category_id IS NOT NULL"
                        " AND confidence >= ? ORDER BY confidence DESC", (threshold,)).fetchall()
