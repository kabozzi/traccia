"""Collegamento bancario: autorizzazione, consenso, sincronizzazione giornaliera, storico unico.

Regole chiave:
- Lo storico oltre 90 giorni si scarica UNA volta: dopo il primo collegamento la sincronizzazione
  normale resta bloccata finché lo storico non è fatto (o esplicitamente saltato), così la prima
  chiamata ai movimenti è proprio quella dello storico. Il dry-run NON chiama la banca.
- Consenso: scadenza salvata; avvisi a 7, 1 e 0 giorni; errori di autorizzazione = revoca immediata.
- Dopo un'interruzione, la sincronizzazione riparte dall'ultimo giorno coperto; se il buco supera
  i 90 giorni viene registrato e serve l'export CSV/Excel per quel periodo.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Protocol

from budget.core.banking.enrich import EnrichStats, match as enrich_match, provider_for, store as enrich_store
from budget.core.banking.matching import find_file_twin
from budget.core.banking.models import BankClient, BankTx, ConsentError
from budget.core.categorize.rules import first_match, load_rules
from budget.core.cleaning.mps import apply_aliases, clean
from budget.core.db.connection import now_iso, transaction
from budget.core.importing.dedup import KeyGenerator
from budget.core.importing.service import recompute_opening_balance
from budget.core.masking import iban_hash, mask_iban, mask_secret, mask_sensitive_text
from budget.core.ports import Message
from budget.core.categorize.engine import categorize_tx
from budget.core.transactions import apply_rule_outcome, get_tx, insert_tx

log = logging.getLogger("budget.banking")
SYNC_WINDOW_DAYS = 89          # oltre 90 giorni MPS richiede un'autenticazione aggiuntiva
OVERLAP_DAYS = 7               # rilegge l'ultima settimana per i movimenti contabilizzati in ritardo
ALERT_DAYS = (7, 1, 0)
DEFAULT_VALIDITY_DAYS = 90
MAX_VALIDITY_DAYS = 180
HISTORY_HINT_DAYS = 5 * 365   # punto di partenza indicativo per lo storico "longest"


class BankingError(RuntimeError):
    pass


class HistoryPendingError(BankingError):
    pass


class SessionStore(Protocol):
    def get(self, connection_id: int) -> str | None: ...
    def set(self, connection_id: int, session_id: str) -> None: ...
    def delete(self, connection_id: int) -> None: ...


# ------------------------------------------------------------------ utilità

def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    return _utc(datetime.fromisoformat(s.replace("Z", "+00:00")))


def days_left(valid_until: str | None, now: datetime) -> int | None:
    vu = _parse_dt(valid_until)
    if vu is None:
        return None
    return (vu.astimezone(now.tzinfo or timezone.utc).date() - now.date()).days


def connection_by_id(conn: sqlite3.Connection, cid: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM bank_connections WHERE id=?", (cid,)).fetchone()
    if not row:
        raise BankingError("collegamento bancario inesistente")
    return row


def find_aspsp(aspsps: list[dict], name_hint: str) -> dict | None:
    hint = name_hint.casefold()
    exact = [a for a in aspsps if a.get("name", "").casefold() == hint]
    if exact:
        return exact[0]
    part = [a for a in aspsps if hint in a.get("name", "").casefold()]
    return part[0] if len(part) == 1 else (part[0] if part else None)


def consent_validity_days(aspsp: dict | None) -> int:
    secs = (aspsp or {}).get("maximum_consent_validity")
    if not secs:
        return DEFAULT_VALIDITY_DAYS
    return max(1, min(MAX_VALIDITY_DAYS, int(secs) // 86400))


# ------------------------------------------------------------------ autorizzazione

def begin_auth(conn: sqlite3.Connection, client: BankClient, *, aspsp_name: str, country: str, purpose: str,
               redirect_url: str, validity_days: int, now: datetime | None = None) -> str:
    now = _utc(now or datetime.now(timezone.utc))
    state = secrets.token_urlsafe(24)
    valid_until = (now + timedelta(days=validity_days)).replace(microsecond=0).isoformat()
    url = client.start_auth(aspsp_name, country, valid_until, redirect_url, state)
    conn.execute("INSERT INTO bank_auth_requests(state, purpose, aspsp_name, aspsp_country, valid_until)"
                 " VALUES (?,?,?,?,?)", (state, purpose, aspsp_name, country, valid_until))
    return url


@dataclass
class CallbackParams:
    code: str | None
    state: str | None
    error: str | None
    error_description: str | None


def parse_callback(url_or_query: str) -> CallbackParams:
    text = (url_or_query or "").strip()
    query = urllib.parse.urlsplit(text).query if "://" in text or text.startswith("/") else text.lstrip("?")
    q = urllib.parse.parse_qs(query)
    g = lambda k: (q.get(k) or [None])[0]  # noqa: E731
    return CallbackParams(g("code"), g("state"), g("error"), g("error_description"))


@dataclass
class AuthResult:
    connection_id: int
    purpose: str
    accounts: list[str]
    valid_until: str | None
    history_ready: bool
    gap_days: int | None = None
    messages: list[str] = field(default_factory=list)


def _map_account(conn: sqlite3.Connection, ref, aspsp_name: str) -> tuple[int, bool]:
    """Associa un conto della banca a un conto dell'app. Ritorna (account_id, era_già_presente)."""
    if ref.iban:
        h = iban_hash(ref.iban)
        row = conn.execute("SELECT id FROM accounts WHERE iban_hash=?", (h,)).fetchone()
        if row:
            return row["id"], True
        free = conn.execute("SELECT id FROM accounts WHERE kind='bank' AND iban_hash IS NULL ORDER BY id").fetchall()
        if len(free) == 1 and not conn.execute(
                "SELECT 1 FROM accounts WHERE kind='bank' AND iban_hash IS NOT NULL").fetchone():
            conn.execute("UPDATE accounts SET iban_hash=?, iban_masked=?, updated_at=? WHERE id=?",
                         (h, mask_iban(ref.iban), now_iso(), free[0]["id"]))
            return free[0]["id"], True
        name = f"{aspsp_name.split()[-1] if aspsp_name else 'Conto'} {mask_iban(ref.iban)[-4:]}"
        if aspsp_name.lower().startswith("banca monte dei paschi"):
            name = f"MPS {mask_iban(ref.iban)[-4:]}"
        cur = conn.execute("INSERT INTO accounts(name, kind, provider, iban_hash, iban_masked, sort_order, is_active)"
                           " VALUES (?, 'bank', 'enablebanking', ?, ?, 5, 1)", (name, h, mask_iban(ref.iban)))
        return cur.lastrowid, False
    ident = ref.masked_id or (f"…{ref.uid[-4:]}" if ref.uid else "")
    key = hashlib.sha256(f"uid:{ref.uid}".encode()).hexdigest()
    row = conn.execute("SELECT id FROM accounts WHERE external_uid=?", (key,)).fetchone()
    if row:
        return row["id"], True
    kind = "card" if ref.kind == "card" else "other"
    name = f"Carta {ident}".strip() if kind == "card" else f"Conto {ident}".strip()
    cur = conn.execute("INSERT INTO accounts(name, kind, provider, external_uid, number_masked, sort_order, is_active)"
                       " VALUES (?, ?, 'enablebanking', ?, ?, 6, 1)", (name, kind, key, ref.masked_id))
    return cur.lastrowid, False


