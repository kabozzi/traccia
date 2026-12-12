"""Dati dell'API in sola lettura (/api/ro/v1): solo letture, importi in euro, nessun dato riservato.

Stesse regole dei totali dell'app: giroconti esclusi, categorie «fuori dai totali» escluse, contanti inclusi; con
«tutti i conti» gli acquisti della carta contano una volta sola (nell'addebito mensile sul conto).

Riservatezza: mai IBAN, numeri di carta, codici mandato, identificativi bancari, descrizioni della banca. I nomi di
persone (bonifici, pagamenti PayPal a privati) diventano etichette generiche; nel dubbio vince la riservatezza.
"""
from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import date, timedelta

from budget.core import accounts as acc
from budget.core.cards import exclude_cards_sql
from budget.core.categorize.merchant_key import paypal_private_name as looks_private
from budget.core.db.connection import norm_text
from budget.core.off_totals import off_totals_sql
from budget.core.reports import queries as q

PAGE = 500
MAX_DAYS = 3700          # periodo massimo: circa dieci anni
CADENCES = {"weekly": "settimanale", "monthly": "mensile", "bimonthly": "bimestrale", "quarterly": "trimestrale",
            "yearly": "annuale"}
KINDS = {"bank": "conto", "card": "carta", "cash": "contanti"}
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_DIGITS = re.compile(r"[\d*]{6,}")


class BadRequest(ValueError):
    pass


