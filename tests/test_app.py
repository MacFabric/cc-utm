import pytest
from mcp import Client

from conftest import ALLOWED, OTHER, FakeAwake, FakeUTM
from utm.allowlist import AllowList
from utm.app import build_server
from utm.backend import SnapshotInfo

pytestmark = pytest.mark.anyio

TOOLS = {"list_vms", "vm_status", "start_vm", "stop_vm", "hard_reboot", "list_snapshots",
         "create_snapshot", "restore_snapshot", "screenshot", "click", "type_text",
         "press_keys", "manage_allowlist", "delete_snapshot"}


@pytest.fixture
def env(tmp_path):
    utm = FakeUTM()
    allow = AllowList(tmp_path / "allow.json")
    allow.save([(ALLOWED, "macOS 27")])
    awake = FakeAwake()
    server = build_server(utm, allow, awake, sleep=lambda s: None, tmpdir=tmp_path)
    return utm, allow, awake, server


async def call(server, tool, **args):
    async with Client(server) as c:
        r = await c.call_tool(tool, args)
    return r


def text(r):
    return "\n".join(b.text for b in r.content if b.type == "text")


async def test_no_forbidden_tools_exposed(env):
    *_, server = env
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert names == TOOLS


async def test_list_vms_shows_allowed_flag(env):
    *_, server = env
    out = text(await call(server, "list_vms"))
    assert "macOS 27" in out and "macOS 26" in out
    line27 = next(l for l in out.splitlines() if "macOS 27" in l)
    line26 = next(l for l in out.splitlines() if "macOS 26" in l)
    assert "yes" in line27 and "no" in line26


async def test_not_allowed_blocks_before_any_utm_call(env):
    utm, *_, server = env
    r = await call(server, "start_vm", vm="macOS 26")
    assert r.is_error
    assert "VM 'macOS 26' is not allowed; ask the user to run /utm:vms" in text(r)
    assert utm.names() == ["list_vms"]


@pytest.mark.parametrize("tool,args", [
    ("vm_status", {}), ("stop_vm", {}), ("hard_reboot", {}), ("list_snapshots", {}),
    ("create_snapshot", {"name": "x"}), ("restore_snapshot", {"snapshot": "x"}), ("screenshot", {}),
    ("delete_snapshot", {"snapshot": "x"}),
    ("click", {"x": 1, "y": 1}), ("type_text", {"text": "a"}), ("press_keys", {"keys": "a"}),
])
async def test_every_vm_tool_enforces_allowlist(env, tool, args):
    utm, *_, server = env
    r = await call(server, tool, vm=OTHER, **args)
    assert r.is_error and "not allowed" in text(r)
    assert utm.names() == ["list_vms"]


async def test_resolve_by_uuid_case_insensitive(env):
    *_, server = env
    r = await call(server, "vm_status", vm=ALLOWED.lower())
    assert not r.is_error and "stopped" in text(r)


async def test_resolve_ambiguous_name_lists_uuids(env):
    utm, allow, *_ , server = env
    utm.vms["AAAA-1"] = ["dup", "apple", "stopped"]
    utm.vms["BBBB-2"] = ["dup", "apple", "stopped"]
    r = await call(server, "vm_status", vm="dup")
    assert r.is_error and "AAAA-1" in text(r) and "BBBB-2" in text(r)


async def test_resolve_unknown_lists_names(env):
    *_, server = env
    r = await call(server, "vm_status", vm="nope")
    assert r.is_error and "macOS 27" in text(r)


async def test_start_waits_until_started_and_holds_awake(env):
    utm, _, awake, server = env
    r = await call(server, "start_vm", vm="macOS 27")
    assert not r.is_error and "started" in text(r)
    assert ("start", ALLOWED) in utm.calls and awake.held


async def test_start_already_running(env):
    utm, _, awake, server = env
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "start_vm", vm="macOS 27")
    assert "already" in text(r) and ("start", ALLOWED) not in utm.calls


async def test_start_timeout_reports(env):
    utm, *_, server = env
    utm.after_start = "starting"
    r = await call(server, "start_vm", vm="macOS 27")
    assert r.is_error and "starting" in text(r)


async def test_stop_force_releases_awake(env):
    utm, _, awake, server = env
    await call(server, "start_vm", vm="macOS 27")
    r = await call(server, "stop_vm", vm="macOS 27", method="force")
    assert not r.is_error and utm.vms[ALLOWED][2] == "stopped" and not awake.held