def _enrich_account(conn: sqlite3.Connection, provider: str) -> int:
    """Conto tecnico (nascosto) a cui appoggiare il collegamento di arricchimento."""
    row = conn.execute("SELECT id FROM accounts WHERE name=? AND kind='other'", (provider,)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO accounts(name, kind, provider, sort_order, is_active)"
                        " VALUES (?, 'other', 'enablebanking', 9, 0)", (provider,)).lastrowid


def complete_auth(conn: sqlite3.Connection, client: BankClient, store: SessionStore, callback: str,
                  now: datetime | None = None) -> AuthResult:
    now = _utc(now or datetime.now(timezone.utc))
    p = parse_callback(callback)
    if not p.state:
        raise BankingError("indirizzo non valido: manca il parametro state")
    req = conn.execute("SELECT * FROM bank_auth_requests WHERE state=?", (p.state,)).fetchone()
    if not req:
        raise BankingError("richiesta di autorizzazione sconosciuta (state non corrisponde)")
    if req["used_at"]:
        raise BankingError("questo indirizzo di ritorno è già stato usato")
    if _parse_dt(req["created_at"]) < now - timedelta(hours=2):
        raise BankingError("richiesta di autorizzazione scaduta: ricomincia il collegamento")
    if p.error:
        conn.execute("UPDATE bank_auth_requests SET used_at=?, result=? WHERE id=?",
                     (now_iso(), f"errore: {p.error}", req["id"]))
        raise BankingError(f"la banca ha restituito un errore: {p.error_description or p.error}")
    if not p.code:
        raise BankingError("indirizzo non valido: manca il parametro code")

    session = client.create_session(p.code)
    conn.execute("UPDATE bank_auth_requests SET used_at=?, result='ok' WHERE id=?", (now_iso(), req["id"]))

    existing = conn.execute("SELECT * FROM bank_connections WHERE aspsp_name=? AND aspsp_country=?",
                            (req["aspsp_name"], req["aspsp_country"])).fetchone()
    valid_until = session.valid_until or req["valid_until"]
    if existing:
        cid = existing["id"]
        conn.execute("UPDATE bank_connections SET status='active', session_ref=?, valid_until=?, authorized_at=?,"
                     " last_error=NULL, updated_at=? WHERE id=?",
                     (mask_secret(session.session_id), valid_until, now_iso(), now_iso(), cid))
    else:
        cur = conn.execute(
            "INSERT INTO bank_connections(aspsp_name, aspsp_country, session_ref, status, valid_until, authorized_at, mode,"
            " history_status) VALUES (?,?,?,'active',?,?,?,?)",
            (req["aspsp_name"], req["aspsp_country"], mask_secret(session.session_id), valid_until, now_iso(),
             "enrich" if provider_for(req["aspsp_name"]) else "account",
             "skipped" if provider_for(req["aspsp_name"]) else "not_started"))
        cid = cur.lastrowid
    store.set(cid, session.session_id)

    previous = {r["account_id"]: r["enabled"] for r in conn.execute(
        "SELECT account_id, enabled FROM bank_connection_accounts WHERE connection_id=?", (cid,))}
    conn.execute("DELETE FROM bank_connection_accounts WHERE connection_id=?", (cid,))
    names, disabled = [], []
    single = len(session.accounts) == 1
    enrich_provider = provider_for(req["aspsp_name"])
    for ref in session.accounts:
        if enrich_provider:
            acc_id, existed = _enrich_account(conn, enrich_provider), True
        else:
            acc_id, existed = _map_account(conn, ref, req["aspsp_name"])
        # al rinnovo si mantiene la scelta precedente; al primo collegamento si attivano solo i conti
        # già presenti nell'app (es. MPS importato da Excel) o l'unico conto della sessione
        enabled = previous.get(acc_id, 1 if (existed or single) else 0)
        label = ref.name or ("carta" if ref.kind == "card" else None)
        conn.execute("INSERT OR REPLACE INTO bank_connection_accounts(connection_id, account_id, provider_account_uid,"
                     " enabled, label) VALUES (?,?,?,?,?)", (cid, acc_id, ref.uid, enabled, label))
        conn.execute("UPDATE accounts SET provider='enablebanking', updated_at=? WHERE id=?", (now_iso(), acc_id))
        if not existed:
            conn.execute("UPDATE accounts SET is_active=? WHERE id=?", (enabled, acc_id))
        name = conn.execute("SELECT name FROM accounts WHERE id=?", (acc_id,)).fetchone()["name"]
        (names if enabled else disabled).append(name)
    if not names and session.accounts:
        raise BankingError("nessun conto da sincronizzare: attivane uno dalla pagina Banca")

    row = connection_by_id(conn, cid)
    history_ready = False
    if row["history_status"] == "not_started":
        conn.execute("UPDATE bank_connections SET history_status='ready', updated_at=? WHERE id=?", (now_iso(), cid))
        history_ready = True
    res = AuthResult(cid, req["purpose"], names, valid_until, history_ready)
    if disabled:
        res.messages.append(f"Altri conti trovati e NON sincronizzati: {', '.join(disabled)}. "
                            "Puoi attivarli dalla pagina Banca (attenzione alle carte: le loro spese arrivano già "
                            "sul conto come addebito mensile).")

    if row["last_synced_date"]:
        gap = (now.date() - date.fromisoformat(row["last_synced_date"])).days
        res.gap_days = gap
        if gap > SYNC_WINDOW_DAYS:
            gap_from = date.fromisoformat(row["last_synced_date"]) + timedelta(days=1)
            gap_to = now.date() - timedelta(days=SYNC_WINDOW_DAYS + 1)
            for acc in conn.execute("SELECT account_id FROM bank_connection_accounts WHERE connection_id=?", (cid,)):
                conn.execute("INSERT INTO coverage_gaps(account_id, gap_from, gap_to, reason) VALUES (?,?,?,?)",
                             (acc["account_id"], gap_from.isoformat(), gap_to.isoformat(),
                              "interruzione oltre 90 giorni: importa l'export Excel/CSV di questo periodo"))
            res.messages.append(f"Dal {gap_from:%d/%m/%Y} al {gap_to:%d/%m/%Y} la banca non fornisce più i movimenti: "
                                "importa l'export Excel di quel periodo.")
    return res