def connect_readonly(path) -> sqlite3.Connection:
    """Connessione che NON può scrivere: qualsiasi INSERT/UPDATE/DELETE fallisce a livello di SQLite."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.create_function("norm", 1, norm_text, deterministic=True)
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def eur(cents: int | None) -> float | None:
    return None if cents is None else round(cents / 100, 2)


def scrub(text: str | None) -> str | None:
    """Toglie da un nome ciò che somiglia a un IBAN o a un numero di conto/carta/mandato."""
    if not text:
        return None
    out = _DIGITS.sub("…", _IBAN.sub("…", " ".join(str(text).split())))
    return out[:80] or None


# ------------------------------------------------------------------ parametri

def parse_period(dal: str | None, al: str | None, today: date | None = None, default_months: int = 1) -> tuple[date, date]:
    """Periodo [dal, al] compresi. Date AAAA-MM-GG oppure mesi AAAA-MM. Predefinito: dal 1° del mese (o di
    «default_months» mesi fa) a oggi."""
    today = today or date.today()

    def one(v: str, end: bool) -> date:
        try:
            if re.fullmatch(r"\d{4}-\d{2}", v):
                y, m = map(int, v.split("-"))
                return date(y, m, calendar.monthrange(y, m)[1] if end else 1)
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                raise ValueError
            return date.fromisoformat(v)
        except ValueError:
            raise BadRequest("Data non valida: usa AAAA-MM-GG oppure AAAA-MM.") from None

    end = one(al, True) if al else today
    if dal:
        start = one(dal, False)
    else:
        y, m = map(int, q.shift_month(end.strftime("%Y-%m"), -(default_months - 1)).split("-"))
        start = date(y, m, 1)
    if start > end:
        raise BadRequest("«dal» deve venire prima di «al».")
    if (end - start).days > MAX_DAYS:
        raise BadRequest("Periodo troppo lungo: al massimo dieci anni.")
    return start, end


def parse_account(conn: sqlite3.Connection, conto: str | None) -> int | None:
    if conto in (None, "", "tutti", "all"):
        return None
    if not conto.isdigit() or not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (int(conto),)).fetchone():
        raise BadRequest("Conto non valido: usa l'id di /meta oppure «tutti».")
    return int(conto)


def _scope(account_id: int | None, alias: str = "t") -> tuple[str, tuple]:
    """Filtro del conto con le regole dei totali (alias vuoto = colonne senza prefisso)."""
    col = f"{alias}.account_id" if alias else "account_id"
    return (f" AND {col} = ?", (account_id,)) if account_id else (exclude_cards_sql(alias), ())


def _bounds(start: date, end: date) -> tuple[str, str]:
    return start.isoformat(), (end + timedelta(days=1)).isoformat()


def _filters(conn, start: date | None, end: date | None, account_id: int | None, **more) -> dict:
    f = {}
    if start is not None:
        f.update(dal=start.isoformat(), al=end.isoformat())
    name = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone() if account_id else None
    f["conto"] = {"id": account_id, "nome": scrub(name["name"])} if name else "tutti"
    f.update(more)
    return f


def _totals(conn, start: date, end: date, account_id: int | None) -> tuple[int, int]:
    sc, p = _scope(account_id, "")
    r = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN amount_cents > 0 AND kind != 'adjustment' THEN amount_cents ELSE 0 END), 0) inc,"
        " COALESCE(SUM(CASE WHEN amount_cents < 0 THEN -amount_cents ELSE 0 END), 0) exp"
        " FROM transactions WHERE kind != 'transfer' AND booking_date >= ? AND booking_date < ?" + off_totals_sql("") + sc,
        (*_bounds(start, end), *p)).fetchone()
    return r["inc"], r["exp"]


# ------------------------------------------------------------------ endpoint

def meta(conn, version: str | None, level: str) -> dict:
    r = conn.execute("SELECT MIN(booking_date) a, MAX(booking_date) b FROM transactions").fetchone()
    return {
        "api": "traccia sola lettura", "versione_api": 1, "versione_server": version, "valuta": "EUR",
        "livello_chiave": level, "dati_dal": r["a"], "dati_al": r["b"],
        "conti": [{"id": a["id"], "nome": scrub(a["name"]), "tipo": KINDS.get(a["kind"], "altro"), "attivo": bool(a["is_active"])}
                  for a in conn.execute("SELECT id, name, kind, is_active FROM accounts ORDER BY sort_order, id")],
        "regole_totali": "giroconti esclusi; categorie «fuori dai totali» escluse; contanti inclusi; con «tutti» gli "
                         "acquisti della carta contano nell'addebito mensile sul conto",
        "endpoint": ["/meta", "/summary", "/monthly", "/categories", "/merchants", "/budgets", "/recurring", "/forecast"]
                    + (["/transactions"] if level == "movimenti" else []),
    }


def summary(conn, start: date, end: date, account_id: int | None, today: date | None = None) -> dict:
    inc, exp = _totals(conn, start, end, account_id)
    today = today or date.today()
    bals = acc.balances(conn, as_of=end if end < today else None)
    if account_id:
        hit = next((b for b in bals if b.id == account_id), None)
        bal = None if hit is None else (hit.shown_cents if end >= today else hit.balance_cents)
    else:
        bal = acc.total_shown(bals) if end >= today else sum(b.balance_cents for b in bals if not b.settles_to)
    return {"filtri": _filters(conn, start, end, account_id), "entrate": eur(inc), "uscite": eur(exp),
            "risparmio": eur(inc - exp), "saldo_fine_periodo": eur(bal)}


def monthly(conn, start: date, end: date, account_id: int | None) -> dict:
    sc, p = _scope(account_id, "")
    rows = {r["ym"]: r for r in conn.execute(
        "SELECT substr(booking_date,1,7) ym,"
        " SUM(CASE WHEN amount_cents > 0 AND kind != 'adjustment' THEN amount_cents ELSE 0 END) inc,"
        " SUM(CASE WHEN amount_cents < 0 THEN -amount_cents ELSE 0 END) exp"
        " FROM transactions WHERE kind != 'transfer' AND booking_date >= ? AND booking_date < ?" + off_totals_sql("") + sc
        + " GROUP BY ym", (*_bounds(start, end), *p))}
    out, ym, last = [], start.strftime("%Y-%m"), end.strftime("%Y-%m")
    while ym <= last:
        r = rows.get(ym)
        i, e = (r["inc"] or 0, r["exp"] or 0) if r else (0, 0)
        out.append({"mese": ym, "entrate": eur(i), "uscite": eur(e), "risparmio": eur(i - e)})
        ym = q.shift_month(ym, 1)
    return {"filtri": _filters(conn, start, end, account_id), "mesi": out}


def _previous(start: date, end: date) -> tuple[date, date]:
    """Periodo precedente: gli stessi mesi interi prima, se il periodo è fatto di mesi interi; altrimenti gli stessi giorni."""
    whole = start.day == 1 and end.day == calendar.monthrange(end.year, end.month)[1]
    if whole:
        n = (end.year - start.year) * 12 + end.month - start.month + 1
        py, pm = map(int, q.shift_month(start.strftime("%Y-%m"), -n).split("-"))
        pe = start - timedelta(days=1)
        return date(py, pm, 1), pe
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


def _spend(conn, start: date, end: date, account_id: int | None) -> dict[tuple, int]:
    sc, p = _scope(account_id)
    return {(r["pid"], r["pname"], r["cid"], r["cname"]): r["spent"] for r in conn.execute(
        "SELECT COALESCE(p.id, c.id) pid, COALESCE(p.name, c.name) pname,"
        " CASE WHEN p.id IS NOT NULL THEN c.id END cid, CASE WHEN p.id IS NOT NULL THEN c.name END cname,"
        " -SUM(t.amount_cents) spent FROM transactions t LEFT JOIN categories c ON c.id = t.category_id"
        " LEFT JOIN categories p ON p.id = c.parent_id"
        " WHERE t.kind != 'transfer' AND t.amount_cents < 0 AND t.booking_date >= ? AND t.booking_date < ?"
        + off_totals_sql("t") + sc + " GROUP BY 1, 3", (*_bounds(start, end), *p))}


def _delta(now: int, before: int) -> dict:
    return {"precedente": eur(before), "variazione": eur(now - before),
            "variazione_pct": round((now - before) * 100 / before, 1) if before else None}


def categories(conn, start: date, end: date, account_id: int | None) -> dict:
    ps, pe = _previous(start, end)
    cur, prev = _spend(conn, start, end, account_id), _spend(conn, ps, pe, account_id)
    tree: dict = {}
    for (pid, pname, cid, cname) in sorted(set(cur) | set(prev), key=lambda k: (k[1] or "", k[3] or "")):
        node = tree.setdefault(pid, {"id": pid, "categoria": pname or "Senza categoria", "now": 0, "before": 0, "sub": []})
        a, b = cur.get((pid, pname, cid, cname), 0), prev.get((pid, pname, cid, cname), 0)
        node["now"] += a
        node["before"] += b
        if cid is not None:
            node["sub"].append({"id": cid, "sottocategoria": cname, "spesa": eur(a), **_delta(a, b), "_s": a})
    out = []
    for n in sorted(tree.values(), key=lambda n: -n["now"]):
        subs = [{k: v for k, v in s.items() if k != "_s"} for s in sorted(n["sub"], key=lambda s: -s["_s"])]
        out.append({"id": n["id"], "categoria": n["categoria"], "spesa": eur(n["now"]), **_delta(n["now"], n["before"]),
                    "sottocategorie": subs})
    return {"filtri": _filters(conn, start, end, account_id), "periodo_precedente": {"dal": ps.isoformat(), "al": pe.isoformat()},
            "totale": eur(sum(n["now"] for n in tree.values())), "categorie": out}


# ------------------------------------------------------------------ nomi degli esercenti (riservatezza)

def _private_paypal_names(conn) -> set[str]:
    """Nomi arrivati da PayPal che sembrano persone private: mai mostrati."""
    return {norm_text(r[0]) for r in conn.execute("SELECT DISTINCT merchant FROM enrichments WHERE merchant IS NOT NULL")
            if looks_private(r[0])}


def public_name(row, private_pp: set[str]) -> tuple[str | None, bool]:
    """Nome da mostrare per un movimento e se è un'etichetta generica al posto di una persona.
    Pagamenti con carta, addebiti diretti, prelievi: nome commerciale. Bonifici e operazioni generiche: il nome compare solo se è
    chiaramente un'attività; se somiglia a una persona diventa «Bonifico da privato» e simili."""
    incoming = row["amount_cents"] > 0
    raw = row["merchant"] or row["counterparty"]
    brand = row["brand"]
    kind = row["op_kind"]
    if raw and norm_text(raw) in private_pp:
        return ("Accredito PayPal da privato" if incoming else "Pagamento PayPal a privato"), True
    if kind in ("bonifico_in", "bonifico_out"):
        if any(looks_private(n) for n in (raw, brand) if n) or not (raw or brand):
            return ("Bonifico da privato" if incoming else "Bonifico a privato"), True
        return scrub(brand or raw), False
    if kind not in (None, "", "altro"):          # carta, addebito diretto, prelievo, addebito della carta: attività
        return scrub(brand or raw), False
    name = brand or raw
    if name and looks_private(name):
        return ("Accredito da privato" if incoming else "Pagamento a privato"), True
    return scrub(name), False


