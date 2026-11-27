"""Esecuzione dei job pianificati: un solo comando (`budget run-due`) lanciato ogni pochi minuti
da launchd o systemd. Ogni job sa quando è "dovuto"; se il computer era spento o in stop,
al primo avvio successivo i job saltati vengono recuperati automaticamente.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Callable

from budget.core.masking import redact_text

log = logging.getLogger("budget.jobs")


@dataclass
class Job:
    name: str
    run: Callable[[bool], str]          # run(dry_run) -> riepilogo
    every: timedelta | None = None      # job a intervallo (es. inbox ogni 5 minuti)
    daily_at: time | None = None        # job giornaliero (recuperato se saltato)
    times: tuple[time, ...] = ()        # più orari al giorno (es. 06:00 e 18:00), recuperati se saltati


def _state(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM job_runs WHERE job_name=?", (name,)).fetchone()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def is_due(conn: sqlite3.Connection, job: Job, now: datetime) -> bool:
    st = _state(conn, job.name)
    last_ok = _dt(st["last_success_at"]) if st else None
    last_try = _dt(st["last_attempt_at"]) if st else None
    if job.every is not None:
        return last_try is None or now - last_try >= job.every
    if job.times:
        slot = last_slot(job.times, now)
        if last_ok and last_ok >= slot:
            return False
        # dopo un errore riprova al massimo ogni 30 minuti
        return not (last_try and last_try >= slot and now - last_try < timedelta(minutes=30))
    if job.daily_at is not None:
        if last_ok and last_ok.date() >= now.date():
            return False
        if now.time() < job.daily_at and last_ok and last_ok.date() >= now.date() - timedelta(days=1):
            return False  # non ancora l'ora, e ieri è stato fatto
        # riprova al massimo ogni 30 minuti dopo un errore
        return not (last_try and (not last_ok or last_try > last_ok) and now - last_try < timedelta(minutes=30))
    return False


def last_slot(times: tuple[time, ...], now: datetime) -> datetime:
    """L'orario programmato più recente già trascorso (oggi o ieri)."""
    today = [datetime.combine(now.date(), t) for t in sorted(times) if datetime.combine(now.date(), t) <= now]
    if today:
        return today[-1]
    return datetime.combine(now.date() - timedelta(days=1), sorted(times)[-1])


def next_slot(times: tuple[time, ...], now: datetime) -> datetime:
    for t in sorted(times):
        dt = datetime.combine(now.date(), t)
        if dt > now:
            return dt
    return datetime.combine(now.date() + timedelta(days=1), sorted(times)[0])


def _save(conn: sqlite3.Connection, name: str, now: datetime, ok: bool, err: str | None) -> None:
    ts = now.isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO job_runs(job_name, last_attempt_at, last_success_at, last_status, last_error)"
        " VALUES (?,?,?,?,?) ON CONFLICT(job_name) DO UPDATE SET last_attempt_at=excluded.last_attempt_at,"
        " last_success_at=COALESCE(excluded.last_success_at, job_runs.last_success_at),"
        " last_status=excluded.last_status, last_error=excluded.last_error",
        (name, ts, ts if ok else None, "ok" if ok else "error", err),
    )


def run_due(conn: sqlite3.Connection, jobs: list[Job], now: datetime | None = None, dry_run: bool = False,
            force: set[str] | None = None) -> list[tuple[str, str]]:
    now = now or datetime.now()
    results = []
    for job in jobs:
        if not (force and job.name in force) and not is_due(conn, job, now):
            continue
        try:
            summary = job.run(dry_run)
            ok, err = True, None
        except Exception as exc:
            ok, err, summary = False, redact_text(f"{type(exc).__name__}: {exc}")[:500], "errore"
            log.exception("job %s fallito", job.name)
        if not dry_run:
            _save(conn, job.name, now, ok, err)
        results.append((job.name, summary if ok else f"errore: {err}"))
    return results
