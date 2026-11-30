"""Contatore delle richieste alla banca e quota stimata per conto.

PSD2 limita gli accessi ai dati del conto fatti senza l'utente presente: 4 al giorno per conto.
MPS conta per giorno di calendario (29/11/2026: quinta richiesta del giorno rifiutata, mentre 6 richieste
a cavallo della mezzanotte sono passate). La banca non dice quante ne restano: le contiamo noi.
Ogni lettura di movimenti (una pagina) o di saldi è una richiesta. Quota regolabile ([bank] daily_quota).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from budget.core.banking.models import ConsentError, RateLimitError

WINDOW = timedelta(hours=24)
DEFAULT_QUOTA = 4
try:
    from zoneinfo import ZoneInfo
    BANK_TZ = ZoneInfo("Europe/Rome")
except Exception:   # pragma: no cover - sistema senza fusi orari
    BANK_TZ = timezone(timedelta(hours=1))


def day_start(now: datetime | None = None) -> datetime:
    """Mezzanotte (ora italiana) del giorno in corso, in UTC: da qui la banca ricomincia a contare."""
    local = _utc(now).astimezone(BANK_TZ)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
KEEP_DAYS = 90


def _utc(dt: datetime | None) -> datetime:
    dt = dt or datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return _utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def record(conn: sqlite3.Connection, uid: str, endpoint: str, status: str, source: str,
           now: datetime | None = None) -> None:
    conn.execute("INSERT INTO bank_requests(at, account_uid, endpoint, status, source) VALUES (?,?,?,?,?)",
                 (_iso(now or datetime.now(timezone.utc)), uid, endpoint, status, source))


def window_times(conn: sqlite3.Connection, uid: str, now: datetime | None = None) -> list[datetime]:
    """Richieste di oggi (dalla mezzanotte, ora italiana)."""
    rows = conn.execute("SELECT at FROM bank_requests WHERE account_uid=? AND at >= ? ORDER BY at",
                        (uid, _iso(day_start(now))))
    return [_parse(r[0]) for r in rows]


def used(conn: sqlite3.Connection, uid: str, now: datetime | None = None) -> int:
    return len(window_times(conn, uid, now))


def free_at(conn: sqlite3.Connection, uid: str, quota: int, now: datetime | None = None) -> datetime | None:
    """Quando tornerà disponibile almeno una richiesta (None = già disponibile): la mezzanotte successiva."""
    if len(window_times(conn, uid, now)) < quota:
        return None
    return (day_start(now).astimezone(BANK_TZ) + timedelta(days=1, hours=2)).replace(hour=0).astimezone(timezone.utc)


@dataclass
class QuotaInfo:
    uid: str
    used: int
    quota: int
    free_at: datetime | None          # UTC
    last_limit_at: datetime | None    # ultima risposta «troppe richieste» della banca (UTC)
    used_at_last_limit: int | None    # quante richieste risultavano quel giorno prima del blocco

    @property
    def exhausted(self) -> bool:
        return self.used >= self.quota


def info(conn: sqlite3.Connection, uid: str, quota: int, now: datetime | None = None) -> QuotaInfo:
    last = conn.execute("SELECT at FROM bank_requests WHERE account_uid=? AND status='rate_limited'"
                        " ORDER BY at DESC LIMIT 1", (uid,)).fetchone()
    last_at = _parse(last[0]) if last else None
    before = None
    if last_at:   # richieste accettate quel giorno prima del blocco: indica il limite vero della banca
        before = conn.execute("SELECT COUNT(*) FROM bank_requests WHERE account_uid=? AND at >= ? AND at < ?",
                              (uid, _iso(day_start(last_at)), last[0])).fetchone()[0]
    return QuotaInfo(uid, used(conn, uid, now), quota, free_at(conn, uid, quota, now), last_at, before)


def prune(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    cut = _iso(_utc(now) - timedelta(days=KEEP_DAYS))
    return conn.execute("DELETE FROM bank_requests WHERE at < ?", (cut,)).rowcount


class RecordingClient:
    """Avvolge un BankClient: registra ogni lettura di movimenti o saldi con il suo esito."""

    def __init__(self, client, conn: sqlite3.Connection, source: str = "auto", clock=None) -> None:
        self._c, self._conn, self.source = client, conn, source
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._pending: list[tuple] = []

    def flush(self) -> None:
        """Scrive le richieste registrate mentre era aperta una transazione (che potrebbe essere annullata:
        il conteggio deve restare). Le chiamate alla banca del servizio avvengono comunque fuori transazione."""
        if self._conn.in_transaction:
            return
        while self._pending:
            record(self._conn, *self._pending.pop(0))

    def _note(self, uid: str, endpoint: str, status: str) -> None:
        self._pending.append((uid, endpoint, status, self.source, self._clock()))
        self.flush()

    def __getattr__(self, name):          # auth, sessioni, elenco banche: non toccano i dati del conto
        return getattr(self._c, name)

    def _call(self, uid: str, endpoint: str, fn):
        self.flush()
        try:
            out = fn()
        except RateLimitError:
            self._note(uid, endpoint, "rate_limited")
            raise
        except ConsentError:
            self._note(uid, endpoint, "consent")
            raise
        except Exception:
            self._note(uid, endpoint, "error")
            raise
        self._note(uid, endpoint, "ok")
        return out

    def balances(self, account_uid: str):
        return self._call(account_uid, "balances", lambda: self._c.balances(account_uid))

    def transactions(self, account_uid: str, date_from: date | None, date_to: date | None,
                     continuation_key: str | None = None, strategy: str | None = None):
        return self._call(account_uid, "transactions", lambda: self._c.transactions(
            account_uid, date_from, date_to, continuation_key, strategy=strategy))


class QuotaExhaustedError(RateLimitError):
    """La stima dice che la quota del conto è finita: non chiamiamo la banca."""