_TX_SQL = ("SELECT t.id, t.booking_date, t.amount_cents, t.kind, t.merchant, t.counterparty, t.op_kind, t.merchant_key, a.name account,"
           " (SELECT mr.brand FROM merchant_rules mr WHERE mr.merchant_key = t.merchant_key AND mr.status = 'confermata') brand,"
           " CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category, c.id cid, p.id pid"
           " FROM transactions t JOIN accounts a ON a.id = t.account_id"
           " LEFT JOIN categories c ON c.id = t.category_id LEFT JOIN categories p ON p.id = c.parent_id"
           " WHERE t.kind != 'transfer' AND t.booking_date >= ? AND t.booking_date < ?")


def _rows(conn, start: date, end: date, account_id: int | None, extra: str = "", params: tuple = ()) -> list:
    sc, p = _scope(account_id)
    return conn.execute(_TX_SQL + off_totals_sql("t") + sc + extra + " ORDER BY t.booking_date DESC, t.id DESC",
                        (*_bounds(start, end), *p, *params)).fetchall()


def merchants(conn, start: date, end: date, account_id: int | None, limit: int = 20) -> dict:
    limit = max(1, min(200, limit))
    pp = _private_paypal_names(conn)
    by: dict[str, dict] = {}
    private = {"movimenti": 0, "totale": 0}
    unnamed = {"movimenti": 0, "totale": 0}
    for r in _rows(conn, start, end, account_id, " AND t.amount_cents < 0"):
        name, generic = public_name(r, pp)
        bucket = private if generic else unnamed if not name else by.setdefault(
            r["merchant_key"] or norm_text(name), {"esercente": name, "movimenti": 0, "totale": 0})
        bucket["movimenti"] += 1
        bucket["totale"] += -r["amount_cents"]
    top = sorted(by.values(), key=lambda m: (-m["totale"], m["esercente"]))
    fix = lambda d: {**d, "totale": eur(d["totale"])}
    return {"filtri": _filters(conn, start, end, account_id, limite=limit), "esercenti": [fix(m) for m in top[:limit]],
            "esercenti_totali": len(top), "verso_privati": fix(private), "senza_esercente": fix(unnamed)}


