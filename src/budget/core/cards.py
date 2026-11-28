"""Carta di credito come conto a sé, con addebito mensile su un conto bancario.

Regole (scelte dall'utente):
- l'addebito mensile sul conto bancario («Addebito Carta …») resta una SPESA di quel conto;
- gli acquisti della carta si vedono e si analizzano nel conto Carta;
- nei totali di «Tutti i conti» gli acquisti della carta NON si sommano (sarebbero contati due volte:
  una come acquisto, una come addebito);
- gli acquisti non ancora addebitati compaiono, sul conto di addebito e su «Tutti i conti», come spesa
  prevista alla data del prossimo addebito.

Ciclo: si assume l'estratto per mese solare (acquisti di novembre → addebito nel mese successivo al giorno
settle_day). È una stima: il giorno è ricavato dagli addebiti passati.
"""
from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

SETTLEMENT_SLUG = "finanza/saldo-carta-di-credito"
SETTLEMENT_LIKE = "addebito carta%"
DEFAULT_SETTLE_DAY = 15
# una carta «spiega» gli addebiti sul conto solo se ha davvero dei movimenti: una carta mai usata (o letta da poco
# e ancora vuota) non deve togliere gli addebiti «Addebito Carta» dalla previsione del conto
_HAS_TX = "EXISTS (SELECT 1 FROM transactions x WHERE x.account_id = accounts.id)"
SETTLED_CARDS_SQL = f"SELECT id FROM accounts WHERE kind='card' AND settles_to_account_id IS NOT NULL AND {_HAS_TX}"


def exclude_cards_sql(alias: str = "t") -> str:
    """Frammento SQL per i totali di «Tutti i conti»: esclude le carte addebitate su un conto."""
    col = f"{alias}.account_id" if alias else "account_id"
    return f" AND {col} NOT IN ({SETTLED_CARDS_SQL})"


def settled_card_ids(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute(SETTLED_CARDS_SQL)}


def has_linked_card(conn: sqlite3.Connection, account_id: int | None) -> bool:
    """Il conto (o, con None, almeno un conto) riceve l'addebito di una carta che l'app segue come conto a sé."""
    q = f"SELECT 1 FROM accounts WHERE kind='card' AND is_active=1 AND settles_to_account_id IS NOT NULL AND {_HAS_TX}"
    return bool(conn.execute(q + (" AND settles_to_account_id=?" if account_id else ""),
                             (account_id,) if account_id else ()).fetchone())