# ------------------------------------------------------------------ import movimenti dall'API

@dataclass
class TxCounts:
    new: int = 0
    duplicate: int = 0
    linked: int = 0
    pending_skipped: int = 0
    to_review: int = 0


def _api_line_key(tx: BankTx, keys: KeyGenerator) -> str:
    if tx.external_id:
        return f"ext:{hashlib.sha256(tx.external_id.encode()).hexdigest()[:32]}"
    return "api" + keys.key(tx.booking_date, tx.amount_cents, tx.description)[1:]  # "h:" -> "api:"


def import_bank_txs(conn: sqlite3.Connection, account_id: int, txs: list[BankTx], keys: KeyGenerator,
                    batch_id: int | None) -> TxCounts:
    counts = TxCounts()
    rules = load_rules(conn)
    for t in txs:
        if t.status == "pending":
            counts.pending_skipped += 1   # si importano solo i movimenti contabilizzati
            continue
        line_key = _api_line_key(t, keys)
        ext = line_key if t.external_id else None
        if conn.execute("SELECT 1 FROM transactions WHERE account_id=? AND (line_key=? OR external_id=?)",
                        (account_id, line_key, line_key)).fetchone():
            if t.mcc:   # codice esercente arrivato dopo: completa il movimento già presente
                conn.execute("UPDATE transactions SET mcc=? WHERE account_id=? AND (line_key=? OR external_id=?)"
                             " AND mcc IS NULL", (t.mcc, account_id, line_key, line_key))
            counts.duplicate += 1
            continue
        twin = find_file_twin(conn, account_id, t.booking_date, t.amount_cents)
        if twin:
            conn.execute("UPDATE transactions SET external_id=?, mcc=COALESCE(mcc, ?), updated_at=?"
                         " WHERE account_id=? AND line_key=?", (line_key, t.mcc, now_iso(), account_id, twin))
            counts.linked += 1
            continue
        c = apply_aliases(conn, clean(t.bank_category or "", t.description))
        counterparty = c.counterparty or (mask_sensitive_text(t.counterparty) if t.counterparty else None)
        desc_clean = c.description_clean if c.merchant or c.counterparty else (
            (t.counterparty or t.bank_category or t.description[:80] or "Movimento").strip())
        tx_id = insert_tx(
            conn, account_id=account_id, booking_date=t.booking_date.isoformat(),
            value_date=t.value_date.isoformat() if t.value_date else None, operation_at=c.operation_at,
            amount_cents=t.amount_cents, currency=t.currency, bank_category=t.bank_category,
            description_raw=mask_sensitive_text(t.description), description_clean=mask_sensitive_text(desc_clean),
            merchant=c.merchant, counterparty=counterparty, location=c.location, external_id=ext,
            line_key=line_key, dedup_key=line_key, kind="expense" if t.amount_cents < 0 else "income",
            source="enablebanking", import_batch_id=batch_id, mcc=t.mcc,
        )
        categorize_tx(conn, tx_id, rules, withdrawn_cents=c.atm_withdrawn_cents)
        counts.new += 1
        counts.to_review += get_tx(conn, tx_id)["needs_review"]
    return counts


