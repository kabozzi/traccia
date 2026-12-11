"""Riconoscimento di spese ed entrate ricorrenti (abbonamenti, rate, affitto, stipendio).

Criteri: almeno 3 occorrenze della stessa controparte (esercente/controparte/descrizione) sullo
stesso conto, intervallo regolare (settimanale, mensile, bimestrale, trimestrale, annuale) e
importo stabile. Se una controparte ha importi diversi (es. più abbonamenti pagati con PayPal)
si prova a separarli per importo. Le proposte si confermano o si ignorano dalla dashboard;
le ricorrenze confermate non vengono più toccate dal riconoscimento automatico.
"""
from __future__ import annotations

import calendar
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from budget.core.db.connection import now_iso
from budget.core.off_totals import off_totals_sql

CADENCES = [  # (nome, giorni tipici, minimo, massimo)
    ("weekly", 7, 6, 8),
    ("monthly", 30, 26, 35),
    ("bimonthly", 61, 55, 67),
    ("quarterly", 91, 84, 98),
    ("yearly", 365, 350, 380),
]
CADENCE_IT = {"weekly": "settimanale", "monthly": "mensile", "bimonthly": "bimestrale",
              "quarterly": "trimestrale", "yearly": "annuale"}
MIN_OCCURRENCES = 3
MAX_AMOUNT_SPREAD = 0.20     # scostamento massimo dalla mediana (20%)
LOOKBACK_DAYS = 400


@dataclass
class Candidate:
    account_id: int
    match_field: str
    match_value: str
    amount_key_cents: int
    name: str
    direction: str
    category_id: int | None
    cadence: str
    interval_days: int
    expected_amount_cents: int
    tolerance_cents: int
    occurrences: int
    first_date: date
    last_date: date
    next_due: date


MONTHS_STEP = {"monthly": 1, "bimonthly": 2, "quarterly": 3, "yearly": 12}


def add_months(d: date, n: int, day: int | None = None) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(day or d.day, calendar.monthrange(y, m)[1]))


def next_date(d: date, cadence: str, interval_days: int, anchor_day: int | None = None) -> date:
    """Prossima scadenza: per le cadenze mensili stesso giorno del mese (es. il 5 di ogni mese)."""
    if cadence in MONTHS_STEP:
        return add_months(d, MONTHS_STEP[cadence], anchor_day)
    return d + timedelta(days=interval_days)


def _cadence(intervals: list[int]) -> tuple[str, int] | None:
    if not intervals:
        return None
    med = statistics.median(intervals)
    for name, typical, lo, hi in CADENCES:
        if lo <= med <= hi:
            ok = sum(1 for i in intervals if lo - 3 <= i <= hi + 3)
            if ok >= max(2, int(len(intervals) * 0.75)):
                return name, int(round(med))
    return None


def _stable(amounts: list[int]) -> bool:
    med = statistics.median(amounts)
    if med == 0:
        return False
    return all(abs(a - med) <= abs(med) * MAX_AMOUNT_SPREAD for a in amounts)


def _evaluate(rows: list[sqlite3.Row], key: tuple, amount_key: int, today: date) -> Candidate | None:
    if len(rows) < MIN_OCCURRENCES:
        return None
    rows = sorted(rows, key=lambda r: r["booking_date"])
    dates = [date.fromisoformat(r["booking_date"]) for r in rows]
    # più addebiti lo stesso giorno = una sola occorrenza
    uniq = sorted(set(dates))
    if len(uniq) < MIN_OCCURRENCES:
        return None
    intervals = [(b - a).days for a, b in zip(uniq, uniq[1:])]
    cad = _cadence(intervals)
    amounts = [r["amount_cents"] for r in rows]
    if not cad or not _stable(amounts):
        return None
    name, interval = cad
    last = uniq[-1]
    # se è passato più di 2 intervalli dall'ultima volta, probabilmente è finita
    if (today - last).days > interval * 2 + 7:
        return None
    med = int(statistics.median(amounts))
    cats = [r["category_id"] for r in rows if r["category_id"]]
    account_id, field, value = key
    label = rows[-1]["description_clean"] or value
    if amount_key:
        label = f"{label} ({abs(med) / 100:.2f} €)".replace(".", ",")
    return Candidate(
        account_id, field, value, amount_key, label[:80], "out" if med < 0 else "in",
        statistics.mode(cats) if cats else None, name, interval, med,
        max(100, int(abs(med) * 0.10)), len(uniq), uniq[0], last,
        next_date(last, name, interval, int(statistics.median(d.day for d in uniq))))