def settlement_category_id(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM categories WHERE slug=?", (SETTLEMENT_SLUG,)).fetchone()
    return row[0] if row else None


def is_settlement_sql(alias: str = "t") -> str:
    """Condizione SQL: il movimento è un addebito mensile della carta su un conto bancario."""
    cid = "(SELECT id FROM categories WHERE slug='%s')" % SETTLEMENT_SLUG
    # COALESCE: con categoria mancante il confronto darebbe NULL e «NOT (…)» escluderebbe anche movimenti normali
    return (f"(lower(COALESCE({alias}.bank_category,'')) LIKE '{SETTLEMENT_LIKE}'"
            f" OR COALESCE({alias}.category_id, -1) = COALESCE({cid}, -2))")


def link_cards(conn: sqlite3.Connection) -> list[str]:
    """Collega ogni carta attiva al conto su cui arrivano i suoi addebiti (quello con più «Addebito Carta»)
    e ne ricava il giorno di addebito. Rinomina «Carta ****NNNN» in «Carta MPS» se l'addebito è su un conto MPS."""
    out = []
    cards = conn.execute("SELECT * FROM accounts WHERE kind='card' AND is_active=1").fetchall()
    for c in cards:
        if c["settles_to_account_id"]:
            continue
        best = conn.execute(
            "SELECT t.account_id, COUNT(*) n FROM transactions t JOIN accounts a ON a.id=t.account_id"
            f" WHERE a.kind='bank' AND t.amount_cents < 0 AND {is_settlement_sql('t')}"
            " GROUP BY t.account_id ORDER BY n DESC LIMIT 1").fetchone()
        if not best:
            continue
        days = [int(r[0][8:10]) for r in conn.execute(
            f"SELECT booking_date FROM transactions t WHERE account_id=? AND {is_settlement_sql('t')}", (best[0],))]
        day = int(median(days)) if days else DEFAULT_SETTLE_DAY
        bank = conn.execute("SELECT name FROM accounts WHERE id=?", (best[0],)).fetchone()["name"]
        name = c["name"]
        if name.startswith("Carta ****") and bank.upper().startswith("MPS"):
            name = "Carta MPS"
        conn.execute("UPDATE accounts SET settles_to_account_id=?, settle_day=?, name=? WHERE id=?",
                     (best[0], day, name, c["id"]))
        out.append(f"{name} → addebito su {bank} intorno al giorno {day}")
    return out


def debit_date(cycle_month: str, settle_day: int) -> date:
    """Data di addebito degli acquisti del mese cycle_month (AAAA-MM): il mese dopo, al giorno settle_day."""
    y, m = map(int, cycle_month.split("-"))
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(y, m, min(settle_day, calendar.monthrange(y, m)[1]))


@dataclass
class PendingDebit:
    card_id: int
    card: str
    cycle_month: str
    debit_date: date           # data prevista (o oggi, se la data prevista è passata e l'addebito non è arrivato)
    amount_cents: int          # negativo: spesa prevista
    late: bool = False         # data prevista passata, addebito non ancora visto sul conto
    estimate: bool = False     # stima dagli estratti passati (la carta non fornisce i suoi movimenti)
    account_id: int | None = None   # conto su cui arriva l'addebito


SETTLE_WINDOW_DAYS = 45    # oltre questi giorni dalla data prevista, un ciclo senza addebito non è più una previsione
MATCH_TOLERANCE_DAYS = 12  # un addebito paga il ciclo la cui data prevista è più vicina, entro questa tolleranza


def _settled_cycles(conn: sqlite3.Connection, bank_id: int, cycles: list[str], day: int) -> set[str]:
    """Cicli già addebitati: ogni «Addebito Carta» sul conto si abbina al ciclo con la data prevista più vicina
    (entro MATCH_TOLERANCE_DAYS); un addebito vale per un solo ciclo."""
    debits = [date.fromisoformat(r[0]) for r in conn.execute(
        f"SELECT booking_date FROM transactions t WHERE account_id=? AND amount_cents < 0 AND {is_settlement_sql('t')}"
        " ORDER BY booking_date", (bank_id,))]
    expected = {m: debit_date(m, day) for m in cycles}
    done: set[str] = set()
    for d in debits:
        free = [(abs((e - d).days), m) for m, e in expected.items() if m not in done]
        free = [x for x in free if x[0] <= MATCH_TOLERANCE_DAYS]
        if free:
            done.add(min(free)[1])
    return done


def pending(conn: sqlite3.Connection, card_id: int, today: date | None = None) -> list[PendingDebit]:
    """Acquisti della carta non ancora addebitati, per ciclo (mese solare). Un ciclo resta in previsione finché
    sul conto non arriva davvero il suo addebito: non basta che sia passata la data prevista."""
    today = today or date.today()
    c = conn.execute("SELECT * FROM accounts WHERE id=?", (card_id,)).fetchone()
    if not c or c["kind"] != "card":
        return []
    day = c["settle_day"] or DEFAULT_SETTLE_DAY
    rows = conn.execute(
        "SELECT substr(booking_date,1,7) m, SUM(amount_cents) s FROM transactions"
        " WHERE account_id=? AND kind != 'transfer' AND booking_date <= ? GROUP BY m ORDER BY m",
        (card_id, today.isoformat())).fetchall()
    first = conn.execute("SELECT MIN(booking_date) FROM transactions WHERE account_id=?", (card_id,)).fetchone()[0]
    settled = _settled_cycles(conn, c["settles_to_account_id"], [r["m"] for r in rows], day) if c["settles_to_account_id"] else set()
    out = []
    for r in rows:
        if r["m"] in settled or r["s"] >= 0:
            continue
        when = debit_date(r["m"], day)
        if when < today - timedelta(days=SETTLE_WINDOW_DAYS):
            continue   # ciclo vecchio senza addebito visto (es. prima dei dati del conto): non è più una previsione
        if first and r["m"] == first[:7] and when < today:
            continue   # primo ciclo parziale (dati della carta da metà mese) già scaduto: il suo addebito è precedente ai dati
        late = when < today
        out.append(PendingDebit(card_id, c["name"], r["m"], today if late else when, r["s"], late))
    return out


ESTIMATE_LAST_N = 3


def estimated_debits(conn: sqlite3.Connection, account_id: int | None, today: date | None = None) -> list[PendingDebit]:
    """Quando i movimenti della carta non sono disponibili: addebito del mese stimato come media degli ultimi
    estratti addebitati sul conto, previsto al giorno abituale. Compare dal 1° del mese finché non arriva
    l'addebito vero (o «atteso a giorni» se tarda)."""
    today = today or date.today()
    if account_id:
        banks = [account_id]
    else:
        banks = [r[0] for r in conn.execute(
            f"SELECT DISTINCT t.account_id FROM transactions t JOIN accounts a ON a.id=t.account_id"
            f" WHERE a.kind='bank' AND a.is_active=1 AND t.amount_cents < 0 AND {is_settlement_sql('t')}")]
    out = []
    for b in banks:
        if has_linked_card(conn, b):
            continue   # c'è una carta con i suoi movimenti: la previsione usa gli acquisti veri
        rows = conn.execute(
            f"SELECT booking_date, amount_cents FROM transactions t WHERE account_id=? AND amount_cents < 0"
            f" AND {is_settlement_sql('t')} AND booking_date <= ? ORDER BY booking_date DESC",
            (b, today.isoformat())).fetchall()
        if len(rows) < 2:
            continue   # servono almeno due estratti per una stima
        day = int(median(int(r["booking_date"][8:10]) for r in rows))
        expected = date(today.year, today.month, min(day, calendar.monthrange(today.year, today.month)[1]))
        arrived = any(abs((date.fromisoformat(r["booking_date"]) - expected).days) <= MATCH_TOLERANCE_DAYS
                      for r in rows)
        if arrived:
            continue   # l'addebito di questo mese è già sul conto
        if today > expected + timedelta(days=MATCH_TOLERANCE_DAYS):
            continue   # troppo oltre il giorno abituale senza addebito: questo mese probabilmente non c'è estratto
        last = [r["amount_cents"] for r in rows[:ESTIMATE_LAST_N]]
        amount = round(sum(last) / len(last))
        prev = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        late = expected < today
        name = conn.execute("SELECT name FROM accounts WHERE kind='card' AND settles_to_account_id=? LIMIT 1",
                            (b,)).fetchone()
        out.append(PendingDebit(None, (name[0] if name else "Carta"), prev, today if late else expected, amount,
                                late, True, b))
    return out


def pending_for(conn: sqlite3.Connection, account_id: int | None, today: date | None = None) -> list[PendingDebit]:
    """Addebiti futuri delle carte: per un conto bancario quelli delle sue carte, per «Tutti i conti» tutti."""
    q = f"SELECT id FROM accounts WHERE kind='card' AND is_active=1 AND settles_to_account_id IS NOT NULL AND {_HAS_TX}"
    params: tuple = ()
    if account_id:
        q += " AND settles_to_account_id=?"
        params = (account_id,)
    out = []
    for (cid,) in conn.execute(q, params).fetchall():
        out += pending(conn, cid, today)
    out += estimated_debits(conn, account_id, today)   # carte senza movimenti: stima dagli estratti passati
    return sorted(out, key=lambda p: p.debit_date)


def mark_card_payments(conn: sqlite3.Connection, window_days: int = 20) -> int:
    """Sul conto carta, il pagamento ricevuto dal conto bancario (accredito pari a un addebito «Addebito Carta»)
    è un trasferimento, non un'entrata."""
    n = 0
    for c in conn.execute("SELECT id, settles_to_account_id FROM accounts WHERE kind='card' AND settles_to_account_id IS NOT NULL").fetchall():
        for t in conn.execute("SELECT id, booking_date, amount_cents FROM transactions WHERE account_id=? AND amount_cents > 0"
                              " AND kind != 'transfer'", (c[0],)).fetchall():
            d = date.fromisoformat(t["booking_date"])
            twin = conn.execute(
                f"SELECT 1 FROM transactions t WHERE account_id=? AND amount_cents=? AND {is_settlement_sql('t')}"
                " AND booking_date BETWEEN ? AND ?",
                (c[1], -t["amount_cents"], (d - timedelta(days=window_days)).isoformat(),
                 (d + timedelta(days=window_days)).isoformat())).fetchone()
            if twin:
                conn.execute("UPDATE transactions SET kind='transfer', needs_review=0 WHERE id=?", (t["id"],))
                n += 1
    return n