def _store_balances(conn: sqlite3.Connection, balances, account_id: int, today: date) -> None:
    for b in balances:
        if b.balance_type not in ("booked", "available"):
            continue
        conn.execute(
            "INSERT INTO balances(account_id, as_of, amount_cents, balance_type, source) VALUES (?,?,?,?, 'enablebanking')"
            " ON CONFLICT(account_id, as_of, balance_type, source) DO UPDATE SET amount_cents=excluded.amount_cents",
            (account_id, (b.reference_date or today).isoformat(), b.amount_cents, b.balance_type))


# ------------------------------------------------------------------ sincronizzazione

@dataclass
class SyncResult:
    connection_id: int
    kind: str
    date_from: str | None
    date_to: str
    counts: TxCounts
    pages: int = 0
    messages: list[str] = field(default_factory=list)


def _session_or_fail(store: SessionStore, cid: int) -> str:
    sid = store.get(cid)
    if not sid:
        raise ConsentError("sessione non trovata: serve una nuova autorizzazione")
    return sid


def _mark_consent_lost(conn: sqlite3.Connection, cid: int, err: Exception) -> None:
    conn.execute("UPDATE bank_connections SET status='revoked', last_error=?, updated_at=? WHERE id=?",
                 (str(err)[:300], now_iso(), cid))