async def test_stop_request_timeout_does_not_escalate(env):
    utm, *_, server = env
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "stop_vm", vm="macOS 27")
    assert r.is_error
    assert "shutdown dialog" in text(r) and "force" in text(r)
    assert [c for c in utm.calls if c[0] == "stop"] == [("stop", ALLOWED, "request")]


async def test_hard_reboot_sequence(env):
    utm, _, awake, server = env
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "hard_reboot", vm="macOS 27")
    assert not r.is_error
    assert [c for c in utm.calls if c[0] in ("stop", "start")] == [("stop", ALLOWED, "force"), ("start", ALLOWED)]
    assert awake.held


async def test_create_snapshot_refuses_while_running(env):
    utm, *_, server = env
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "create_snapshot", vm="macOS 27", name="base")
    assert r.is_error and "stop_first" in text(r)
    assert "create_snapshot" not in utm.names()


async def test_create_snapshot_with_stop_first(env):
    utm, *_, server = env
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "create_snapshot", vm="macOS 27", name="base", stop_first=True)
    assert not r.is_error and "base" in text(r) and "ID-0" in text(r)
    assert utm.names().index("stop") < utm.names().index("create_snapshot")


async def test_create_snapshot_reports_actual_name(env):
    utm, *_, server = env
    real = utm.create_snapshot
    utm.create_snapshot = lambda u, n: real(u, n + " 2")
    r = await call(server, "create_snapshot", vm="macOS 27", name="base")
    assert "base 2" in text(r)


def _snaps(utm):
    utm.snaps[ALLOWED] = [
        SnapshotInfo("S1", "clean", "t", 1, False, False),
        SnapshotInfo("S2", "dup", "t", 1, False, False),
        SnapshotInfo("S3", "dup", "t", 1, True, False),
    ]


async def test_list_snapshots(env):
    utm, *_, server = env
    _snaps(utm)
    out = text(await call(server, "list_snapshots", vm="macOS 27"))
    assert "clean" in out and "S1" in out


async def test_restore_refuses_while_running(env):
    utm, *_, server = env
    _snaps(utm)
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "restore_snapshot", vm="macOS 27", snapshot="clean")
    assert r.is_error and "stop_first" in text(r)
    assert "restore_snapshot" not in utm.names() and "stop" not in utm.names()


async def test_restore_with_stop_first_force_stops_then_restores(env):
    utm, *_, server = env
    _snaps(utm)
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "restore_snapshot", vm="macOS 27", snapshot="clean", stop_first=True)
    assert not r.is_error
    assert ("stop", ALLOWED, "force") in utm.calls and ("restore_snapshot", ALLOWED, "S1") in utm.calls
    assert "boot" in text(r)


async def test_restore_by_id(env):
    utm, *_, server = env
    _snaps(utm)
    await call(server, "restore_snapshot", vm="macOS 27", snapshot="S3")
    assert ("restore_snapshot", ALLOWED, "S3") in utm.calls


async def test_restore_ambiguous_snapshot_name(env):
    utm, *_, server = env
    _snaps(utm)
    r = await call(server, "restore_snapshot", vm="macOS 27", snapshot="dup")
    assert r.is_error and "S2" in text(r) and "S3" in text(r)
    assert "restore_snapshot" not in utm.names()


async def test_restore_unknown_snapshot(env):
    utm, *_, server = env
    _snaps(utm)
    r = await call(server, "restore_snapshot", vm="macOS 27", snapshot="zzz")
    assert r.is_error and "clean" in text(r)


async def test_screenshot_returns_image_and_frame_text(env):
    utm, *_, server = env
    utm.vms[ALLOWED][2] = "started"
    r = await call(server, "screenshot", vm="macOS 27")
    kinds = [b.type for b in r.content]
    assert kinds[0] == "image" and "text" in kinds
    assert "1568x1223" in text(r)
    assert ("resize", 1568) in utm.calls


async def test_screenshot_small_capture_not_resized(env):
    utm, *_, server = env
    utm.capture_size = (1280, 800)
    r = await call(server, "screenshot", vm="macOS 27")
    assert "1280x800" in text(r) and "resize" not in utm.names()


async def test_click_maps_to_capture_pixels(env):
    utm, *_, server = env
    async with Client(server) as c:
        await c.call_tool("screenshot", {"vm": "macOS 27"})
        await c.call_tool("click", {"vm": "macOS 27", "x": 784, "y": 611})
    assert ("click", ALLOWED, 1128, 879, "left") in utm.calls


