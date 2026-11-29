import json
import re
import subprocess
from pathlib import Path

import pytest

from utm import backend
from utm.backend import UTM, AutomationDenied, Awake, SnapshotInfo, UTMError, VMInfo

UUID = "F1864746-5089-4518-B5CE-E1AF819E726C"
UTMCTL = "/Applications/UTM.app/Contents/MacOS/utmctl"


class FakeRunner:
    def __init__(self):
        self.calls: list[tuple[list[str], str | None]] = []
        self.queue: list[subprocess.CompletedProcess] = []

    def next(self, stdout="", stderr="", returncode=0):
        self.queue.append(subprocess.CompletedProcess([], returncode, stdout, stderr))

    def __call__(self, argv, stdin=None):
        self.calls.append((list(argv), stdin))
        if self.queue:
            return self.queue.pop(0)
        return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def fake():
    return FakeRunner()


def test_osascript_values_go_in_argv_not_script(fake):
    UTM(run=fake).keystroke(UUID, 'say "hi" \\ end tell')
    argv, script = fake.calls[-1]
    assert argv[:2] == ["osascript", "-"]
    assert argv[2:] == [UUID, 'say "hi" \\ end tell']
    assert 'say "hi"' not in script
    assert "on run argv" in script


def test_vm_addressed_by_id(fake):
    UTM(run=fake).capture(UUID, Path("/tmp/x.png"))
    argv, script = fake.calls[-1]
    assert "virtual machine id (item 1 of argv)" in script
    assert argv[2:] == [UUID, "/tmp/x.png"]


def test_automation_denied_maps(fake):
    fake.next(returncode=1, stderr="execution error: Not authorized to send Apple events to UTM. (-1743)")
    with pytest.raises(AutomationDenied, match="Privacy & Security"):
        UTM(run=fake).status(UUID)


def test_other_osascript_error_raises_clean_message(fake):
    fake.next(returncode=1, stderr="26:235: execution error: UTM got an error: The virtual machine is not running. (-2700)\n")
    with pytest.raises(UTMError) as e:
        UTM(run=fake).capture(UUID, Path("/tmp/x.png"))
    assert str(e.value) == "The virtual machine is not running."
    assert not isinstance(e.value, AutomationDenied)


def test_status_strips_output(fake):
    fake.next(stdout="started\n")
    assert UTM(run=fake).status(UUID) == "started"


def test_list_vms_parses_delimited_lines(fake):
    fake.next(stdout=f"{UUID}\tmacOS 27\tapple\tstopped\nAAAA\tmac\tqemu\tstarted\n")
    assert UTM(run=fake).list_vms() == [
        VMInfo(UUID, "macOS 27", "apple", "stopped"),
        VMInfo("AAAA", "mac", "qemu", "started"),
    ]


SNAP_JSON = json.dumps([
    {"basedOn": "6CA7", "created": "2026-11-29T19:11:21Z", "dataMissing": False, "id": "E6C4",
     "includesRunningState": False, "modified": "2026-11-29T19:11:21Z", "name": "probe-stopped 2", "size": 4194304},
    {"basedOn": "", "created": "2026-11-29T19:11:20Z", "dataMissing": True, "id": "6CA7",
     "includesRunningState": True, "modified": "2026-11-29T19:11:20Z", "name": "probe-stopped", "size": 1},
])


def test_list_snapshots_parses_utmctl_json(fake):
    fake.next(stdout=SNAP_JSON)
    snaps = UTM(run=fake).list_snapshots(UUID)
    assert fake.calls[-1][0] == [UTMCTL, "snapshot", "list", UUID, "--json"]
    assert snaps[0] == SnapshotInfo("E6C4", "probe-stopped 2", "2026-11-29T19:11:21Z", 4194304, False, False)
    assert snaps[1].includes_running_state is True and snaps[1].data_missing is True


def test_list_snapshots_empty(fake):
    fake.next(stdout="[\n\n]\n")
    assert UTM(run=fake).list_snapshots(UUID) == []


def test_utmctl_error_raises(fake):
    fake.next(returncode=1, stderr="Error: something broke")
    with pytest.raises(UTMError, match="something broke"):
        UTM(run=fake).list_snapshots(UUID)


@pytest.mark.parametrize("method", ["request", "force", "kill"])
def test_stop_methods_pass_method_as_argv(fake, method):
    UTM(run=fake).stop(UUID, method)
    argv, script = fake.calls[-1]
    assert argv[2:] == [UUID, method]
    assert f"by {method}" in script


def test_stop_rejects_unknown_method(fake):
    with pytest.raises(ValueError):
        UTM(run=fake).stop(UUID, "nuke")
    assert fake.calls == []


def test_create_snapshot_returns_actual_snapshot(fake):
    fake.next(stdout="E6C4\n")          # osascript returns the new id
    fake.next(stdout=SNAP_JSON)          # list to fetch full info
    snap = UTM(run=fake).create_snapshot(UUID, "probe-stopped")
    assert fake.calls[0][0][2:] == [UUID, "probe-stopped"]
    assert snap.name == "probe-stopped 2" and snap.id == "E6C4"