def sync_connection(conn: sqlite3.Connection, client: BankClient, store: SessionStore, cid: int,
                    today: date | None = None, kind: str = "daily",
                    balances_ok: Callable[[str], bool] | None = None) -> SyncResult:
    """Sincronizza gli ultimi giorni (finestra di 89 giorni al massimo). Gestisce le proprie transazioni.
    balances_ok(uid): se False la lettura dei saldi viene saltata (quota della banca quasi finita)."""
    today = today or date.today()
    row = connection_by_id(conn, cid)
    if row["status"] != "active":
        raise ConsentError(f"collegamento non attivo (stato: {row['status']})")
    if row["history_status"] in ("ready", "in_progress"):
        raise HistoryPendingError("prima scarica lo storico (operazione unica) oppure scegli di saltarlo")
    _session_or_fail(store, cid)

    earliest = today - timedelta(days=SYNC_WINDOW_DAYS)
    if row["last_synced_date"]:
        start = date.fromisoformat(row["last_synced_date"]) - timedelta(days=OVERLAP_DAYS)
        date_from = max(start, earliest)
    else:
        date_from = earliest
    res = SyncResult(cid, kind, date_from.isoformat(), today.isoformat(), TxCounts())
    accounts = conn.execute("SELECT * FROM bank_connection_accounts WHERE connection_id=? AND enabled=1", (cid,)).fetchall()

    run_id = conn.execute("INSERT INTO sync_runs(connection_id, kind, date_from, date_to, status) VALUES (?,?,?,?, 'running')",
                          (cid, kind, res.date_from, res.date_to)).lastrowid
    try:
        for acc in accounts:
            uid = acc["provider_account_uid"]
            # prima il saldo: se la quota della banca finisce a metà, resta almeno il saldo aggiornato
            # (i movimenti arrivano comunque alla sincronizzazione successiva)
            if balances_ok is None or balances_ok(uid):
                bals = client.balances(uid)    # fuori dalla transazione: la richiesta resta registrata
                with transaction(conn):
                    _store_balances(conn, bals, acc["account_id"], today)
                    recompute_opening_balance(conn, acc["account_id"])
            else:
                res.messages.append("saldo non letto per non superare la quota della banca")
            keys = KeyGenerator()
            cursor = None
            while True:
                page = client.transactions(acc["provider_account_uid"], date_from, today, cursor)
                res.pages += 1
                with transaction(conn):
                    c = import_bank_txs(conn, acc["account_id"], page.transactions, keys, None)
                for f in ("new", "duplicate", "linked", "pending_skipped", "to_review"):
                    setattr(res.counts, f, getattr(res.counts, f) + getattr(c, f))
                cursor = page.continuation_key
                if not cursor:
                    break
            with transaction(conn):   # saldo di apertura coerente anche con i movimenti appena arrivati
                recompute_opening_balance(conn, acc["account_id"])
    except ConsentError as exc:
        _mark_consent_lost(conn, cid, exc)
        conn.execute("UPDATE sync_runs SET status='error', error=?, finished_at=? WHERE id=?", (str(exc)[:300], now_iso(), run_id))
        raise
    except Exception as exc:
        conn.execute("UPDATE bank_connections SET last_error=?, updated_at=? WHERE id=?", (str(exc)[:300], now_iso(), cid))
        conn.execute("UPDATE sync_runs SET status='error', error=?, finished_at=? WHERE id=?", (str(exc)[:300], now_iso(), run_id))
        raise
    conn.execute("UPDATE bank_connections SET last_success_sync_at=?, last_synced_date=?, last_error=NULL, updated_at=?"
                 " WHERE id=?", (now_iso(), today.isoformat(), now_iso(), cid))
    conn.execute("UPDATE sync_runs SET status='ok', tx_new=?, tx_dup=?, tx_linked=?, pages=?, finished_at=? WHERE id=?",
                 (res.counts.new, res.counts.duplicate, res.counts.linked, res.pages, now_iso(), run_id))
    from budget.core.cards import link_cards, mark_card_payments
    with transaction(conn):
        link_cards(conn)
        mark_card_payments(conn)   # il pagamento ricevuto dalla carta è un trasferimento, non un'entrata
        from budget.core.own_transfers import pair_own_transfers
        pair_own_transfers(conn)   # stesso bonifico visto come uscita da un conto e entrata sull'altro: giroconto
    return res