async def test_click_without_screenshot_captures_first(env):
    utm, *_, server = env
    r = await call(server, "click", vm="macOS 27", x=784, y=611, button="right")
    assert not r.is_error
    assert "capture" in utm.names()
    assert ("click", ALLOWED, 1128, 879, "right") in utm.calls


async def test_click_uses_latest_frame_after_resolution_change(env):
    utm, *_, server = env
    async with Client(server) as c:
        await c.call_tool("screenshot", {"vm": "macOS 27"})
        utm.capture_size = (3840, 2400)
        await c.call_tool("screenshot", {"vm": "macOS 27"})
        await c.call_tool("click", {"vm": "macOS 27", "x": 784, "y": 490})
    assert ("click", ALLOWED, 1920, 1200, "left") in utm.calls


async def test_click_out_of_bounds_errors(env):
    utm, *_, server = env
    r = await call(server, "click", vm="macOS 27", x=5000, y=10)
    assert r.is_error and "0..1567" in text(r)
    assert "click" not in utm.names()


async def test_type_text_sends_literal(env):
    utm, *_, server = env
    r = await call(server, "type_text", vm="macOS 27", text='echo "hi" \\ end tell')
    assert not r.is_error
    assert ("keystroke", ALLOWED, 'echo "hi" \\ end tell') in utm.calls


async def test_type_text_rejects_non_ascii(env):
    utm, *_, server = env
    r = await call(server, "type_text", vm="macOS 27", text="café")
    assert r.is_error and "é" in text(r)
    assert "keystroke" not in utm.names()


async def test_press_keys_sends_scan_codes(env):
    utm, *_, server = env
    r = await call(server, "press_keys", vm="macOS 27", keys=["cmd+space", "return"])
    assert not r.is_error
    assert ("scan_codes", ALLOWED, [0xE05B, 0x39, 0xB9, 0xE0DB, 0x1C, 0x9C]) in utm.calls


async def test_press_keys_bad_combo(env):
    utm, *_, server = env
    r = await call(server, "press_keys", vm="macOS 27", keys="hyper+x")
    assert r.is_error and "hyper" in text(r)
    assert "scan_codes" not in utm.names()


# --- final review fixes ------------------------------------------------------

async def test_awake_released_once_guest_shuts_itself_down(env):
    utm, _, awake, server = env
    async with Client(server) as c:
        await c.call_tool("start_vm", {"vm": "macOS 27"})
        r = await c.call_tool("stop_vm", {"vm": "macOS 27"})   # request: guest shows dialog, times out
        assert r.is_error and awake.held
        utm.vms[ALLOWED][2] = "stopped"                         # user/Claude clicked Shut Down in the guest
        await c.call_tool("vm_status", {"vm": "macOS 27"})
    assert not awake.held


async def test_awake_kept_while_another_started_vm_runs(env):
    utm, allow, awake, server = env
    utm.vms["CCCC-3"] = ["third", "apple", "stopped"]
    allow.save([(ALLOWED, "macOS 27"), ("CCCC-3", "third")])
    async with Client(server) as c:
        await c.call_tool("start_vm", {"vm": "macOS 27"})
        await c.call_tool("start_vm", {"vm": "third"})
        utm.vms[ALLOWED][2] = "stopped"
        await c.call_tool("list_vms", {})
    assert awake.held


async def test_click_after_reboot_recaptures_instead_of_stale_scale(env):
    utm, *_, server = env
    utm.vms[ALLOWED][2] = "started"
    async with Client(server) as c:
        await c.call_tool("screenshot", {"vm": "macOS 27"})       # 2256x1760
        await c.call_tool("hard_reboot", {"vm": "macOS 27"})
        utm.capture_size = (3840, 2400)                            # new boot, new resolution
        await c.call_tool("click", {"vm": "macOS 27", "x": 784, "y": 490})
    assert ("click", ALLOWED, 1920, 1200, "left") in utm.calls


@pytest.mark.parametrize("tool,args", [("stop_vm", {"method": "force"}), ("start_vm", {})])
async def test_lifecycle_forgets_click_scale(env, tool, args):
    utm, *_, server = env
    utm.vms[ALLOWED][2] = "started"
    async with Client(server) as c:
        await c.call_tool("screenshot", {"vm": "macOS 27"})
        if tool == "start_vm":
            await c.call_tool("stop_vm", {"vm": "macOS 27", "method": "force"})
        await c.call_tool(tool, {"vm": "macOS 27", **args})
        n = utm.names().count("capture")
        await c.call_tool("click", {"vm": "macOS 27", "x": 1, "y": 1})
    assert utm.names().count("capture") == n + 1


