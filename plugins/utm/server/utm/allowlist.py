"""The user's allow-list of VMs Claude may control. UUID is authoritative; name is informational.

Missing, unreadable or malformed file = nothing allowed. Re-read on every call so a
change made by /utm:vms (or by hand) takes effect immediately.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

FALLBACK = Path.home() / ".claude/plugins/data/utm-cc-utm/allowlist.json"


def default_path() -> Path:
    env = os.environ.get("UTM_ALLOWLIST", "")
    if env and "${" not in env:
        return Path(env).expanduser()
    return FALLBACK


class AllowList:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _entries(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        allowed = data.get("allowed") if isinstance(data, dict) else None
        if not isinstance(allowed, list):
            return []
        return [e for e in allowed if isinstance(e, dict) and isinstance(e.get("uuid"), str)]

    def uuids(self) -> set[str]:
        return {e["uuid"] for e in self._entries()}

    def is_allowed(self, uuid: str) -> bool:
        return uuid.upper() in {u.upper() for u in self.uuids()}

    def save(self, entries: list[tuple[str, str]]) -> None:
        write_json_atomic(self.path, {"allowed": [{"uuid": u, "name": n} for u, n in entries]})


def write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