def budgets(conn, month: str | None, account_id: int | None, today: date | None = None) -> dict:
    from budget.core.planning.budgets import budget_status

    month = month or (today or date.today()).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise BadRequest("Mese non valido: usa AAAA-MM.")
    f = _filters(conn, None, None, account_id, mese=month)
    return {"filtri": f, "budget": [{
        "categoria": st.category, "conto": scrub(st.account) or "tutti", "limite": eur(st.limit_cents),
        "speso": eur(st.spent_cents), "residuo": eur(st.left_cents), "percentuale": st.pct,
        "stato": {"over": "superato", "warn": "vicino al limite", "ok": "nei limiti"}[st.level],
    } for st in budget_status(conn, month, account_id)]}


def recurring(conn, account_id: int | None) -> dict:
    pp = _private_paypal_names(conn)
    out = []
    for r in conn.execute(
            "SELECT r.*, a.name account, CASE WHEN p.name IS NOT NULL THEN p.name || ' › ' || c.name ELSE c.name END category"
            " FROM recurring r JOIN accounts a ON a.id = r.account_id LEFT JOIN categories c ON c.id = r.category_id"
            " LEFT JOIN categories p ON p.id = c.parent_id WHERE r.status = 'confirmed'"
            + (" AND r.account_id = ?" if account_id else "") + " ORDER BY r.next_due, r.id", (account_id,) if account_id else ()):
        person = norm_text(r["name"]) in pp or norm_text(r["match_value"]) in pp or (
            r["match_field"] != "merchant" and (looks_private(r["name"]) or looks_private(r["match_value"])))
        name = ("Entrata ricorrente da privato" if r["direction"] == "in" else "Pagamento ricorrente a privato") if person \
            else scrub(r["name"])
        out.append({"nome": name, "importo": eur(r["expected_amount_cents"]), "tipo": "entrata" if r["direction"] == "in" else "uscita",
                    "frequenza": CADENCES.get(r["cadence"], r["cadence"]), "prossima_data": r["next_due"],
                    "categoria": r["category"], "conto": scrub(r["account"])})
    return {"filtri": _filters(conn, None, None, account_id), "ricorrenze": out}


