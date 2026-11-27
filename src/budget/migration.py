"""Trasloco: esporta/importa database + configurazione + segreti in un unico file cifrato.

Contenuto del pacchetto (tar.gz, poi AES-256-GCM con chiave da passphrase, come i backup):
  manifest.json            versione, schema, data, piattaforma, impronte SHA-256 di ogni file
  db/budget.sqlite3        copia coerente del database (API di backup SQLite)
  config/.env              segreti e percorsi
  config/config.toml       comportamento
  config/secrets/...       chiave Enable Banking, sessioni
  code/source.tar          (facoltativo) il codice dell'app dalla versione Git corrente
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from budget.config import Settings
from budget.core import backup as bk
from budget.core.db import migrate as mig

FORMAT = 1
PLATFORM_HINTS = [
    "Nel nuovo .env togli o correggi BUDGET_DATA_DIR se puntava a una cartella del Mac (vuoto = ~/.local/share/budget).",
    "iMessage funziona solo su macOS: in config.toml usa [notify] alerts = [\"ntfy\"] o [\"email\"].",
    "La cartella iCloud non esiste su Linux: in config.toml usa [cash] inbox = \"http\" e http_endpoint = true, "
    "poi `budget api new-token` e aggiorna l'ultima azione del Comando Rapido.",
    "Enable Banking: registra nel Control Panel il nuovo indirizzo di ritorno (es. https://<tuo-dominio>/enablebanking/callback) "
    "e aggiorna BUDGET_EB_REDIRECT_URL. Le sessioni bancarie attive restano valide.",
    "La dashboard in rete richiede HTTPS: proxy (Caddy) o Tailscale; vedi README.",
]


class BundleError(RuntimeError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _add(tar: tarfile.TarFile, name: str, data: bytes, manifest: dict, mode: int = 0o600) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, int(datetime.now().timestamp())
    tar.addfile(info, io.BytesIO(data))
    manifest["files"][name] = _sha(data)


def _git_source(repo: Path) -> bytes | None:
    try:
        out = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", "HEAD"],
                             capture_output=True, timeout=60, check=True)
        return out.stdout
    except (OSError, subprocess.SubprocessError):
        return None


@dataclass
class ExportResult:
    path: Path
    files: list[str]
    schema: int
    transactions: int


def export_bundle(settings: Settings, out: Path, passphrase: str, with_code: bool = False,
                  dry_run: bool = False) -> ExportResult:
    if not passphrase or len(passphrase) < 12:
        raise BundleError("serve una passphrase di almeno 12 caratteri")
    if not settings.db_path.exists():
        raise BundleError("database non trovato")
    manifest: dict = {"format": FORMAT, "created_at": datetime.now().isoformat(timespec="seconds"),
                      "platform": platform.system(), "files": {}}
    src = sqlite3.connect(settings.db_path)
    try:
        manifest["schema"] = mig.current_version(src)
        n_tx = src.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        db_bytes = bk._snapshot(src)
    finally:
        src.close()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        _add(tar, "db/budget.sqlite3", db_bytes, manifest)
        for name in (".env", "config.toml"):
            p = settings.config_dir / name
            if p.exists():
                _add(tar, f"config/{name}", p.read_bytes(), manifest)
        if settings.secrets_dir.exists():
            for f in sorted(settings.secrets_dir.rglob("*")):
                if f.is_file() and not f.name.endswith(".tmp"):
                    _add(tar, f"config/secrets/{f.relative_to(settings.secrets_dir)}", f.read_bytes(), manifest)
        if with_code:
            code = _git_source(settings.config_dir)
            if code is None:
                raise BundleError("impossibile includere il codice (git archive non riuscito)")
            _add(tar, "code/source.tar", code, manifest, 0o644)
        _add(tar, "manifest.json", json.dumps(manifest, indent=1).encode(), {"files": {}}, 0o644)
    files = sorted(manifest["files"])
    if not dry_run:
        out = Path(out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_bytes(bk.encrypt(buf.getvalue(), passphrase))
        os.chmod(tmp, 0o600)
        tmp.replace(out)
    return ExportResult(Path(out), files, manifest["schema"], n_tx)


def _open_bundle(path: Path, passphrase: str) -> tuple[dict, dict[str, bytes]]:
    try:
        raw = bk.decrypt(Path(path).expanduser().read_bytes(), passphrase)
    except bk.BackupError as exc:
        raise BundleError(str(exc)) from exc
    members: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for m in tar.getmembers():
            if not m.isfile() or m.name.startswith("/") or ".." in Path(m.name).parts:
                raise BundleError(f"voce non valida nel pacchetto: {m.name}")
            members[m.name] = tar.extractfile(m).read()
    if "manifest.json" not in members:
        raise BundleError("manifest mancante")
    manifest = json.loads(members.pop("manifest.json"))
    if manifest.get("format") != FORMAT:
        raise BundleError(f"formato non supportato: {manifest.get('format')}")
    for name, digest in manifest["files"].items():
        if name not in members or _sha(members[name]) != digest:
            raise BundleError(f"file danneggiato o mancante: {name}")
    return manifest, members


@dataclass
class ImportResult:
    manifest: dict
    written: list[str]
    saved_copies: list[str]
    hints: list[str]


def import_bundle(path: Path, passphrase: str, config_dir: Path, data_dir: Path, dry_run: bool = False,
                  extract_code_to: Path | None = None) -> ImportResult:
    manifest, members = _open_bundle(path, passphrase)
    config_dir, data_dir = Path(config_dir).expanduser(), Path(data_dir).expanduser()
    plan: list[tuple[Path, bytes, int]] = []
    for name, data in members.items():
        if name == "db/budget.sqlite3":
            plan.append((data_dir / "budget.sqlite3", data, 0o600))
        elif name.startswith("config/"):
            plan.append((config_dir / name[len("config/"):], data, 0o600))
    # verifica del database prima di scrivere qualsiasi cosa
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp) / "check.sqlite3"
        t.write_bytes(members["db/budget.sqlite3"])
        c = sqlite3.connect(t)
        try:
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BundleError("database nel pacchetto non integro")
        finally:
            c.close()
    written, saved = [], []
    if not dry_run:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for target, data, mode in plan:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.parent.name == "secrets" or "secrets" in target.parts:
                os.chmod(target.parent, 0o700)
            if target.exists():
                copy = target.with_name(f"{target.name}.pre-import-{stamp}")
                shutil.copy2(target, copy)
                saved.append(str(copy))
            for suffix in ("-wal", "-shm"):
                if target.name == "budget.sqlite3":
                    Path(str(target) + suffix).unlink(missing_ok=True)
            tmpf = target.with_name(target.name + ".tmp")
            tmpf.write_bytes(data)
            os.chmod(tmpf, mode)
            tmpf.replace(target)
            written.append(str(target))
        os.chmod(data_dir, 0o700)
        if extract_code_to and "code/source.tar" in members:
            dest = Path(extract_code_to).expanduser()
            dest.mkdir(parents=True, exist_ok=True)
            with tarfile.open(fileobj=io.BytesIO(members["code/source.tar"]), mode="r:") as tar:
                safe = [m for m in tar.getmembers()
                        if not m.name.startswith("/") and ".." not in Path(m.name).parts and (m.isfile() or m.isdir())]
                if hasattr(tarfile, "data_filter"):          # Python ≥ 3.11.4
                    tar.extractall(dest, members=safe, filter="data")
                else:                                        # es. Debian 12 (3.11.2): solo file e cartelle sicuri
                    tar.extractall(dest, members=safe)
            written.append(f"{dest}/ (codice)")
    else:
        written = [str(t) for t, _, _ in plan]
    hints = PLATFORM_HINTS if manifest.get("platform") == "Darwin" and platform.system() != "Darwin" else []
    return ImportResult(manifest, written, saved, hints)