def detect(conn: sqlite3.Connection, today: date | None = None) -> list[Candidate]:
    today = today or date.today()
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    rows = conn.execute(
        "SELECT t.*, COALESCE(NULLIF(t.merchant,''), NULLIF(t.counterparty,'')) who FROM transactions t"
        " WHERE t.booking_date >= ? AND t.kind IN ('expense','income') AND t.source NOT IN ('system','reconcile')"
        " AND t.category_source != 'system'" + off_totals_sql("t"), (since,)).fetchall()   # escluse le righe create dall'app (es. commissioni ATM)
    from budget.core.cards import has_linked_card, settlement_category_id
    settle_cat = settlement_category_id(conn)
    rows = [r for r in rows if not (r["category_id"] == settle_cat and settle_cat and has_linked_card(conn, r["account_id"]))]
    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if r["who"]:
            field = "merchant" if r["merchant"] else "counterparty"
            groups[(r["account_id"], field, r["who"].strip().lower())].append(r)
    found = []
    for key, items in groups.items():
        for direction in ("out", "in"):
            subset = [r for r in items if (r["amount_cents"] < 0) == (direction == "out")]
            c = _evaluate(subset, key, 0, today)
            if c:
                found.append(c)
                continue
            # stessa controparte, importi diversi: prova a separare per importo esatto
            by_amount: dict[int, list] = defaultdict(list)
            for r in subset:
                by_amount[r["amount_cents"]].append(r)
            for amt, rs in by_amount.items():
                c = _evaluate(rs, key, amt, today)
                if c:
                    found.append(c)
    return found


def refresh(conn: sqlite3.Connection, today: date | None = None) -> dict:
    """Aggiorna le proposte. Non tocca stato e nome scelti dall'utente."""
    stats = {"new": 0, "updated": 0, "removed": 0, "renamed": 0}
    found = detect(conn, today)
    stats["renamed"] = _adopt_generic_choices(conn, found)
    keys = {(c.account_id, c.match_field, c.match_value, c.amount_key_cents) for c in found}
    for r in conn.execute("SELECT * FROM recurring WHERE status='proposed'").fetchall():
        if (r["account_id"], r["match_field"], r["match_value"], r["amount_key_cents"]) not in keys:
            conn.execute("DELETE FROM recurring WHERE id=?", (r["id"],))   # proposta non più valida
            stats["removed"] += 1
    for c in found:
        row = conn.execute(
            "SELECT * FROM recurring WHERE account_id=? AND match_field=? AND match_value=? AND amount_key_cents=?",
            (c.account_id, c.match_field, c.match_value, c.amount_key_cents)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO recurring(account_id, match_field, match_value, amount_key_cents, name, direction, category_id,"
                " cadence, interval_days, expected_amount_cents, tolerance_cents, occurrences, first_date, last_date, next_due)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (c.account_id, c.match_field, c.match_value, c.amount_key_cents, c.name, c.direction, c.category_id,
                 c.cadence, c.interval_days, c.expected_amount_cents, c.tolerance_cents, c.occurrences,
                 c.first_date.isoformat(), c.last_date.isoformat(), c.next_due.isoformat()))
            stats["new"] += 1
        elif row["status"] != "ignored":
            conn.execute(
                "UPDATE recurring SET cadence=?, interval_days=?, expected_amount_cents=?, tolerance_cents=?, occurrences=?,"
                " first_date=?, last_date=?, next_due=?, updated_at=? WHERE id=?",
                (c.cadence, c.interval_days, c.expected_amount_cents, c.tolerance_cents, c.occurrences,
                 c.first_date.isoformat(), c.last_date.isoformat(), c.next_due.isoformat(), now_iso(), row["id"]))
            stats["updated"] += 1
    return stats


GENERIC_PAYEES = ("paypal",)   # intermediari: quando il vero esercente diventa noto, la ricorrenza va trasferita


def _adopt_generic_choices(conn: sqlite3.Connection, found: list[Candidate]) -> int:
    """Se una ricorrenza confermata/ignorata era intestata a un intermediario (es. "PayPal 10,99 €") e ora lo
    stesso addebito risulta con il nome vero (es. "Spotify"), la scelta dell'utente passa alla nuova ricorrenza."""
    moved = 0
    for old in conn.execute(
            f"SELECT * FROM recurring WHERE status IN ('confirmed','ignored') AND lower(match_value) IN "
            f"({','.join('?' * len(GENERIC_PAYEES))})", GENERIC_PAYEES).fetchall():
        match = [c for c in found if c.account_id == old["account_id"] and c.match_value not in GENERIC_PAYEES
                 and c.expected_amount_cents == old["expected_amount_cents"] and c.cadence == old["cadence"]]
        if len(match) != 1:
            continue
        c = match[0]
        conn.execute("DELETE FROM recurring WHERE account_id=? AND match_field=? AND match_value=? AND amount_key_cents=?"
                     " AND status='proposed'", (c.account_id, c.match_field, c.match_value, c.amount_key_cents))
        conn.execute("UPDATE recurring SET match_field=?, match_value=?, amount_key_cents=?, name=?, category_id=COALESCE(?, category_id),"
                     " updated_at=? WHERE id=?",
                     (c.match_field, c.match_value, c.amount_key_cents, c.name, c.category_id, now_iso(), old["id"]))
        moved += 1
    return moved


