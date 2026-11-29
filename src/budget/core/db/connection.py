"""Connessione SQLite. Le transazioni sono esplicite; dry_run = ROLLBACK finale."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def norm_text(value) -> str:
    """Testo per la ricerca: minuscolo e senza accenti («Caffè» → «caffe»)."""
    import unicodedata
    if value is None:
        return ""
    return "".join(ch for ch in unicodedata.normalize("NFD", str(value)) if not unicodedata.combining(ch)).lower()


def connect(path: str | Path) -> sqlite3.Connection:
    p = str(path)
    if p != ":memory:":
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        new = not Path(p).exists()
    conn = sqlite3.connect(p, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.create_function("norm", 1, norm_text, deterministic=True)   # ricerca senza accenti
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if p != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        if new:
            os.chmod(p, 0o600)
    return conn


class DryRunRollback(Exception):
    """Sollevata internamente per annullare una transazione in dry-run."""


@contextmanager
def transaction(conn: sqlite3.Connection, dry_run: bool = False) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("ROLLBACK" if dry_run else "COMMIT")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def backup_to(conn: sqlite3.Connection, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    target = sqlite3.connect(str(dest))
    try:
        conn.backup(target)
    finally:
        target.close()
    os.chmod(dest, 0o600)
    return dest
