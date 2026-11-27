"""ID di sessione Enable Banking in un file JSON dentro secrets/ (permessi 600), mai nel DB."""
from __future__ import annotations

import json
import os
from pathlib import Path


class FileSessionStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8") or "{}")

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def get(self, connection_id: int) -> str | None:
        return self._load().get(str(connection_id))

    def set(self, connection_id: int, session_id: str) -> None:
        data = self._load()
        data[str(connection_id)] = session_id
        self._save(data)

    def delete(self, connection_id: int) -> None:
        data = self._load()
        if data.pop(str(connection_id), None) is not None:
            self._save(data)


class MemorySessionStore:
    def __init__(self) -> None:
        self.data: dict[int, str] = {}

    def get(self, connection_id: int) -> str | None:
        return self.data.get(connection_id)

    def set(self, connection_id: int, session_id: str) -> None:
        self.data[connection_id] = session_id

    def delete(self, connection_id: int) -> None:
        self.data.pop(connection_id, None)