def set_status(conn: sqlite3.Connection, rec_id: int, status: str) -> None:
    if status not in ("proposed", "confirmed", "ignored"):
        raise ValueError("stato non valido")
    conn.execute("UPDATE recurring SET status=?, updated_at=? WHERE id=?", (status, now_iso(), rec_id))


@dataclass
class Occurrence:
    recurring_id: int
    name: str
    due: date
    amount_cents: int
    confirmed: bool


GRACE_DAYS = {"weekly": 3, "monthly": 7, "bimonthly": 10, "quarterly": 14, "yearly": 21}


def upcoming(conn: sqlite3.Connection, start: date, end: date, account_id: int | None = None,
             include_proposed: bool = True, today: date | None = None) -> list[Occurrence]:
    """Occorrenze attese tra start (incluso) ed end (incluso), già pagate escluse.
    Con today: una scadenza passata da più di GRACE_DAYS senza movimento si considera saltata."""
    statuses = ("confirmed", "proposed") if include_proposed else ("confirmed",)
    q = f"SELECT * FROM recurring WHERE status IN ({','.join('?' * len(statuses))})"
    params: list = list(statuses)
    if account_id:
        q += " AND account_id=?"
        params.append(account_id)
    out = []
    for r in conn.execute(q, params):
        due = date.fromisoformat(r["next_due"])
        last = date.fromisoformat(r["last_date"])
        anchor = due.day
        while due <= end:
            late = today is not None and (today - due).days > GRACE_DAYS.get(r["cadence"], 7)
            if due >= start and due > last and not late:
                out.append(Occurrence(r["id"], r["name"], due, r["expected_amount_cents"], r["status"] == "confirmed"))
            due = next_date(due, r["cadence"], r["interval_days"], anchor)
    return sorted(out, key=lambda o: o.due)


WEEKDAYS_IT = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]


def matching_transactions(conn: sqlite3.Connection, r: sqlite3.Row | dict, today: date | None = None) -> list[dict]:
    """I movimenti che compongono una ricorrenza (stessi criteri del riconoscimento)."""
    today = today or date.today()
    since = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    sign = "< 0" if r["direction"] == "out" else "> 0"
    q = (f"SELECT id, booking_date, amount_cents, description_clean, description_raw, bank_category FROM transactions"
         f" WHERE account_id=? AND booking_date >= ? AND amount_cents {sign} AND kind IN ('expense','income')"
         f" AND source NOT IN ('system','reconcile') AND category_source != 'system'{off_totals_sql('')}"
         f" AND lower(trim(COALESCE(NULLIF(merchant,''), NULLIF(counterparty,''), ''))) = ?")
    params: list = [r["account_id"], since, r["match_value"]]
    if r["amount_key_cents"]:
        q += " AND amount_cents = ?"
        params.append(r["amount_key_cents"])
    rows = [dict(x) for x in conn.execute(q + " ORDER BY booking_date", params)]
    prev = None
    for x in rows:
        d = date.fromisoformat(x["booking_date"])
        x["weekday"] = WEEKDAYS_IT[d.weekday()]
        x["gap_days"] = (d - prev).days if prev else None
        prev = d
    return rows


def regularity_note(r: sqlite3.Row | dict, txs: list[dict]) -> str:
    if not txs:
        return ""
    days = [date.fromisoformat(t["booking_date"]) for t in txs]
    gaps = [t["gap_days"] for t in txs if t["gap_days"]]
    if r["cadence"] == "weekly":
        wd = statistics.mode(d.weekday() for d in days)
        same = sum(1 for d in days if d.weekday() == wd)
        return f"di solito di {WEEKDAYS_IT[wd]} ({same} volte su {len(days)}), ogni {round(statistics.median(gaps))} giorni circa"
    dom = [d.day for d in days]
    spread = max(dom) - min(dom)
    when = f"sempre il giorno {dom[0]}" if spread == 0 else f"tra il giorno {min(dom)} e il {max(dom)} del mese"
    return f"{when}, ogni {round(statistics.median(gaps))} giorni circa" if gaps else when