# ------------------------------------------------------------------ storico (una sola volta)

@dataclass
class HistoryPlan:
    connection_id: int
    accounts: list[str]
    date_from: str | None
    date_to: str
    resume: bool


def plan_history(conn: sqlite3.Connection, cid: int, today: date, date_from: date | None) -> HistoryPlan:
    row = connection_by_id(conn, cid)
    if row["status"] != "active":
        raise ConsentError("collegamento non attivo: autorizza prima la banca")
    if row["history_status"] not in ("ready", "in_progress"):
        raise BankingError(f"storico non disponibile (stato: {row['history_status']}): si può scaricare una volta sola")
    names = [r["name"] for r in conn.execute(
        "SELECT a.name FROM bank_connection_accounts b JOIN accounts a ON a.id=b.account_id"
        " WHERE b.connection_id=? AND b.enabled=1", (cid,))]
    return HistoryPlan(cid, names, date_from.isoformat() if date_from else None, today.isoformat(),
                       resume=row["history_status"] == "in_progress")


def run_history(conn: sqlite3.Connection, client: BankClient, store: SessionStore, cid: int, today: date,
                date_from: date | None, strategy: str | None = "longest") -> SyncResult:
    """Scarica tutto lo storico disponibile. Salva pagina per pagina e il cursore, così un errore a metà
    non obbliga a ricominciare (e non spreca l'unico scaricamento)."""
    plan = plan_history(conn, cid, today, date_from)
    _session_or_fail(store, cid)
    row = connection_by_id(conn, cid)
    accounts = conn.execute("SELECT * FROM bank_connection_accounts WHERE connection_id=? AND enabled=1"
                            " ORDER BY account_id", (cid,)).fetchall()
    res = SyncResult(cid, "history", plan.date_from, plan.date_to, TxCounts())
    # cursore salvato: "<account_id>|<continuation_key>" dell'ultima pagina importata
    saved = row["history_cursor"]
    resume_acc, resume_key = (saved.split("|", 1) + [None])[:2] if saved else (None, None)
    conn.execute("UPDATE bank_connections SET history_status='in_progress', history_from=?, history_to=?, updated_at=?"
                 " WHERE id=?", (plan.date_from, plan.date_to, now_iso(), cid))
    run_id = conn.execute("INSERT INTO sync_runs(connection_id, kind, date_from, date_to, status) VALUES (?,?,?,?, 'running')",
                          (cid, "history", plan.date_from, plan.date_to)).lastrowid
    try:
        for acc in accounts:
            if resume_acc and int(resume_acc) > acc["account_id"]:
                continue
            cursor = resume_key if resume_acc and int(resume_acc) == acc["account_id"] else None
            if resume_acc and int(resume_acc) == acc["account_id"] and not resume_key:
                continue  # conto già completato
            keys = KeyGenerator()
            while True:
                # con "longest" Enable Banking ignora date_to e usa date_from solo come punto di partenza
                # della ricerca, ma lo richiede comunque se è presente date_to
                hint_from = date_from or (today - timedelta(days=HISTORY_HINT_DAYS))
                page = client.transactions(acc["provider_account_uid"], hint_from,
                                           None if strategy == "longest" else today, cursor, strategy=strategy)
                res.pages += 1
                with transaction(conn):
                    c = import_bank_txs(conn, acc["account_id"], page.transactions, keys, None)
                    cursor = page.continuation_key
                    conn.execute("UPDATE bank_connections SET history_cursor=? WHERE id=?",
                                 (f"{acc['account_id']}|{cursor or ''}", cid))
                for f in ("new", "duplicate", "linked", "pending_skipped", "to_review"):
                    setattr(res.counts, f, getattr(res.counts, f) + getattr(c, f))
                if not cursor:
                    break
            bals = client.balances(acc["provider_account_uid"])
            with transaction(conn):
                _store_balances(conn, bals, acc["account_id"], today)
                recompute_opening_balance(conn, acc["account_id"])
            resume_acc = None
    except ConsentError as exc:
        _mark_consent_lost(conn, cid, exc)
        conn.execute("UPDATE sync_runs SET status='error', error=?, finished_at=? WHERE id=?", (str(exc)[:300], now_iso(), run_id))
        raise
    except Exception as exc:
        conn.execute("UPDATE bank_connections SET last_error=?, updated_at=? WHERE id=?", (str(exc)[:300], now_iso(), cid))
        conn.execute("UPDATE sync_runs SET status='error', error=?, finished_at=? WHERE id=?", (str(exc)[:300], now_iso(), run_id))
        raise
    conn.execute("UPDATE bank_connections SET history_status='done', history_done_at=?, history_cursor=NULL, last_error=NULL,"
                 " last_success_sync_at=?, last_synced_date=?, updated_at=? WHERE id=?",
                 (now_iso(), now_iso(), today.isoformat(), now_iso(), cid))
    conn.execute("UPDATE sync_runs SET status='ok', tx_new=?, tx_dup=?, tx_linked=?, pages=?, finished_at=? WHERE id=?",
                 (res.counts.new, res.counts.duplicate, res.counts.linked, res.pages, now_iso(), run_id))
    return res


