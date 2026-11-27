"""Invio notifiche con deduplica per canale e livello di dettaglio per canale."""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace

from budget.core.db.connection import now_iso
from budget.core.masking import redact_text
from budget.core.ports import Message, Notifier

log = logging.getLogger("budget.notify")


def _already_sent(conn: sqlite3.Connection, channel: str, key: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM notifications WHERE channel=? AND dedup_key=? AND status='sent'", (channel, key)
    ).fetchone() is not None


def _record(conn: sqlite3.Connection, channel: str, msg: Message, status: str, error: str | None) -> None:
    if not msg.dedup_key:
        return
    conn.execute(
        "INSERT INTO notifications(channel, kind, dedup_key, title, sent_at, status, error)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(channel, dedup_key) DO UPDATE SET"
        " status=excluded.status, error=excluded.error, sent_at=excluded.sent_at",
        (channel, msg.kind, msg.dedup_key, msg.title, now_iso() if status == "sent" else None, status, error),
    )


def for_channel(notifier: Notifier, msg: Message) -> Message:
    """I canali non riservati (es. ntfy) ricevono solo il testo minimo, senza importi."""
    if notifier.sensitive_ok:
        return msg
    return replace(msg, title="Budget", body=msg.minimal_text())


def notify(conn: sqlite3.Connection | None, notifiers: list[Notifier], msg: Message,
           dry_run: bool = False) -> list[tuple[str, str]]:
    results = []
    for n in notifiers:
        if conn is not None and msg.dedup_key and _already_sent(conn, n.name, msg.dedup_key):
            results.append((n.name, "già inviata"))
            continue
        if dry_run:
            results.append((n.name, "dry-run"))
            continue
        try:
            n.send(for_channel(n, msg))
        except Exception as exc:  # un canale guasto non blocca gli altri
            err = redact_text(str(exc))[:500]
            log.error("notifica %s fallita su %s: %s", msg.kind, n.name, err)
            if conn is not None:
                _record(conn, n.name, msg, "failed", err)
            results.append((n.name, f"errore: {err}"))
            continue
        if conn is not None:
            _record(conn, n.name, msg, "sent", None)
        results.append((n.name, "inviata"))
    return results
