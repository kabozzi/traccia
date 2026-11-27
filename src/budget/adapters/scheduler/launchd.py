"""Job utente di launchd (~/Library/LaunchAgents). Solo macOS, nessun diritto di admin.

- local.budget.runner: `budget run-due` ogni N minuti e all'avvio/login (recupera i job saltati
  se il Mac era spento o in stop: launchd non accumula le esecuzioni perse, ma run-due sa
  cosa è scaduto).
- local.budget.web: la dashboard, sempre attiva (KeepAlive).
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

PREFIX = "local.budget"


class LaunchdScheduler:
    name = "launchd"

    def __init__(self, python: Path, config_dir: Path, logs_dir: Path, interval_minutes: int = 5,
                 with_web: bool = True, agents_dir: Path | None = None, runner=subprocess.run) -> None:
        self.python, self.config_dir, self.logs_dir = Path(python), Path(config_dir), Path(logs_dir)
        self.interval = max(1, int(interval_minutes)) * 60
        self.with_web = with_web
        self.agents_dir = agents_dir or Path.home() / "Library" / "LaunchAgents"
        self._run = runner

    @property
    def domain(self) -> str:
        return f"gui/{os.getuid()}"

    def _job(self, label: str, args: list[str], **extra) -> bytes:
        plist = {
            "Label": label,
            "ProgramArguments": [str(self.python), "-m", "budget.cli", *args],
            "WorkingDirectory": str(self.config_dir),
            "EnvironmentVariables": {"BUDGET_CONFIG_DIR": str(self.config_dir), "PYTHONUNBUFFERED": "1"},
            "StandardOutPath": str(self.logs_dir / f"launchd-{label.split('.')[-1]}.log"),
            "StandardErrorPath": str(self.logs_dir / f"launchd-{label.split('.')[-1]}.log"),
            "RunAtLoad": True,
            "Umask": 0o077,
            **extra,
        }
        return plistlib.dumps(plist)

    def jobs(self) -> dict[str, bytes]:
        out = {f"{PREFIX}.runner": self._job(f"{PREFIX}.runner", ["run-due"], StartInterval=self.interval,
                                             ProcessType="Background")}
        if self.with_web:
            out[f"{PREFIX}.web"] = self._job(f"{PREFIX}.web", ["web"], KeepAlive=True, ProcessType="Interactive",
                                             ThrottleInterval=30)
        return out

    def render(self) -> dict[str, str]:
        return {f"{label}.plist": data.decode() for label, data in self.jobs().items()}

    def _launchctl(self, *args: str) -> subprocess.CompletedProcess:
        return self._run(["/bin/launchctl", *args], capture_output=True, text=True)

    def install(self, dry_run: bool = False) -> list[str]:
        if sys.platform != "darwin":
            raise RuntimeError("launchd è disponibile solo su macOS")
        log = []
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        for label, data in self.jobs().items():
            path = self.agents_dir / f"{label}.plist"
            log.append(f"{'[DRY-RUN] ' if dry_run else ''}scrivo {path}")
            if dry_run:
                continue
            self._launchctl("bootout", f"{self.domain}/{label}")
            path.write_bytes(data)
            os.chmod(path, 0o644)
            r = self._launchctl("bootstrap", self.domain, str(path))
            log.append(f"  bootstrap {label}: {'ok' if r.returncode == 0 else (r.stderr or '').strip()}")
        return log

    def uninstall(self, dry_run: bool = False) -> list[str]:
        log = []
        for label in (f"{PREFIX}.runner", f"{PREFIX}.web"):
            path = self.agents_dir / f"{label}.plist"
            if not path.exists():
                continue
            log.append(f"{'[DRY-RUN] ' if dry_run else ''}rimuovo {label}")
            if not dry_run:
                self._launchctl("bootout", f"{self.domain}/{label}")
                path.unlink(missing_ok=True)
        return log or ["nessun job installato"]

    def status(self) -> list[str]:
        out = []
        for label in (f"{PREFIX}.runner", f"{PREFIX}.web"):
            r = self._launchctl("print", f"{self.domain}/{label}")
            if r.returncode != 0:
                out.append(f"{label}: non caricato")
                continue
            info = {}
            for line in r.stdout.splitlines():
                line = line.strip()
                for key in ("state", "last exit code", "pid", "runs"):
                    if line.startswith(f"{key} ="):
                        info[key] = line.split("=", 1)[1].strip()
            out.append(f"{label}: " + ", ".join(f"{k} {v}" for k, v in info.items()))
        return out

    def kickstart(self, label_suffix: str = "runner") -> str:
        r = self._launchctl("kickstart", "-k", f"{self.domain}/{PREFIX}.{label_suffix}")
        return "ok" if r.returncode == 0 else (r.stderr or "").strip()
