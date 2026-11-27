"""Migrazioni versionate: file NNNN_nome.sql o NNNN_nome.py (con upgrade(conn)).

La versione corrente è in PRAGMA user_version. Prima di migrare un DB esistente
ne viene fatta una copia in backups/.
"""
from __future__ import annotations

import importlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path

from budget.core.db.connection import backup_to

PKG = "budget.core.db.migrations"
NAME_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.(sql|py)$")


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    kind: str  # sql | py
    filename: str


def discover() -> list[Migration]:
    found = []
    for entry in resources.files(PKG).iterdir():
        m = NAME_RE.match(entry.name)
        if m:
            found.append(Migration(int(m.group(1)), m.group(2), m.group(3), entry.name))
    found.sort(key=lambda x: x.version)
    versions = [m.version for m in found]
    if versions != list(range(1, len(versions) + 1)):
        raise RuntimeError(f"Numerazione migrazioni non continua: {versions}")
    return found


def current_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def pending(conn: sqlite3.Connection) -> list[Migration]:
    cur = current_version(conn)
    return [m for m in discover() if m.version > cur]


def _apply(conn: sqlite3.Connection, m: Migration) -> None:
    if m.kind == "sql":
        sql = resources.files(PKG).joinpath(m.filename).read_text(encoding="utf-8")
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version = {m.version};\nCOMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    else:
        mod = importlib.import_module(f"{PKG}.{Path(m.filename).stem}")
        conn.execute("BEGIN IMMEDIATE")
        try:
            mod.upgrade(conn)
            conn.execute(f"PRAGMA user_version = {m.version}")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")


def migrate(conn: sqlite3.Connection, backup_dir: Path | None = None,
            dry_run: bool = False) -> list[Migration]:
    todo = pending(conn)
    if dry_run or not todo:
        return todo
    cur = current_version(conn)
    if cur > 0 and backup_dir is not None:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_to(conn, backup_dir / f"pre-migrate-v{cur}-{ts}.sqlite3")
    for m in todo:
        _apply(conn, m)
    return todo