def skip_history(conn: sqlite3.Connection, cid: int) -> None:
    conn.execute("UPDATE bank_connections SET history_status='skipped', updated_at=? WHERE id=? AND history_status='ready'",
                 (now_iso(), cid))


# ------------------------------------------------------------------ avvisi sul consenso

def consent_messages(conn: sqlite3.Connection, now: datetime, renew_link: str) -> list[Message]:
    """Messaggi da inviare oggi (la deduplica per canale evita i doppioni)."""
    out = []
    for row in conn.execute("SELECT * FROM bank_connections"):
        bank = row["aspsp_name"]
        if row["status"] == "revoked":
            out.append(Message(
                kind="consent_revoked", title=f"{bank}: accesso ai movimenti interrotto",
                body="La banca ha rifiutato l'accesso (consenso revocato o scaduto in anticipo). "
                     "Rinnova l'autorizzazione dal link: i movimenti mancanti verranno recuperati.",
                minimal="Budget: serve rinnovare l'accesso alla banca.", link=f"{renew_link}?c={row['id']}",
                dedup_key=f"consent_revoked:{row['id']}:{row['updated_at']}"))
            continue
        if row["status"] != "active":
            continue
        left = days_left(row["valid_until"], now)
        if left is None:
            continue
        if left < 0:
            conn.execute("UPDATE bank_connections SET status='expired', updated_at=? WHERE id=?", (now_iso(), row["id"]))
            out.append(Message(
                kind="consent_expired", title=f"{bank}: consenso scaduto",
                body="Il consenso è scaduto: la sincronizzazione è ferma. Rinnovalo dal link; "
                     "i movimenti mancanti verranno recuperati (fino a 90 giorni).",
                minimal="Budget: il consenso della banca è scaduto.", link=f"{renew_link}?c={row['id']}",
                dedup_key=f"consent_expired:{row['id']}:{row['valid_until']}"))
            continue
        threshold = next((t for t in sorted(ALERT_DAYS) if left <= t), None)
        if threshold is None:
            continue
        when = "oggi" if left == 0 else ("domani" if left == 1 else f"tra {left} giorni")
        expiry = _parse_dt(row["valid_until"]).astimezone(now.tzinfo or timezone.utc)
        out.append(Message(
            kind="consent_expiring", title=f"{bank}: il consenso scade {when}",
            body=f"Il consenso ai movimenti di {bank} scade {when} ({expiry:%d/%m/%Y}). "
                 "Rinnovalo dal link per non interrompere la sincronizzazione.",
            minimal="Budget: il consenso della banca sta per scadere.", link=f"{renew_link}?c={row['id']}",
            dedup_key=f"consent_expiring:{row['id']}:{row['valid_until']}:{threshold}"))
    return out


