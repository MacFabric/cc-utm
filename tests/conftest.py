from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from utm.backend import SnapshotInfo, UTMError, VMInfo

ALLOWED = "F1864746-5089-4518-B5CE-E1AF819E726C"   # "macOS 27"
OTHER = "1C7E4E23-DA82-45A5-AF98-51EA434F1E0C"     # "macOS 26"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@dataclass
class FakeUTM:
    """In-memory stand-in for utm.backend.UTM. Records every call."""

    vms: dict[str, list] = field(default_factory=lambda: {
        ALLOWED: ["macOS 27", "apple", "stopped"],
        OTHER: ["macOS 26", "apple", "started"],
    })
    snaps: dict[str, list[SnapshotInfo]] = field(default_factory=dict)
    capture_size: tuple[int, int] = (2256, 1760)
    calls: list[tuple] = field(default_factory=list)
    # status the VM reaches after start / each stop method (None = unchanged)
    after_start: str = "started"
    after_stop: dict[str, str | None] = field(default_factory=lambda: {"request": None, "force": "stopped", "kill": "stopped"})

    def list_vms(self):
        self.calls.append(("list_vms",))
        return [VMInfo(u, n, b, s) for u, (n, b, s) in self.vms.items()]

    def status(self, uuid):
        self.calls.append(("status", uuid))
        return self.vms[uuid][2]

    def start(self, uuid):
        self.calls.append(("start", uuid))
        self.vms[uuid][2] = self.after_start

    def stop(self, uuid, method):
        self.calls.append(("stop", uuid, method))
        if self.vms[uuid][2] == "stopped":
            raise UTMError("The virtual machine is not running.")
        if self.after_stop[method]:
            self.vms[uuid][2] = self.after_stop[method]

    def list_snapshots(self, uuid):
        self.calls.append(("list_snapshots", uuid))
        return list(self.snaps.get(uuid, []))

    def create_snapshot(self, uuid, name):
        self.calls.append(("create_snapshot", uuid, name))
        if self.vms[uuid][2] != "stopped":
            raise UTMError("The virtual machine must be stopped for this snapshot operation.")
        s = SnapshotInfo(f"ID-{len(self.snaps.get(uuid, []))}", name, "2026-11-29T00:00:00Z", 1, False, False)
        self.snaps.setdefault(uuid, []).insert(0, s)
        return s

    def restore_snapshot(self, uuid, snapshot_id):
        self.calls.append(("restore_snapshot", uuid, snapshot_id))
        if self.vms[uuid][2] != "stopped":
            raise UTMError("The virtual machine must be stopped for this snapshot operation.")

    def delete_snapshot(self, uuid, snapshot_id):
        self.calls.append(("delete_snapshot", uuid, snapshot_id))
        self.snaps[uuid] = [s for s in self.snaps.get(uuid, []) if s.id != snapshot_id]

    def capture(self, uuid, path: Path):
        self.calls.append(("capture", uuid))
        Path(path).write_bytes(b"CAPTURE")

    def image_size(self, path):
        return self.capture_size

    def resize(self, src, dst, max_edge):
        self.calls.append(("resize", max_edge))
        Path(dst).write_bytes(b"SMALL")

    def click(self, uuid, x, y, button):
        self.calls.append(("click", uuid, x, y, button))

    def keystroke(self, uuid, text):
        self.calls.append(("keystroke", uuid, text))

    def scan_codes(self, uuid, codes):
        self.calls.append(("scan_codes", uuid, list(codes)))

    def names(self):
        return [c[0] for c in self.calls]


class FakeAwake:
    def __init__(self):
        self.held = False

    def hold(self):
        self.held = True

    def release(self):
        self.held = False
