"""Strato applicativo: collega nucleo e adattatori (usato da CLI, web e job)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, time, timedelta

from budget.config import Settings
from budget.core import backup as bk
from budget.core.cash.ingest import process_inbox_item
from budget.core.db.connection import transaction
from budget.core.jobs import Job
from budget.core.notify import notify
from budget.core.ports import InboxSource, Message, Notifier

log = logging.getLogger("budget.services")


def dashboard_url(settings: Settings, path: str = "/") -> str:
    base = settings.get("BUDGET_PUBLIC_URL") or f"http://{settings.web_host}:{settings.web_port}"
    return base.rstrip("/") + path


def process_cash_inbox(conn: sqlite3.Connection, inbox: InboxSource, notifiers: list[Notifier],
                       settings: Settings, dry_run: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now().astimezone()
    stats = {"imported": 0, "duplicate": 0, "errors": 0, "review": 0, "lines": []}
    for item in inbox.pending():
        with transaction(conn, dry_run=dry_run):
            out = process_inbox_item(conn, item.name, item.data, inbox.name, now)
        if out.ok and out.result:
            key = "duplicate" if out.result.status == "duplicate" else "imported"
            stats[key] += 1
            stats["review"] += out.result.needs_review
            stats["lines"].append(f"✓ {item.name}: {out.result.summary or out.result.status}")
            if not dry_run:
                inbox.mark_done(item)
        else:
            stats["errors"] += 1
            stats["lines"].append(f"✗ {item.name}: {out.error}")
            if not dry_run:
                inbox.mark_error(item, out.error or "errore")
                notify(conn, notifiers, Message(
                    kind="inbox_error", title="Spesa in contanti non importata",
                    body=f"{item.name}: {out.error}. Il file è in Budget/inbox/errors.",
                    minimal="Una spesa in contanti non è stata importata: controlla la dashboard.",
                    link=dashboard_url(settings, "/contanti"), dedup_key=f"inbox_error:{item.name}"))
    if (stats["imported"] and not dry_run
            and settings.section("cash").get("notify_on_import", False)):
        notify(conn, notifiers, Message(
            kind="inbox_ok", title=f"Contanti: {stats['imported']} voci registrate",
            body="\n".join(stats["lines"][-10:]), minimal="Nuove spese in contanti registrate.",
            link=dashboard_url(settings, "/contanti")))
    return stats


def run_backup(conn: sqlite3.Connection, settings: Settings, dry_run: bool = False) -> str:
    cfg = settings.section("backup")
    passphrase = settings.get("BUDGET_BACKUP_PASSPHRASE") if cfg.get("encrypt", True) else None
    if cfg.get("encrypt", True) and not passphrase:
        log.warning("backup NON cifrato: BUDGET_BACKUP_PASSPHRASE non impostata")
    if dry_run:
        removed = bk.rotate(settings.backups_dir, cfg.get("keep_daily", 7), cfg.get("keep_weekly", 4),
                            cfg.get("keep_monthly", 12), dry_run=True)
        return f"[dry-run] creerei un backup{' cifrato' if passphrase else ''}; ne eliminerei {len(removed)}"
    path = bk.create_backup(conn, settings.backups_dir, passphrase)
    bk.verify_backup(path, passphrase)
    removed = bk.rotate(settings.backups_dir, cfg.get("keep_daily", 7), cfg.get("keep_weekly", 4),
                        cfg.get("keep_monthly", 12))
    return f"backup {path.name} ({'cifrato' if passphrase else 'NON cifrato'}), rimossi {len(removed)} vecchi"


def build_jobs(conn: sqlite3.Connection, settings: Settings) -> list[Job]:
    from budget.adapters.factory import build_inbox, build_notifiers

    jobs: list[Job] = []
    interval = int(settings.section("jobs").get("interval_minutes", 5))
    inbox = build_inbox(settings)
    if inbox is not None:
        def _inbox(dry: bool) -> str:
            s = process_cash_inbox(conn, inbox, build_notifiers(settings), settings, dry_run=dry)
            return f"inbox: {s['imported']} importate, {s['duplicate']} doppie, {s['errors']} errori"
        jobs.append(Job("cash_inbox", _inbox, every=timedelta(minutes=max(1, interval - 1))))
    def _notify_test(dry: bool) -> str:
        row = conn.execute("SELECT value FROM app_state WHERE key='pending_test_notification'").fetchone()
        if not row:
            return "nessuna prova richiesta"
        from budget.core.notify import notify
        conn.execute("DELETE FROM app_state WHERE key='pending_test_notification'")
        res = notify(None, build_notifiers(settings), Message(
            kind="test", title="Budget: prova da launchd",
            body="Notifica inviata dal job pianificato: il permesso di Automazione funziona.",
            minimal="Budget: prova da launchd", link=dashboard_url(settings, "/")), dry_run=dry)
        return ", ".join(f"{c} {st}" for c, st in res)
    jobs.append(Job("notify_test", _notify_test, every=timedelta(0)))

    hh, mm = map(int, str(settings.section("jobs").get("backup_at", "03:00")).split(":"))
    jobs.append(Job("backup", lambda dry: run_backup(conn, settings, dry), daily_at=time(hh, mm)))
    return jobs
