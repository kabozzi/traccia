"""File systemd per Linux (servizi utente, nessun root). Solo generazione: l'installazione è manuale.

- budget-web.service      dashboard sempre attiva
- budget-runner.service   esegue `budget run-due` (oneshot)
- budget-runner.timer     ogni N minuti; Persistent=true recupera le esecuzioni perse a VM spenta
Per farli girare anche senza login: `loginctl enable-linger <utente>`.
"""
from __future__ import annotations

from pathlib import Path


class SystemdScheduler:
    name = "systemd"

    def __init__(self, python: Path, config_dir: Path, interval_minutes: int = 5, memory_max: str = "300M") -> None:
        self.python, self.config_dir = Path(python), Path(config_dir)
        self.interval = max(1, int(interval_minutes))
        self.memory_max = memory_max

    def _common(self) -> str:
        return (f"WorkingDirectory={self.config_dir}\n"
                f"Environment=BUDGET_CONFIG_DIR={self.config_dir}\n"
                "Environment=PYTHONUNBUFFERED=1\n"
                "UMask=0077\n"
                "NoNewPrivileges=true\n"
                "PrivateTmp=true\n"
                f"MemoryMax={self.memory_max}\n")

    def render(self) -> dict[str, str]:
        exe = f"{self.python} -m budget.cli"
        return {
            "budget-web.service": (
                "[Unit]\nDescription=Budget personale - dashboard\nAfter=network-online.target\n\n"
                "[Service]\nType=simple\n" + self._common() +
                f"ExecStart={exe} web\nRestart=on-failure\nRestartSec=10\n\n"
                "[Install]\nWantedBy=default.target\n"),
            "budget-runner.service": (
                "[Unit]\nDescription=Budget personale - job pianificati (run-due)\nAfter=network-online.target\n\n"
                "[Service]\nType=oneshot\n" + self._common() + f"ExecStart={exe} run-due\n"),
            "budget-runner.timer": (
                "[Unit]\nDescription=Budget personale - ogni pochi minuti\n\n"
                f"[Timer]\nOnBootSec=2min\nOnUnitActiveSec={self.interval}min\nPersistent=true\n"
                "Unit=budget-runner.service\n\n[Install]\nWantedBy=timers.target\n"),
        }

    def write(self, out_dir: Path, dry_run: bool = False) -> list[Path]:
        out = []
        for name, content in self.render().items():
            p = Path(out_dir) / name
            out.append(p)
            if not dry_run:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
        return out

    def install(self, dry_run: bool = False) -> list[str]:
        raise RuntimeError("installazione manuale: vedi README, sezione «Migrazione su VM Linux»")

    def uninstall(self, dry_run: bool = False) -> list[str]:
        raise RuntimeError("disinstallazione manuale: systemctl --user disable --now budget-web budget-runner.timer")

    def status(self) -> list[str]:
        return ["systemctl --user status budget-web budget-runner.timer"]
