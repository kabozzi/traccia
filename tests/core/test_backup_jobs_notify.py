import sqlite3
from datetime import datetime, time, timedelta

import pytest

from budget.core import backup as bk
from budget.core.db import migrate as mig
from budget.core.db.connection import connect
from budget.core.jobs import Job, is_due, run_due
from budget.core.notify import notify
from budget.core.ports import Message


@pytest.fixture
def filedb(tmp_path):
    c = connect(tmp_path / "db.sqlite3")
    mig.migrate(c)
    yield c
    c.close()


def test_backup_encrypted_roundtrip(filedb, tmp_path):
    p = bk.create_backup(filedb, tmp_path / "bk", "passphrase-finta")
    assert p.name.endswith(".enc") and (p.stat().st_mode & 0o777) == 0o600
    assert b"CREATE TABLE" not in p.read_bytes()
    assert bk.verify_backup(p, "passphrase-finta")["schema"] == len(mig.discover())
    with pytest.raises(bk.BackupError):
        bk.verify_backup(p, "sbagliata")
    with pytest.raises(bk.BackupError):
        bk.verify_backup(p, None)


def test_backup_plain_and_restore(filedb, tmp_path):
    p = bk.create_backup(filedb, tmp_path / "bk", None)
    filedb.execute("DELETE FROM rules")
    filedb.close()
    db = tmp_path / "db.sqlite3"
    info = bk.restore_backup(p, db, None, tmp_path / "bk", dry_run=True)
    assert info["schema"] > 0
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM rules").fetchone()[0] == 0
    bk.restore_backup(p, db, None, tmp_path / "bk")
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM rules").fetchone()[0] > 0
    assert any(x.name.startswith("pre-restore-") for x in (tmp_path / "bk").iterdir())


def test_rotation(tmp_path):
    d = tmp_path / "bk"
    d.mkdir()
    start = datetime(2026, 1, 1, 3, 0)
    for i in range(400):
        (d / f"budget-{start + timedelta(days=i):%Y%m%d-%H%M%S}.sqlite3.gz").write_bytes(b"x")
    bk.rotate(d, daily=7, weekly=4, monthly=12)
    left = bk.list_backups(d)
    assert 7 <= len(left) <= 7 + 4 + 12
    assert left[0].when.date() == (start + timedelta(days=399)).date()


def test_job_interval_and_daily_catchup(conn):
    calls = []
    jobs = [Job("inbox", lambda dry: calls.append("i") or "ok", every=timedelta(minutes=4)),
            Job("backup", lambda dry: calls.append("b") or "ok", daily_at=time(3, 0))]
    t0 = datetime(2026, 11, 27, 9, 0)
    run_due(conn, jobs, t0)                    # mai eseguiti: partono entrambi (recupero)
    run_due(conn, jobs, t0 + timedelta(minutes=2))
    run_due(conn, jobs, t0 + timedelta(minutes=5))
    assert calls == ["i", "b", "i"]
    # giorno dopo alle 02:00: backup non ancora dovuto (fatto ieri)
    assert not is_due(conn, jobs[1], datetime(2026, 11, 28, 2, 0))
    assert is_due(conn, jobs[1], datetime(2026, 11, 28, 3, 1))
    # Mac spento per 3 giorni: al risveglio, anche prima delle 3, recupera
    assert is_due(conn, jobs[1], datetime(2026, 12, 1, 1, 0))


def test_job_failure_recorded_and_retried_later(conn):
    def boom(dry):
        raise RuntimeError("password=segretissima")
    job = Job("x", boom, daily_at=time(0, 0))
    res = run_due(conn, [job], datetime(2026, 11, 27, 9, 0))
    assert "errore" in res[0][1] and "segretissima" not in res[0][1]
    assert not is_due(conn, job, datetime(2026, 11, 27, 9, 10))
    assert is_due(conn, job, datetime(2026, 11, 27, 9, 40))


class FakeNotifier:
    def __init__(self, name, sensitive_ok=True, fail=False):
        self.name, self.sensitive_ok, self.fail, self.sent = name, sensitive_ok, fail, []

    def send(self, msg):
        if self.fail:
            raise RuntimeError("token=abcdef123456 rifiutato")
        self.sent.append(msg)


def test_notify_dedup_minimal_and_failures(conn):
    full, public, broken = FakeNotifier("a"), FakeNotifier("b", sensitive_ok=False), FakeNotifier("c", fail=True)
    msg = Message("t", "Titolo", "Hai speso 12,50 €", minimal="Nuova spesa registrata", dedup_key="k1",
                  link="https://esempio.invalid/x")
    res = dict(notify(conn, [full, public, broken], msg))
    assert res["a"] == "inviata" and "errore" in res["c"] and "abcdef123456" not in res["c"]
    assert "12,50" not in public.sent[0].body and public.sent[0].body == "Nuova spesa registrata"
    res2 = dict(notify(conn, [full, public, broken], msg))
    assert res2["a"] == "già inviata" and len(full.sent) == 1
    assert "errore" in res2["c"]   # i fallimenti vengono ritentati


def test_job_with_two_daily_times(conn):
    from budget.core.jobs import last_slot, next_slot
    calls = []
    job = Job("bank", lambda dry: calls.append(1) or "ok", times=(time(6, 0), time(18, 0)))
    run_due(conn, [job], datetime(2026, 11, 28, 6, 5))        # primo giro: parte
    assert not is_due(conn, job, datetime(2026, 11, 28, 12, 0))
    assert is_due(conn, job, datetime(2026, 11, 28, 18, 1))
    run_due(conn, [job], datetime(2026, 11, 28, 18, 1))
    assert not is_due(conn, job, datetime(2026, 11, 29, 5, 59))
    assert is_due(conn, job, datetime(2026, 11, 29, 6, 0))
    # Mac/VM spenti dalle 17 alle 21: al risveglio recupera il giro delle 18
    assert is_due(conn, job, datetime(2026, 11, 29, 21, 0))
    assert calls == [1, 1]
    assert last_slot(job.times, datetime(2026, 11, 29, 5, 0)) == datetime(2026, 11, 28, 18, 0)
    assert next_slot(job.times, datetime(2026, 11, 29, 19, 0)) == datetime(2026, 11, 30, 6, 0)