def set_account_enabled(conn: sqlite3.Connection, cid: int, account_id: int, enabled: bool) -> None:
    conn.execute("UPDATE bank_connection_accounts SET enabled=? WHERE connection_id=? AND account_id=?",
                 (1 if enabled else 0, cid, account_id))
    if enabled:
        conn.execute("UPDATE accounts SET is_active=1, updated_at=? WHERE id=?", (now_iso(), account_id))
        from budget.core.cards import link_cards
        link_cards(conn)   # carta: collegata al conto su cui arrivano i suoi addebiti



# ------------------------------------------------------------------ arricchimento (es. PayPal)

def sync_enrichment(conn: sqlite3.Connection, client: BankClient, store: SessionStore, cid: int,
                    today: date | None = None) -> EnrichStats:
    """Legge i pagamenti del servizio e li abbina agli addebiti bancari. La prima volta chiede tutto
    lo storico disponibile; poi l'ultima settimana più i giorni nuovi."""
    today = today or date.today()
    row = connection_by_id(conn, cid)
    provider = provider_for(row["aspsp_name"])
    if row["mode"] != "enrich" or not provider:
        raise BankingError("non è un collegamento di arricchimento")
    if row["status"] != "active":
        raise ConsentError(f"collegamento non attivo (stato: {row['status']})")
    _session_or_fail(store, cid)
    first = not row["last_synced_date"]
    date_from = (today - timedelta(days=HISTORY_HINT_DAYS)) if first else \
        date.fromisoformat(row["last_synced_date"]) - timedelta(days=OVERLAP_DAYS)
    total = EnrichStats()
    accounts = conn.execute("SELECT * FROM bank_connection_accounts WHERE connection_id=? AND enabled=1", (cid,)).fetchall()
    run_id = conn.execute("INSERT INTO sync_runs(connection_id, kind, date_from, date_to, status) VALUES (?,?,?,?, 'running')",
                          (cid, "history" if first else "daily", date_from.isoformat(), today.isoformat())).lastrowid
    try:
        for acc in accounts:
            cursor = None
            while True:
                page = client.transactions(acc["provider_account_uid"], date_from, None if first else today, cursor,
                                           strategy="longest" if first else None)
                with transaction(conn):
                    st = enrich_store(conn, cid, provider, page.transactions)
                total.stored += st.stored
                total.duplicate += st.duplicate
                cursor = page.continuation_key
                if not cursor:
                    break
        with transaction(conn):
            m = enrich_match(conn, provider)
        total.matched, total.unmatched = m.matched, m.unmatched
    except ConsentError as exc:
        _mark_consent_lost(conn, cid, exc)
        conn.execute("UPDATE sync_runs SET status='error', error=?, finished_at=? WHERE id=?", (str(exc)[:300], now_iso(), run_id))
        raise
    except Exception as exc:
        conn.execute("UPDATE bank_connections SET last_error=?, updated_at=? WHERE id=?", (str(exc)[:300], now_iso(), cid))
        conn.execute("UPDATE sync_runs SET status='error', error=?, finished_at=? WHERE id=?", (str(exc)[:300], now_iso(), run_id))
        raise
    conn.execute("UPDATE bank_connections SET last_success_sync_at=?, last_synced_date=?, last_error=NULL, updated_at=?"
                 " WHERE id=?", (now_iso(), today.isoformat(), now_iso(), cid))
    conn.execute("UPDATE sync_runs SET status='ok', tx_new=?, tx_dup=?, tx_linked=?, finished_at=? WHERE id=?",
                 (total.stored, total.duplicate, total.matched, now_iso(), run_id))
    return total
