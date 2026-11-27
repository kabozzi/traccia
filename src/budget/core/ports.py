"""Interfacce tra il nucleo e gli adattatori di piattaforma.

Il nucleo dipende solo da queste interfacce; gli adattatori concreti (iMessage, email,
ntfy, cartella iCloud, endpoint HTTPS, launchd, systemd) vivono in budget.adapters.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass
class Message:
    kind: str                     # es. "inbox_error", "test", "consent_expiring"
    title: str
    body: str                     # testo completo (può contenere importi)
    link: str | None = None       # link cliccabile (dashboard, riautorizzazione banca)
    minimal: str | None = None    # testo senza importi/dati sensibili per canali "pubblici" (ntfy)
    dedup_key: str | None = None  # stesso dedup_key + canale = inviato una volta sola
    tags: list[str] = field(default_factory=list)

    def minimal_text(self) -> str:
        return self.minimal or self.title


@runtime_checkable
class Notifier(Protocol):
    name: str
    sensitive_ok: bool            # False = riceve solo Message.minimal_text()

    def send(self, msg: Message) -> None: ...


@dataclass
class InboxItem:
    name: str
    data: bytes
    ref: object = None            # riferimento interno dell'adattatore (percorso, ecc.)


@runtime_checkable
class InboxSource(Protocol):
    name: str

    def pending(self) -> list[InboxItem]: ...
    def mark_done(self, item: InboxItem) -> None: ...
    def mark_error(self, item: InboxItem, reason: str) -> None: ...


@runtime_checkable
class SchedulerInstaller(Protocol):
    name: str

    def render(self) -> dict[str, str]: ...          # nome file -> contenuto
    def install(self, dry_run: bool = False) -> list[str]: ...
    def uninstall(self, dry_run: bool = False) -> list[str]: ...
    def status(self) -> list[str]: ...
