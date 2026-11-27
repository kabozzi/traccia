"""Notifiche push con ntfy (app per iPhone/Android, server pubblico o proprio). Portabile su Linux.

Il topic è un segreto (chi lo conosce legge i messaggi): va in .env, casuale e lungo.
Questo canale riceve SOLO testi minimi, senza importi né dati personali (sensitive_ok = False):
il dettaglio si vede nella dashboard, raggiungibile dal link della notifica.
"""
from __future__ import annotations

import re
import urllib.request

from budget.core.masking import redact_text
from budget.core.ports import Message

TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{24,64}$")


class NtfyNotifier:
    name = "ntfy"
    sensitive_ok = False

    def __init__(self, topic: str, server: str = "https://ntfy.sh", token: str | None = None,
                 opener=None, timeout: int = 20) -> None:
        if not topic or not TOPIC_RE.match(topic):
            raise ValueError("BUDGET_NTFY_TOPIC mancante o troppo prevedibile (24-64 caratteri a-z, 0-9, _ -)")
        if not server.startswith("https://"):
            raise ValueError("BUDGET_NTFY_SERVER deve essere https://")
        self.url = f"{server.rstrip('/')}/{topic}"
        self._token = token
        self._open = opener or urllib.request.urlopen
        self.timeout = timeout

    def send(self, msg: Message) -> None:
        # per sicurezza il testo passa comunque dal filtro di oscuramento
        body = redact_text(msg.minimal_text())[:300]
        headers = {"Title": "Budget", "Tags": "moneybag", "Priority": "default",
                   "User-Agent": "budget-personale/0.1"}
        if msg.link:
            headers["Click"] = msg.link
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = urllib.request.Request(self.url, data=body.encode("utf-8"), method="POST", headers=headers)
        with self._open(req, timeout=self.timeout) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"ntfy ha risposto {resp.status}")
