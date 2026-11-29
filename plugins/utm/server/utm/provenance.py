"""Record of snapshots the utm plugin created, so it may delete those and only those.

Missing, unreadable or malformed file = nothing recorded = nothing deletable (fails closed).
Lives next to the allow-list in the plugin data dir, which the guard hook protects.
"""

from __future__ import annotations

import json
from pathlib import Path

from .allowlist import write_json_atomic


class CreatedSnapshots:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _entries(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        snaps = data.get("snapshots") if isinstance(data, dict) else None
        if not isinstance(snaps, list):
            return []
        return [e for e in snaps if isinstance(e, dict) and isinstance(e.get("vm"), str) and isinstance(e.get("id"), str)]

    @staticmethod
    def _match(e: dict, vm: str, snapshot_id: str) -> bool:
        return e["vm"].upper() == vm.upper() and e["id"].upper() == snapshot_id.upper()

    def contains(self, vm: str, snapshot_id: str) -> bool:
        return any(self._match(e, vm, snapshot_id) for e in self._entries())

    def add(self, vm: str, snapshot_id: str, name: str) -> None:
        entries = [e for e in self._entries() if not self._match(e, vm, snapshot_id)]
        entries.append({"vm": vm, "id": snapshot_id, "name": name})
        write_json_atomic(self.path, {"snapshots": entries})

    def remove(self, vm: str, snapshot_id: str) -> None:
        write_json_atomic(self.path, {"snapshots": [e for e in self._entries() if not self._match(e, vm, snapshot_id)]})
