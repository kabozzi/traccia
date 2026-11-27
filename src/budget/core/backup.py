"""Backup del database: copia coerente (API di backup SQLite) + gzip + cifratura opzionale.

Formato cifrato (.sqlite3.gz.enc): MAGIC | salt(16) | nonce(12) | AES-256-GCM(gzip(db)).
Chiave derivata dalla passphrase con scrypt (n=2^15, r=8, p=1).
Rotazione: ultimi N giornalieri, uno per settimana per W settimane, uno per mese per M mesi.
"""
from __future__ import annotations

import gzip
import os
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

MAGIC = b"BUDGETBK1\n"
NAME_RE = re.compile(r"^budget-(\d{8})-(\d{6})\.sqlite3\.gz(\.enc)?$")


class BackupError(RuntimeError):
    pass


def _key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))


def encrypt(data: bytes, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(passphrase, salt)).encrypt(nonce, data, MAGIC)


def decrypt(blob: bytes, passphrase: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not blob.startswith(MAGIC):
        raise BackupError("file di backup non riconosciuto")
    body = blob[len(MAGIC):]
    salt, nonce, ct = body[:16], body[16:28], body[28:]
    try:
        return AESGCM(_key(passphrase, salt)).decrypt(nonce, ct, MAGIC)
    except InvalidTag as exc:
        raise BackupError("passphrase errata o backup danneggiato") from exc


def _snapshot(conn: sqlite3.Connection) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "snap.sqlite3"
        dst = sqlite3.connect(p)
        try:
            conn.backup(dst)
        finally:
            dst.close()
        return p.read_bytes()


def create_backup(conn: sqlite3.Connection, backups_dir: Path, passphrase: str | None,
                  now: datetime | None = None) -> Path:
    now = now or datetime.now()
    backups_dir.mkdir(parents=True, exist_ok=True)
    data = gzip.compress(_snapshot(conn), compresslevel=6)
    name = f"budget-{now:%Y%m%d-%H%M%S}.sqlite3.gz"
    if passphrase:
        data, name = encrypt(data, passphrase), name + ".enc"
    path = backups_dir / name
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


@dataclass
class BackupFile:
    path: Path
    when: datetime
    encrypted: bool


def list_backups(backups_dir: Path) -> list[BackupFile]:
    out = []
    if not backups_dir.exists():
        return out
    for p in backups_dir.iterdir():
        m = NAME_RE.match(p.name)
        if m:
            out.append(BackupFile(p, datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"), bool(m.group(3))))
    return sorted(out, key=lambda b: b.when, reverse=True)


def select_to_keep(backups: list[BackupFile], daily: int = 7, weekly: int = 4, monthly: int = 12) -> set[Path]:
    keep: set[Path] = set()
    days, weeks, months = [], [], []
    for b in backups:  # dal più recente
        d: date = b.when.date()
        if d not in days and len(days) < daily:
            days.append(d)
            keep.add(b.path)
        wk = d.isocalendar()[:2]
        if wk not in weeks and len(weeks) < weekly:
            weeks.append(wk)
            keep.add(b.path)
        mo = (d.year, d.month)
        if mo not in months and len(months) < monthly:
            months.append(mo)
            keep.add(b.path)
    return keep


def rotate(backups_dir: Path, daily: int = 7, weekly: int = 4, monthly: int = 12,
           dry_run: bool = False) -> list[Path]:
    backups = list_backups(backups_dir)
    keep = select_to_keep(backups, daily, weekly, monthly)
    removed = [b.path for b in backups if b.path not in keep]
    if not dry_run:
        for p in removed:
            p.unlink(missing_ok=True)
    return removed


def load_backup(path: Path, passphrase: str | None) -> bytes:
    blob = path.read_bytes()
    if path.name.endswith(".enc"):
        if not passphrase:
            raise BackupError("backup cifrato: serve BUDGET_BACKUP_PASSPHRASE")
        blob = decrypt(blob, passphrase)
    try:
        return gzip.decompress(blob)
    except OSError as exc:
        raise BackupError("backup danneggiato (gzip)") from exc


def verify_backup(path: Path, passphrase: str | None) -> dict:
    data = load_backup(path, passphrase)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "check.sqlite3"
        p.write_bytes(data)
        c = sqlite3.connect(p)
        try:
            ok = c.execute("PRAGMA integrity_check").fetchone()[0]
            version = c.execute("PRAGMA user_version").fetchone()[0]
            n = c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] if version else 0
        finally:
            c.close()
    if ok != "ok":
        raise BackupError(f"integrità non valida: {ok}")
    return {"schema": version, "transactions": n, "bytes": len(data)}


def restore_backup(path: Path, db_path: Path, passphrase: str | None, safety_dir: Path,
                   dry_run: bool = False) -> dict:
    """Ripristina un backup. Il DB attuale viene prima copiato in safety_dir."""
    info = verify_backup(path, passphrase)
    if dry_run:
        return info
    data = load_backup(path, passphrase)
    safety_dir.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        shutil.copy2(db_path, safety_dir / f"pre-restore-{datetime.now():%Y%m%d-%H%M%S}.sqlite3")
        for suffix in ("-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
    tmp = db_path.with_suffix(".restore.tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o600)
    tmp.replace(db_path)
    return info
