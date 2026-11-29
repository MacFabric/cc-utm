"""The only module that runs processes: UTM via osascript/utmctl, images via sips, caffeinate.

Every AppleScript is a fixed text fed to `osascript -` on stdin. Caller values
(VM ids, text to type, names) travel as argv and are read with `on run argv`,
so nothing a caller supplies is ever parsed as AppleScript.

This module deliberately offers no way to create, copy, reconfigure or remove a
VM. It can remove a single snapshot by id; the server only lets it remove
snapshots the plugin itself created.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

Runner = Callable[[list[str], "str | None"], "subprocess.CompletedProcess[str]"]

UTMCTL = "/Applications/UTM.app/Contents/MacOS/utmctl"

AUTOMATION_DENIED = (
    "macOS has not allowed Claude Code to control UTM. Approve it in System Settings → "
    "Privacy & Security → Automation (enable UTM under the app running Claude Code), then retry."
)


TIMEOUT = 120


def default_runner(argv: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    # Never let a child inherit our stdin: it is the MCP stdio channel.
    io = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, **io)


class UTMError(Exception):
    pass


class AutomationDenied(UTMError):
    def __init__(self) -> None:
        super().__init__(AUTOMATION_DENIED)


@dataclass(frozen=True)
class VMInfo:
    uuid: str
    name: str
    backend: str
    status: str


@dataclass(frozen=True)
class SnapshotInfo:
    id: str
    name: str
    created: str
    size: int
    includes_running_state: bool
    data_missing: bool


_PREAMBLE = 'on run argv\ntell application "UTM"\nset vm to virtual machine id (item 1 of argv)\n'
_END = "end tell\nend run\n"


def _script(body: str) -> str:
    return _PREAMBLE + body + "\n" + _END


_LIST_VMS = """on run argv
tell application "UTM"
set out to ""
repeat with vm in virtual machines
set out to out & (id of vm) & tab & (name of vm) & tab & ((backend of vm) as text) & tab & ((status of vm) as text) & linefeed
end repeat
return out
end tell
end run
"""

_STATUS = _script("return (status of vm) as text")
_START = _script("start vm")
_STOP = _script(
    """set m to item 2 of argv
if m is "request" then
stop vm by request
else if m is "force" then
stop vm by force
else if m is "kill" then
stop vm by kill
end if"""
)
_CREATE_SNAPSHOT = _script("set s to create snapshot vm named (item 2 of argv)\nreturn id of s")
_RESTORE = _script("restore (first snapshot of vm whose id is (item 2 of argv))")
_DELETE_SNAPSHOT = _script("delete snapshot (first snapshot of vm whose id is (item 2 of argv))")
_CAPTURE = _script("capture screen vm to (POSIX file (item 2 of argv))")
_CLICK = _script(
    """set p to {(item 2 of argv) as integer, (item 3 of argv) as integer}
set b to item 4 of argv
if b is "right" then
input mouse click vm at p with mouse button right
else if b is "middle" then
-- raw code: the bare word `middle` is AppleScript's own keyword
input mouse click vm at p with mouse button «constant MsBtMsMd»
else
input mouse click vm at p with mouse button left
end if"""
)
_KEYSTROKE = _script("input keystroke vm text (item 2 of argv)")
_SCAN_CODES = _script(
    """set codeList to {}