async def test_hard_reboot_of_already_stopped_vm_just_starts(env):
    utm, *_, server = env
    r = await call(server, "hard_reboot", vm="macOS 27")
    assert not r.is_error, text(r)
    assert "stop" not in utm.names() and ("start", ALLOWED) in utm.calls


async def test_stop_already_stopped_vm(env):
    utm, *_, server = env
    r = await call(server, "stop_vm", vm="macOS 27", method="force")
    assert not r.is_error and "already stopped" in text(r)
    assert "stop" not in utm.names()


async def test_stop_first_on_stopped_vm_skips_stop(env):
    utm, *_, server = env
    _snaps(utm)
    r = await call(server, "restore_snapshot", vm="macOS 27", snapshot="clean", stop_first=True)
    assert not r.is_error and "stop" not in utm.names()


# --- deleting snapshots the plugin created ----------------------------------

async def test_delete_snapshot_the_plugin_created(env, tmp_path):
    utm, *_, server = env
    async with Client(server) as c:
        await c.call_tool("create_snapshot", {"vm": "macOS 27", "name": "mine"})
        r = await c.call_tool("delete_snapshot", {"vm": "macOS 27", "snapshot": "mine"})
    assert not r.is_error, text(r)
    assert ("delete_snapshot", ALLOWED, "ID-0") in utm.calls
    assert "mine" in text(r)
    record = (tmp_path / "created-snapshots.json").read_text()
    assert "ID-0" not in record


async def test_delete_refuses_snapshot_not_created_by_plugin(env):
    utm, *_, server = env
    _snaps(utm)   # S1 "clean" etc. exist but were made outside the plugin
    r = await call(server, "delete_snapshot", vm="macOS 27", snapshot="clean")
    assert r.is_error and "not created by the utm plugin" in text(r)
    assert "delete_snapshot" not in utm.names()


async def test_delete_refuses_by_id_too(env):
    utm, *_, server = env
    _snaps(utm)
    r = await call(server, "delete_snapshot", vm="macOS 27", snapshot="S1")
    assert r.is_error and "not created by the utm plugin" in text(r)
    assert "delete_snapshot" not in utm.names()


async def test_delete_record_is_per_vm(env):
    utm, allow, awake, server = env
    utm.vms["CCCC-3"] = ["third", "apple", "stopped"]
    allow.save([(ALLOWED, "macOS 27"), ("CCCC-3", "third")])
    async with Client(server) as c:
        await c.call_tool("create_snapshot", {"vm": "macOS 27", "name": "mine"})   # id ID-0 on macOS 27
        utm.snaps["CCCC-3"] = [SnapshotInfo("ID-0", "theirs", "t", 1, False, False)]
        r = await c.call_tool("delete_snapshot", {"vm": "third", "snapshot": "ID-0"})
    assert r.is_error and "not created by the utm plugin" in text(r)
    assert "delete_snapshot" not in utm.names()


async def test_delete_ambiguous_name_refused(env):
    utm, *_, server = env
    async with Client(server) as c:
        await c.call_tool("create_snapshot", {"vm": "macOS 27", "name": "dup"})
        await c.call_tool("create_snapshot", {"vm": "macOS 27", "name": "dup"})
        r = await c.call_tool("delete_snapshot", {"vm": "macOS 27", "snapshot": "dup"})
    assert r.is_error and "ID-0" in text(r) and "ID-1" in text(r)
    assert "delete_snapshot" not in utm.names()


async def test_delete_works_while_running(env):
    utm, *_, server = env
    async with Client(server) as c:
        await c.call_tool("create_snapshot", {"vm": "macOS 27", "name": "mine"})
        utm.vms[ALLOWED][2] = "started"
        r = await c.call_tool("delete_snapshot", {"vm": "macOS 27", "snapshot": "mine"})
    assert not r.is_error and "stop" not in utm.names()


async def test_create_records_actual_id(env, tmp_path):
    utm, *_, server = env
    await call(server, "create_snapshot", vm="macOS 27", name="base")
    assert '"ID-0"' in (tmp_path / "created-snapshots.json").read_text()


async def test_list_snapshots_marks_plugin_created(env):
    utm, *_, server = env
    _snaps(utm)
    async with Client(server) as c:
        await c.call_tool("create_snapshot", {"vm": "macOS 27", "name": "mine"})
        out = text(await c.call_tool("list_snapshots", {"vm": "macOS 27"}))
    mine = next(l for l in out.splitlines() if l.startswith("mine"))
    clean = next(l for l in out.splitlines() if l.startswith("clean"))
    assert mine.endswith("yes") and clean.endswith("no")
