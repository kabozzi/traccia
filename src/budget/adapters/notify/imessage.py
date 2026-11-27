"""Notifiche via iMessage dall'app Messaggi del Mac (osascript). Solo macOS.

Il testo e il destinatario sono passati come argomenti allo script (mai concatenati nel
codice AppleScript), quindi non c'è rischio di iniezione.
Permesso necessario: Impostazioni di Sistema › Privacy e sicurezza › Automazione:
il processo che esegue l'app (Terminale, o python3.12 per launchd) deve poter controllare "Messaggi".
"""
from __future__ import annotations

import subprocess

from budget.core.masking import mask_secret
from budget.core.ports import Message

SCRIPT = """
on run argv
  set theRecipient to item 1 of argv
  set theText to item 2 of argv
  tell application "Messages"
    set theService to 1st account whose service type = iMessage
    set theTarget to participant theRecipient of theService
    send theText to theTarget
  end tell
end run
"""


class IMessageError(RuntimeError):
    pass


class IMessageNotifier:
    name = "imessage"
    sensitive_ok = True  # conversazione con te stesso, cifrata end-to-end

    def __init__(self, recipient: str, runner=subprocess.run, timeout: int = 30) -> None:
        if not recipient:
            raise ValueError("BUDGET_IMESSAGE_TO mancante")
        self.recipient = recipient
        self._run = runner
        self.timeout = timeout

    @staticmethod
    def format(msg: Message) -> str:
        text = f"{msg.title}\n{msg.body}".strip()
        if msg.link:
            text += f"\n{msg.link}"   # Messaggi rende cliccabili gli URL
        return text[:3000]

    def send(self, msg: Message) -> None:
        proc = self._run(["/usr/bin/osascript", "-e", SCRIPT, self.recipient, self.format(msg)],
                         capture_output=True, text=True, timeout=self.timeout)
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()
            if "-1743" in err or "Not authorized" in err or "non autorizzat" in err.lower():
                raise IMessageError("permesso di Automazione per Messaggi negato: vedi README, sezione iMessage")
            if "-1728" in err:
                raise IMessageError(f"destinatario non valido o account iMessage assente ({mask_secret(self.recipient)})")
            raise IMessageError(f"osascript ha restituito {proc.returncode}: {err[:200]}")