def forecast(conn, account_id: int | None, today: date | None = None) -> dict:
    from budget.core.planning.forecast import month_end_forecast

    f = month_end_forecast(conn, account_id, today)
    return {"filtri": _filters(conn, None, None, account_id), "oggi": f.today.isoformat(), "fine_mese": f.month_end.isoformat(),
            "giorni_rimanenti": f.days_left, "saldo_attuale": eur(f.balance_cents),
            "ricorrenze_in_entrata": eur(f.recurring_in_cents), "ricorrenze_in_uscita": eur(f.recurring_out_cents),
            "bollette": eur(f.bills_cents), "addebiti_carta": eur(f.card_cents),
            "spesa_variabile_stimata": eur(f.variable_cents), "spesa_variabile_al_giorno": eur(f.daily_variable_cents),
            "saldo_previsto_fine_mese": eur(f.projected_cents)}


def transactions(conn, start: date, end: date, account_id: int | None, category: str | None = None,
                 merchant: str | None = None, page: int = 1) -> dict:
    """Movimenti che entrano nei totali (stesse regole): data, importo, categoria, esercente, conto. Mai la descrizione."""
    extra, params = "", ()
    if category:
        if not category.isdigit() or not conn.execute("SELECT 1 FROM categories WHERE id = ?", (int(category),)).fetchone():
            raise BadRequest("Categoria non valida: usa l'id di /categories.")
        extra, params = " AND (c.id = ? OR c.parent_id = ?)", (int(category), int(category))
    pp = _private_paypal_names(conn)
    needle = norm_text(merchant or "")
    items = []
    for r in _rows(conn, start, end, account_id, extra, params):
        name, _ = public_name(r, pp)
        if needle and needle not in norm_text(name or ""):
            continue          # la ricerca vale solo sul nome mostrato: mai su nomi nascosti
        items.append({"data": r["booking_date"], "importo": eur(r["amount_cents"]),
                      # «rettifica»: correzione positiva del saldo (es. riconciliazione contanti), non conta come entrata
                      "tipo": ("rettifica" if r["kind"] == "adjustment" else "entrata") if r["amount_cents"] > 0 else "uscita",
                      "categoria": r["category"],
                      "esercente": name, "conto": scrub(r["account"])})
    page = max(1, page)
    pages = max(1, -(-len(items) // PAGE))
    return {"filtri": _filters(conn, start, end, account_id, categoria=int(category) if category else None,
                               esercente=merchant or None, pagina=page),
            "totale_movimenti": len(items), "pagine": pages, "per_pagina": PAGE,
            "movimenti": items[(page - 1) * PAGE:page * PAGE]}
