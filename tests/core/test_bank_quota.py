"""Contatore delle richieste alla banca: client FINTO, nessuna chiamata reale."""
from datetime import datetime, timedelta, timezone

import pytest

from budget.adapters.bank.session_store import MemorySessionStore
from budget.core.banking import quota as q
from budget.core.banking.models import RateLimitError
from budget.core.banking.service import skip_history, sync_connection
from budget.core.db import migrate as mig
from budget.core.db.connection import connect, transaction
from tests.core.test_banking import TODAY, FakeBank, btx, link

T0 = datetime(2026, 11, 27, 6, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_records_requests_and_rolling_window(conn):
    clock = Clock(T0)
    bank = FakeBank([btx("E1", TODAY.isoformat(), -500, "Esercente  : Bar Imp.in")])
    rc = q.RecordingClient(bank, conn, "auto", clock)
    rc.transactions("uid-1", TODAY - timedelta(days=3), TODAY)
    rc.balances("uid-1")
    assert q.used(conn, "uid-1", T0) == 2 and q.used(conn, "uid-2", T0) == 0
    rows = conn.execute("SELECT endpoint, status, source FROM bank_requests ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("transactions", "ok", "auto"), ("balances", "ok", "auto")]
    # giorno di calendario (ora italiana): il conteggio riparte a mezzanotte, non dopo 24 ore
    assert q.used(conn, "uid-1", T0 + timedelta(hours=16, minutes=59)) == 2          # 23:59 a Roma
    assert q.used(conn, "uid-1", T0 + timedelta(hours=17)) == 0                       # mezzanotte a Roma
    assert q.free_at(conn, "uid-1", 3, T0) is None
    assert q.free_at(conn, "uid-1", 2, T0) == datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)


def test_rate_limit_is_recorded_with_requests_before_it(conn):
    class Limited(FakeBank):
        def balances(self, uid):
            raise RateLimitError("HTTP 429 troppe richieste")

    clock = Clock(T0)
    rc = q.RecordingClient(Limited(), conn, "manual", clock)
    for i in range(3):
        clock.t = T0 + timedelta(minutes=i)
        rc.transactions("uid-1", TODAY, TODAY)
    clock.t = T0 + timedelta(minutes=5)
    with pytest.raises(RateLimitError):
        rc.balances("uid-1")
    i = q.info(conn, "uid-1", 6, T0 + timedelta(minutes=10))
    assert i.used == 4 and not i.exhausted
    assert i.last_limit_at == T0 + timedelta(minutes=5) and i.used_at_last_limit == 3


def test_request_inside_rolled_back_transaction_still_counted(tmp_path):
    c = connect(tmp_path / "b.db")
    mig.migrate(c)
    rc = q.RecordingClient(FakeBank(), c, "auto", Clock(T0))
    with pytest.raises(RuntimeError):
        with transaction(c):
            rc.balances("uid-1")
            raise RuntimeError("errore dopo la richiesta")
    rc.flush()
    assert q.used(c, "uid-1", T0) == 1
    c.close()


def test_sync_skips_balances_when_quota_low(conn):
    bank, store = FakeBank([btx("E1", TODAY.isoformat(), -500, "Esercente  : Bar Imp.in")]), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    asked = []

    class Spy(FakeBank):
        def balances(self, uid):
            asked.append(uid)
            return super().balances(uid)

    spy = Spy(bank.txs)
    r = sync_connection(conn, spy, store, cid, TODAY, balances_ok=lambda uid: False)
    assert r.counts.new == 1 and not asked and "quota" in r.messages[0]
    sync_connection(conn, spy, store, cid, TODAY, balances_ok=lambda uid: True)
    assert asked == ["uid-1"]


def test_prune_keeps_recent(conn):
    q.record(conn, "u", "balances", "ok", "auto", T0 - timedelta(days=100))
    q.record(conn, "u", "balances", "ok", "auto", T0 - timedelta(days=1))
    assert q.prune(conn, T0) == 1
    assert conn.execute("SELECT COUNT(*) FROM bank_requests").fetchone()[0] == 1


def test_sync_reads_balance_before_transactions(conn):
    bank, store = FakeBank([btx("E1", TODAY.isoformat(), -500, "Esercente  : Bar Imp.in")]), MemorySessionStore()
    cid = link(conn, bank, store).connection_id
    with transaction(conn):
        skip_history(conn, cid)
    rc = q.RecordingClient(bank, conn, "auto", Clock(T0))
    sync_connection(conn, rc, store, cid, TODAY)
    rc.flush()
    assert [r[0] for r in conn.execute("SELECT endpoint FROM bank_requests ORDER BY id")] == ["balances", "transactions"]
