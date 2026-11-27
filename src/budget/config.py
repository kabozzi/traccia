"""Caricamento della configurazione: .env (segreti, percorsi) + config.toml (comportamento).

Precedenza: variabili d'ambiente BUDGET_* > .env > valori predefiniti.
Nessun segreto o percorso personale è scritto nel codice.
"""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

REPO_ROOT = Path(__file__).resolve().parents[2]


class ConfigError(RuntimeError):
    pass


def default_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Budget"
    xdg = os.environ.get("XDG_DATA_HOME")
    return Path(xdg) / "budget" if xdg else Path.home() / ".local" / "share" / "budget"


def is_cloud_synced(path: Path) -> bool:
    """True se il percorso è dentro iCloud Drive o un'altra cartella sincronizzata nel cloud."""
    p = path.expanduser().resolve()
    parts = set(p.parts)
    if "Mobile Documents" in parts or "CloudStorage" in parts:
        return True
    if sys.platform == "darwin":
        icloud = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
        for name in ("Documents", "Desktop"):
            # "Scrivania e Documenti" su iCloud attivo
            if (icloud / name).exists() and p.is_relative_to(Path.home() / name):
                return True
    return False


@dataclass(frozen=True)
class Settings:
    config_dir: Path
    data_dir: Path
    web_host: str = "127.0.0.1"
    web_port: int = 8766
    web_password_hash: str | None = None
    session_secret: str | None = None
    tls_cert: Path | None = None
    tls_key: Path | None = None
    log_level: str = "INFO"
    toml: dict = field(default_factory=dict)
    env: dict = field(default_factory=dict, repr=False)   # contiene segreti: mai stampato

    def get(self, key: str, default: str | None = None) -> str | None:
        v = self.env.get(key)
        return v if v not in (None, "") else default

    @property
    def db_path(self) -> Path:
        return self.data_dir / "budget.sqlite3"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def imports_dir(self) -> Path:
        return self.data_dir / "imports"

    @property
    def env_file(self) -> Path:
        return self.config_dir / ".env"

    @property
    def secrets_dir(self) -> Path:
        return self.config_dir / "secrets"

    def section(self, name: str) -> dict:
        return dict(self.toml.get(name, {}))

    @property
    def bank_account_name(self) -> str:
        return self.section("accounts").get("bank", "MPS")

    @property
    def cash_account_name(self) -> str:
        return self.section("accounts").get("cash", "Contanti")

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.backups_dir, self.logs_dir, self.imports_dir):
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)


def _opt_path(value: str | None) -> Path | None:
    return Path(value).expanduser() if value else None


def load_settings(config_dir: str | Path | None = None, overrides: dict | None = None,
                  allow_cloud: bool = False) -> Settings:
    cdir = Path(config_dir or os.environ.get("BUDGET_CONFIG_DIR") or REPO_ROOT).expanduser()
    env: dict[str, str | None] = {}
    if (cdir / ".env").exists():
        env.update(dotenv_values(cdir / ".env"))
    env.update({k: v for k, v in os.environ.items() if k.startswith("BUDGET_")})
    if overrides:
        env.update(overrides)

    toml_data: dict = {}
    toml_path = cdir / "config.toml"
    if toml_path.exists():
        toml_data = tomllib.loads(toml_path.read_text(encoding="utf-8"))

    data_dir = _opt_path(env.get("BUDGET_DATA_DIR")) or default_data_dir()
    if not allow_cloud and is_cloud_synced(data_dir):
        raise ConfigError(
            "La cartella dati è dentro iCloud/cloud: non è consentito. "
            "Imposta BUDGET_DATA_DIR fuori da iCloud Drive."
        )
    try:
        port = int(env.get("BUDGET_WEB_PORT") or 8766)
    except ValueError as exc:
        raise ConfigError("BUDGET_WEB_PORT non è un numero") from exc

    return Settings(
        config_dir=cdir,
        data_dir=data_dir,
        web_host=env.get("BUDGET_WEB_HOST") or "127.0.0.1",
        web_port=port,
        web_password_hash=env.get("BUDGET_WEB_PASSWORD_HASH") or None,
        session_secret=env.get("BUDGET_SESSION_SECRET") or None,
        tls_cert=_opt_path(env.get("BUDGET_TLS_CERT")),
        tls_key=_opt_path(env.get("BUDGET_TLS_KEY")),
        log_level=(env.get("BUDGET_LOG_LEVEL") or "INFO").upper(),
        toml=toml_data,
        env={k: v for k, v in env.items() if k.startswith("BUDGET_") and v is not None},
    )


def set_env_values(env_file: Path, values: dict[str, str]) -> None:
    """Aggiorna (o aggiunge) chiavi nel file .env mantenendo il resto. Permessi 600."""
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    remaining = dict(values)
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if key in remaining and not line.lstrip().startswith("#"):
            out.append(f"{key}='{remaining.pop(key)}'")
        else:
            out.append(line)
    out.extend(f"{k}='{v}'" for k, v in remaining.items())
    env_file.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(env_file, 0o600)