def test_restore_by_id(fake):
    UTM(run=fake).restore_snapshot(UUID, "E6C4")
    argv, script = fake.calls[-1]
    assert argv[2:] == [UUID, "E6C4"]
    assert "restore" in script and "whose id is (item 2 of argv)" in script


def test_click_sends_ints_and_button(fake):
    UTM(run=fake).click(UUID, 10, 20, "right")
    argv, _ = fake.calls[-1]
    assert argv[2:] == [UUID, "10", "20", "right"]


def test_scan_codes_each_as_argv(fake):
    UTM(run=fake).scan_codes(UUID, [0xE05B, 0x39, 0xB9, 0xE0DB])
    argv, _ = fake.calls[-1]
    assert argv[2:] == [UUID, "57435", "57", "185", "57563"]


def test_image_size_and_resize_use_sips(fake):
    fake.next(stdout="/tmp/x.png\n  pixelWidth: 2170\n  pixelHeight: 1556\n")
    utm = UTM(run=fake)
    assert utm.image_size(Path("/tmp/x.png")) == (2170, 1556)
    utm.resize(Path("/tmp/x.png"), Path("/tmp/y.png"), 1568)
    assert fake.calls[-1][0] == ["sips", "-Z", "1568", "/tmp/x.png", "--out", "/tmp/y.png"]


def test_no_forbidden_verbs_in_module():
    src = Path(backend.__file__).read_text()
    # AppleScript/utmctl verbs that must never appear (Python's `import` is fine)
    for verb in ["duplicate", "make new", "update configuration", "export", "clone", "--hide"]:
        assert verb not in src, verb
    # the only deletion is of a single snapshot; never a VM
    assert re.findall(r"\bdelete\b(?! snapshot)", src) == []
    assert "delete snapshot" in src


def test_delete_snapshot_by_id(fake):
    UTM(run=fake).delete_snapshot(UUID, "E6C4")
    argv, script = fake.calls[-1]
    assert argv[2:] == [UUID, "E6C4"]
    assert "delete snapshot (first snapshot of vm whose id is (item 2 of argv))" in script


class FakeProc:
    def __init__(self, argv):
        self.argv = argv
        self.terminated = False

    def terminate(self):
        self.terminated = True

    def poll(self):
        return 0 if self.terminated else None


def test_awake_hold_is_idempotent_and_release_terminates():
    procs = []
    awake = Awake(popen=lambda argv: procs.append(FakeProc(argv)) or procs[-1])
    awake.hold()
    awake.hold()
    assert len(procs) == 1 and procs[0].argv[:3] == ["caffeinate", "-i", "-w"]
    awake.release()
    assert procs[0].terminated
    awake.release()  # no error when nothing is held
    awake.hold()
    assert len(procs) == 2


import shutil


@pytest.mark.skipif(shutil.which("osacompile") is None, reason="needs macOS osacompile")
def test_every_applescript_compiles_against_utm_dictionary(tmp_path):
    scripts = {
        n: v for n, v in vars(backend).items()
        if n.startswith("_") and n[1:].isupper() and isinstance(v, str) and v.startswith("on run argv") and v.rstrip().endswith("end run")
    }
    assert len(scripts) >= 10
    for name, text in scripts.items():
        r = subprocess.run(["osacompile", "-o", str(tmp_path / "c.scpt"), "-e", text], capture_output=True, text=True)
        assert r.returncode == 0, f"{name}: {r.stderr}"


def raising(exc):
    def run(argv, stdin=None):
        raise exc
    return run


@pytest.mark.parametrize("call", [
    lambda u: u.status(UUID),
    lambda u: u.list_snapshots(UUID),
    lambda u: u.image_size(Path("/tmp/x.png")),
    lambda u: u.resize(Path("/tmp/x.png"), Path("/tmp/y.png"), 10),
])
def test_timeout_becomes_utmerror(call):
    with pytest.raises(UTMError, match="did not respond"):
        call(UTM(run=raising(subprocess.TimeoutExpired(["osascript"], 120))))


def test_missing_utmctl_becomes_utmerror():
    with pytest.raises(UTMError, match="not found"):
        UTM(run=raising(FileNotFoundError(2, "No such file", UTMCTL))).list_snapshots(UUID)


def test_bad_utmctl_json_becomes_utmerror(fake):
    fake.next(stdout='[{"unexpected": 1}]')
    with pytest.raises(UTMError, match="snapshot list"):
        UTM(run=fake).list_snapshots(UUID)


def test_default_runner_never_inherits_stdin(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    backend.default_runner(["utmctl", "list"], None)
    assert seen["stdin"] is subprocess.DEVNULL and "input" not in seen
    seen.clear()
    backend.default_runner(["osascript", "-"], "script")
    assert seen["input"] == "script"


def test_awake_child_gets_no_stdio(monkeypatch):
    seen = {}

    class P:
        def __init__(self, argv, **kw):
            seen.update(kw)

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", P)
    Awake().hold()
    assert seen.get("stdin") is subprocess.DEVNULL and seen.get("stdout") is subprocess.DEVNULL