repeat with i from 2 to (count of argv)
set end of codeList to ((item i of argv) as integer)
end repeat
input scan code vm codes codeList"""
)

_ERR_RE = re.compile(r"execution error:\s*(?:UTM got an error:\s*)?(.*?)\s*(?:\((-?\d+)\))?\s*$", re.S)


class UTM:
    def __init__(self, run: Runner = default_runner, utmctl: str = UTMCTL) -> None:
        self._run = run
        self._utmctl = utmctl

    # --- plumbing -------------------------------------------------------
    def _exec(self, argv: list[str], stdin: str | None) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(argv, stdin)
        except subprocess.TimeoutExpired:
            raise UTMError(
                f"UTM did not respond within {TIMEOUT} s ({os.path.basename(argv[0])}); it may be "
                "showing a dialog on the host. Check the UTM window, then retry."
            ) from None
        except OSError as e:
            raise UTMError(
                f"{argv[0]} not found or not runnable ({e.strerror or e}). Is UTM installed in /Applications?"
            ) from None

    def _osa(self, script: str, *args: str) -> str:
        res = self._exec(["osascript", "-", *args], script)
        if res.returncode != 0:
            err = (res.stderr or "").strip()
            if "-1743" in err or "Not authorized to send Apple events" in err:
                raise AutomationDenied()
            m = _ERR_RE.search(err)
            raise UTMError(m.group(1) if m and m.group(1) else err or "osascript failed")
        return res.stdout

    def _ctl(self, *args: str) -> str:
        res = self._exec([self._utmctl, *args], None)
        if res.returncode != 0:
            raise UTMError((res.stderr or res.stdout or "utmctl failed").strip())
        return res.stdout

    # --- VMs ------------------------------------------------------------
    def list_vms(self) -> list[VMInfo]:
        out = self._osa(_LIST_VMS)
        vms = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 4:
                vms.append(VMInfo(*parts))
        return vms

    def status(self, uuid: str) -> str:
        return self._osa(_STATUS, uuid).strip()

    def start(self, uuid: str) -> None:
        self._osa(_START, uuid)

    def stop(self, uuid: str, method: Literal["request", "force", "kill"]) -> None:
        if method not in ("request", "force", "kill"):
            raise ValueError(f"unknown stop method {method!r}; use request, force or kill")
        self._osa(_STOP, uuid, method)

    # --- snapshots ------------------------------------------------------
    def list_snapshots(self, uuid: str) -> list[SnapshotInfo]:
        out = self._ctl("snapshot", "list", uuid, "--json")
        try:
            return [
                SnapshotInfo(
                    id=s["id"],
                    name=s["name"],
                    created=s.get("created", ""),
                    size=int(s.get("size", 0)),
                    includes_running_state=bool(s.get("includesRunningState", False)),
                    data_missing=bool(s.get("dataMissing", False)),
                )
                for s in json.loads(out or "[]")
            ]
        except (ValueError, KeyError, TypeError) as e:
            raise UTMError(f"unexpected utmctl snapshot list output ({e}): {out[:200]!r}") from None

    def create_snapshot(self, uuid: str, name: str) -> SnapshotInfo:
        sid = self._osa(_CREATE_SNAPSHOT, uuid, name).strip()
        for s in self.list_snapshots(uuid):
            if s.id == sid:
                return s
        raise UTMError(f"snapshot {sid} was created but is not listed")

    def restore_snapshot(self, uuid: str, snapshot_id: str) -> None:
        self._osa(_RESTORE, uuid, snapshot_id)

    def delete_snapshot(self, uuid: str, snapshot_id: str) -> None:
        self._osa(_DELETE_SNAPSHOT, uuid, snapshot_id)

    # --- display and input ----------------------------------------------
    def capture(self, uuid: str, path: Path) -> None:
        self._osa(_CAPTURE, uuid, str(path))

    def click(self, uuid: str, x: int, y: int, button: Literal["left", "right", "middle"]) -> None:
        self._osa(_CLICK, uuid, str(int(x)), str(int(y)), button)

    def keystroke(self, uuid: str, text: str) -> None:
        self._osa(_KEYSTROKE, uuid, text)

    def scan_codes(self, uuid: str, codes: list[int]) -> None:
        self._osa(_SCAN_CODES, uuid, *(str(int(c)) for c in codes))

    # --- images ---------------------------------------------------------
    def image_size(self, path: Path) -> tuple[int, int]:
        res = self._exec(["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)], None)
        w = re.search(r"pixelWidth:\s*(\d+)", res.stdout or "")
        h = re.search(r"pixelHeight:\s*(\d+)", res.stdout or "")
        if res.returncode != 0 or not (w and h):
            raise UTMError(f"could not read image size of {path}: {(res.stderr or '').strip()}")
        return int(w.group(1)), int(h.group(1))

    def resize(self, src: Path, dst: Path, max_edge: int) -> None:
        res = self._exec(["sips", "-Z", str(max_edge), str(src), "--out", str(dst)], None)
        if res.returncode != 0:
            raise UTMError(f"could not resize screenshot: {(res.stderr or '').strip()}")


class Awake:
    """Holds a `caffeinate -i` idle-sleep assertion tied to this process's lifetime."""

    def __init__(self, popen: Callable[[list[str]], object] | None = None) -> None:
        self._popen = popen or (
            lambda argv: subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        )
        self._proc = None

    def hold(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._proc = self._popen(["caffeinate", "-i", "-w", str(os.getpid())])

    def release(self) -> None:
        if self._proc is not None:
            self._proc.terminate()
            self._proc = None
