"""Notifiche su terminale/log: per prove e per quando nessun canale è configurato."""
from __future__ import annotations

import logging

from budget.core.ports import Message

log = logging.getLogger("budget.notify.console")


class ConsoleNotifier:
    name = "console"
    sensitive_ok = True

    def __init__(self, sink=print) -> None:
        self.sink = sink
        self.sent: list[Message] = []

    def send(self, msg: Message) -> None:
        self.sent.append(msg)
        self.sink(f"[notifica] {msg.title}: {msg.body}" + (f" → {msg.link}" if msg.link else ""))
