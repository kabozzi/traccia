"""Inbox su cartella: un file JSON per voce. Elaborati → processed/, errori → errors/.

Funziona con qualsiasi cartella (anche su Linux). Per iCloud Drive usa ICloudFolderInbox,
che prima forza lo scaricamento dei file non ancora presenti sul Mac.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from budget.core.ports import InboxItem

MAX_BYTES = 64 * 1024


class FolderInbox:
    name = "folder"

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser()
        self.processed = self.root / "processed"
        self.errors = self.root / "errors"

    def ensure(self) -> None:
        for d in (self.root, self.processed, self.errors):
            d.mkdir(parents=True, exist_ok=True)

    def _candidates(self) -> list[Path]:
        if not self.root.exists():
            return []
        return sorted(p for p in self.root.iterdir()
                      if p.is_file() and p.suffix.lower() == ".json" and not p.name.startswith("."))

    def pending(self) -> list[InboxItem]:
        items = []
        for p in self._candidates():
            try:
                with p.open("rb") as fh:
                    data = fh.read(MAX_BYTES + 1)  # oltre il limite: verrà scartato come "troppo grande"
            except OSError:
                continue  # file ancora in sincronizzazione: riprova al prossimo giro
            items.append(InboxItem(p.name, data, p))
        return items

    def _move(self, item: InboxItem, dest_dir: Path) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        src: Path = item.ref  # type: ignore[assignment]
        dest = dest_dir / src.name
        if dest.exists():
            dest = dest_dir / f"{src.stem}-{datetime.now():%H%M%S%f}{src.suffix}"
        shutil.move(str(src), str(dest))
        return dest

    def mark_done(self, item: InboxItem) -> None:
        self._move(item, self.processed / datetime.now().strftime("%Y-%m"))

    def mark_error(self, item: InboxItem, reason: str) -> None:
        dest = self._move(item, self.errors)
        note = dest.with_suffix(dest.suffix + ".errore.txt")
        note.write_text(f"{datetime.now():%Y-%m-%d %H:%M} – {reason}\n", encoding="utf-8")


class ICloudFolderInbox(FolderInbox):
    """Come FolderInbox, ma su macOS chiede a iCloud di scaricare i file non ancora locali
    (segnaposto ".nome.json.icloud")."""

    name = "icloud_folder"

    def materialize(self) -> int:
        if sys.platform != "darwin" or not self.root.exists():
            return 0
        n = 0
        for p in self.root.iterdir():
            if p.name.startswith(".") and p.name.endswith(".json.icloud"):
                real = self.root / p.name[1:-len(".icloud")]
                subprocess.run(["/usr/bin/brctl", "download", str(real)], capture_output=True, timeout=30)
                n += 1
        return n

    def pending(self) -> list[InboxItem]:
        self.materialize()
        return super().pending()


def default_icloud_inbox() -> Path:
    return Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Budget" / "inbox"


def is_writable_dir(p: Path) -> bool:
    return p.is_dir() and os.access(p, os.W_OK)
