"""The utm MCP server: the only actions Claude gets, and the policy around them."""


import functools
import tempfile
import time
from pathlib import Path
from typing import Annotated, Callable, Literal

from mcp.server.mcpserver import (
    CancelledElicitation,
    Context,
    Elicit,
    ElicitationResult,
    Image,
    MCPServer,
    Resolve,
)
from pydantic import BaseModel, Field, create_model
from mcp.server.mcpserver.exceptions import ToolError

from .allowlist import AllowList
from .backend import UTM, Awake, SnapshotInfo, UTMError, VMInfo
from .keys import check_ascii, combos_to_codes
from .provenance import CreatedSnapshots
from .scaling import Frame, fit, to_capture

START_TIMEOUT = 90
STOP_TIMEOUT = 60
FORCE_TIMEOUT = 30
POLL = 1.0

INSTRUCTIONS = """Controls UTM virtual machines the user has allowed (/utm:vms).
Screenshot before clicking; click coordinates are in the latest screenshot's pixels.
Snapshots on Apple-backend VMs need the VM stopped and hold disk state only."""


ELICIT_MESSAGE = (
    "Choose the UTM VMs Claude may control. Unticked VMs cannot be started, stopped, "
    "snapshotted, viewed or typed into."
)
NO_DIALOG = (
    "Allow-list unchanged: this session cannot show the selection dialog. "
    "Run /utm:vms in an interactive Claude Code session."
)
# Claude Code cancels dialogs it cannot show (e.g. `claude -p`); a user dismissing it also cancels.
NO_DIALOG_OR_CANCEL = (
    "Allow-list unchanged (dialog cancelled). If no dialog appeared, run /utm:vms in an "
    "interactive Claude Code session."
)


def _field(uuid: str) -> str:
    """Dialog field name for a VM; keyed by UUID so answers map back even if the VM list shifts."""
    return "vm_" + uuid.replace("-", "").lower()


def _can_show_dialog(ctx: Context) -> bool:
    caps = ctx.client_capabilities
    e = caps.elicitation if caps is not None else None
    return e is not None and (e.form is not None or e.url is None)


class PolicyError(ToolError):
    pass


def _errors_as_tool_errors(fn):
    """The SDK hides messages of unexpected exceptions; ours are meant for Claude to read."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except (UTMError, ValueError) as e:
            raise ToolError(str(e)) from e

    return wrapper


def build_server(
    utm: UTM,
    allow: AllowList,
    awake: Awake,
    sleep: Callable[[float], None] = time.sleep,
    tmpdir: Path | None = None,
    created: CreatedSnapshots | None = None,
) -> MCPServer:
    server = MCPServer("utm", instructions=INSTRUCTIONS)
    # Snapshots this plugin made; the only ones delete_snapshot may remove. Kept beside the allow-list.
    created = created or CreatedSnapshots(allow.path.parent / "created-snapshots.json")
    workdir = Path(tmpdir) if tmpdir else Path(tempfile.mkdtemp(prefix="utm-mcp-"))
    frames: dict[str, Frame] = {}
    ours: set[str] = set()  # VMs this server started, for the keep-awake assertion

    # --- helpers --------------------------------------------------------
    def note_statuses(vms: list[VMInfo]) -> None:
        for v in vms:
            if v.status == "stopped" and v.uuid in ours:
                ours.discard(v.uuid)
                frames.pop(v.uuid, None)
        release_if_idle()

    def resolve(ref: str) -> VMInfo:
        vms = utm.list_vms()
        note_statuses(vms)
        hit = [v for v in vms if v.uuid.upper() == ref.strip().upper()]
        if not hit:
            hit = [v for v in vms if v.name == ref]
        if len(hit) == 1:
            return hit[0]
        if not hit:
            names = ", ".join(f"'{v.name}'" for v in vms) or "none"
            raise PolicyError(f"No UTM VM named or with id '{ref}'. VMs: {names}.")
        listing = ", ".join(f"{v.name} ({v.uuid})" for v in hit)
        raise PolicyError(f"More than one VM is named '{ref}': {listing}. Use the UUID.")

    def vm_for(ref: str) -> VMInfo:
        vm = resolve(ref)
        if not allow.is_allowed(vm.uuid):
            raise PolicyError(f"VM '{vm.name}' is not allowed; ask the user to run /utm:vms")
        return vm

    def wait_for(uuid: str, want: str, timeout: float) -> str:
        status = utm.status(uuid)
        waited = 0.0
        while status != want and waited < timeout:
            sleep(POLL)
            waited += POLL
            status = utm.status(uuid)
        return status

    def release_if_idle() -> None:
        if not ours:
            awake.release()

    def force_stop(vm: VMInfo) -> None:
        frames.pop(vm.uuid, None)
        if utm.status(vm.uuid) != "stopped":
            utm.stop(vm.uuid, "force")
        status = wait_for(vm.uuid, "stopped", FORCE_TIMEOUT)
        if status != "stopped":
            raise PolicyError(f"'{vm.name}' is still {status} {FORCE_TIMEOUT} s after a force stop.")
        ours.discard(vm.uuid)
        release_if_idle()

    def start(vm: VMInfo) -> str:
        frames.pop(vm.uuid, None)
        utm.start(vm.uuid)
        ours.add(vm.uuid)
        awake.hold()
        return wait_for(vm.uuid, "started", START_TIMEOUT)

    def need_stopped(vm: VMInfo, stop_first: bool, what: str) -> None:
        status = utm.status(vm.uuid)
        if status == "stopped":
            return
        if not stop_first:
            raise PolicyError(
                f"'{vm.name}' is {status}; {what} needs it stopped (Apple-backend VMs cannot snapshot "
                "while running). Call again with stop_first=true to force-stop it first, "
                "or stop it yourself with stop_vm."
            )
        force_stop(vm)

    def find_snapshot(vm: VMInfo, ref: str) -> SnapshotInfo:
        snaps = utm.list_snapshots(vm.uuid)
        hit = [s for s in snaps if s.id.upper() == ref.strip().upper()] or [s for s in snaps if s.name == ref]
        if len(hit) == 1:
            return hit[0]
        if not hit:
            names = ", ".join(f"'{s.name}'" for s in snaps) or "none"
            raise PolicyError(f"'{vm.name}' has no snapshot named or with id '{ref}'. Snapshots: {names}.")
        listing = ", ".join(f"{s.name} ({s.id})" for s in hit)
        raise PolicyError(f"More than one snapshot is named '{ref}': {listing}. Use the id.")

    def capture(vm: VMInfo) -> tuple[bytes, Frame]:
        raw = workdir / f"{vm.uuid}.png"
        utm.capture(vm.uuid, raw)
        frame = fit(*utm.image_size(raw))
        shown = raw
        if frame.scale < 1.0:
            shown = workdir / f"{vm.uuid}-shown.png"
            utm.resize(raw, shown, max(frame.shown_w, frame.shown_h))
        frames[vm.uuid] = frame
        return shown.read_bytes(), frame

    # --- tools ----------------------------------------------------------
    @server.tool()
    @_errors_as_tool_errors
    def list_vms() -> str:
        """List all UTM VMs with status and whether the user has allowed Claude to control them."""
        vms = utm.list_vms()
        note_statuses(vms)
        rows = [f"{v.name}\t{v.uuid}\t{v.backend}\t{v.status}\t{'yes' if allow.is_allowed(v.uuid) else 'no'}"
                for v in vms]
        return "name\tuuid\tbackend\tstatus\tallowed\n" + "\n".join(rows)

    @server.tool()
    @_errors_as_tool_errors
    def vm_status(vm: str) -> str:
        """Status of a VM (stopped, starting, started, pausing, paused, resuming, stopping). `vm` is a name or UUID."""
        v = vm_for(vm)
        return f"'{v.name}' is {utm.status(v.uuid)}."

    @server.tool()
    @_errors_as_tool_errors
    def start_vm(vm: str, wait: bool = True) -> str:
        """Start (or resume) a VM with its window shown. With wait, return once it reports started (the guest desktop may need ~45 s more)."""
        v = vm_for(vm)
        if utm.status(v.uuid) == "started":
            ours.add(v.uuid)
            awake.hold()
            return f"'{v.name}' is already started."
        if not wait:
            frames.pop(v.uuid, None)
            utm.start(v.uuid)
            ours.add(v.uuid)
            awake.hold()
            return f"Start requested for '{v.name}'."
        status = start(v)
        if status != "started":
            raise PolicyError(f"'{v.name}' is still {status} {START_TIMEOUT} s after start.")
        return f"'{v.name}' started. Take a screenshot to see when the guest is ready."

    @server.tool()
    @_errors_as_tool_errors
    def stop_vm(vm: str, method: Literal["request", "force", "kill"] = "request", wait: bool = True) -> str:
        """Stop a VM. request = ask the guest to shut down (a macOS desktop shows its shutdown dialog); force = power off; kill = terminate the VM process."""
        v = vm_for(vm)
        if utm.status(v.uuid) == "stopped":
            ours.discard(v.uuid)
            release_if_idle()
            return f"'{v.name}' is already stopped."
        frames.pop(v.uuid, None)
        utm.stop(v.uuid, method)
        if not wait:
            return f"Stop ({method}) requested for '{v.name}'."
        status = wait_for(v.uuid, "stopped", STOP_TIMEOUT if method == "request" else FORCE_TIMEOUT)
        if status != "stopped":
            if method == "request":
                raise PolicyError(
                    f"Shutdown was requested but '{v.name}' is still {status} after {STOP_TIMEOUT} s. "
                    "A macOS desktop guest usually shows its shutdown dialog: take a screenshot and "
                    "click Shut Down, or call stop_vm with method='force'."
                )
            raise PolicyError(f"'{v.name}' is still {status} after a {method} stop.")
        ours.discard(v.uuid)
        release_if_idle()
        return f"'{v.name}' stopped ({method})."

    @server.tool()
    @_errors_as_tool_errors
    def hard_reboot(vm: str) -> str:
        """Power the VM off (force) and start it again. Use when the guest hangs or stops responding to input."""
        v = vm_for(vm)
        force_stop(v)
        status = start(v)
        if status != "started":
            raise PolicyError(f"'{v.name}' was powered off but is still {status} {START_TIMEOUT} s after start.")
        return f"'{v.name}' hard-rebooted. Take a screenshot to see when the guest is ready."

    @server.tool()
    @_errors_as_tool_errors
    def list_snapshots(vm: str) -> str:
        """List a VM's snapshots, newest first."""
        v = vm_for(vm)
        snaps = utm.list_snapshots(v.uuid)
        if not snaps:
            return f"'{v.name}' has no snapshots."
        rows = [
            f"{s.name}\t{s.id}\t{s.created}\t{s.size}\t"
            f"{'running+disk' if s.includes_running_state else 'disk'}{' (DATA MISSING)' if s.data_missing else ''}\t"
            f"{'yes' if created.contains(v.uuid, s.id) else 'no'}"
            for s in snaps
        ]
        return "name\tid\tcreated\tbytes\tholds\tby_plugin\n" + "\n".join(rows)

    @server.tool()
    @_errors_as_tool_errors
    def create_snapshot(vm: str, name: str, stop_first: bool = False) -> str:
        """Save the VM's current state as a new snapshot. Apple-backend VMs must be stopped; stop_first=true force-stops a running VM first."""
        v = vm_for(vm)
        need_stopped(v, stop_first, "creating a snapshot")
        s = utm.create_snapshot(v.uuid, name)
        created.add(v.uuid, s.id, s.name)
        holds = "running state and disks" if s.includes_running_state else "disks only"
        return f"Created snapshot '{s.name}' (id {s.id}) of '{v.name}', holding {holds}."

    @server.tool()
    @_errors_as_tool_errors
    def restore_snapshot(vm: str, snapshot: str, stop_first: bool = False) -> str:
        """Replace the VM's current state with a snapshot (by name or id). Discards unsaved guest state. The VM must be stopped; stop_first=true force-stops it first. Does not start the VM."""
        v = vm_for(vm)
        s = find_snapshot(v, snapshot)
        need_stopped(v, stop_first, "restoring a snapshot")
        frames.pop(v.uuid, None)
        utm.restore_snapshot(v.uuid, s.id)
        nxt = "resume where the snapshot was taken" if s.includes_running_state else "boot from that disk state"
        return f"Restored '{s.name}' on '{v.name}'. It is stopped; start_vm will {nxt}."

    @server.tool()
    @_errors_as_tool_errors
    def delete_snapshot(vm: str, snapshot: str) -> str:
        """Delete a snapshot (by name or id) that this plugin created with create_snapshot. Snapshots made any other way are refused. Works whether the VM is running or stopped."""
        v = vm_for(vm)
        s = find_snapshot(v, snapshot)
        if not created.contains(v.uuid, s.id):
            raise PolicyError(
                f"Snapshot '{s.name}' ({s.id}) on '{v.name}' was not created by the utm plugin, so it "
                "cannot be deleted here. Only snapshots made with create_snapshot can be; ask the user "
                "to delete this one in UTM if needed."
            )
        utm.delete_snapshot(v.uuid, s.id)
        created.remove(v.uuid, s.id)
        return f"Deleted snapshot '{s.name}' (id {s.id}) of '{v.name}'."

    @server.tool()
    @_errors_as_tool_errors
    def screenshot(vm: str) -> list:
        """Capture the VM's display. Click coordinates refer to the returned image."""
        v = vm_for(vm)
        data, f = capture(v)
        return [
            Image(data=data, format="png"),
            f"{f.shown_w}x{f.shown_h} (scale {f.scale:.3f} of capture {f.capture_w}x{f.capture_h}). "
            "Click coordinates use this image.",
        ]

    @server.tool()
    @_errors_as_tool_errors
    def click(vm: str, x: int, y: int, button: Literal["left", "right", "middle"] = "left") -> str:
        """Click at (x, y) in the coordinates of the latest screenshot of this VM."""
        v = vm_for(vm)
        frame = frames.get(v.uuid) or capture(v)[1]
        cx, cy = to_capture(frame, x, y)
        utm.click(v.uuid, cx, cy, button)
        return f"Clicked {button} at ({x}, {y})."

    @server.tool()
    @_errors_as_tool_errors
    def type_text(vm: str, text: str) -> str:
        """Type ASCII text into the VM as keystrokes (\\n and \\t allowed)."""
        v = vm_for(vm)
        check_ascii(text)
        utm.keystroke(v.uuid, text)
        return f"Typed {len(text)} characters."

    @server.tool()
    @_errors_as_tool_errors
    def press_keys(vm: str, keys: str | list[str]) -> str:
        """Press a key combination like 'cmd+space', 'shift+tab', 'return', 'f5', or a list of them in order. Modifiers: shift, ctrl, alt/option, cmd."""
        v = vm_for(vm)
        codes = combos_to_codes(keys)
        utm.scan_codes(v.uuid, codes)
        return f"Pressed {keys if isinstance(keys, str) else ', '.join(keys)}."

    # The dialog is asked through the SDK's resolver mechanism: protocol >= 2026-07-28 has no
    # mid-call server->client requests, so the question is declared and the SDK delivers the answer.
    def ask_user(ctx: Context) -> Elicit[BaseModel] | CancelledElicitation:
        if not _can_show_dialog(ctx):
            return CancelledElicitation()
        fields = {
            _field(v.uuid): (bool, Field(default=allow.is_allowed(v.uuid), title=v.name, description=f"{v.status} · {v.uuid}"))
            for v in utm.list_vms()
        }
        return Elicit(ELICIT_MESSAGE, create_model("AllowedVMs", **fields))

    @server.tool()
    async def manage_allowlist(
        ctx: Context,
        choice: Annotated[ElicitationResult[BaseModel], Resolve(ask_user)],
    ) -> str:
        """Show the user a dialog to choose which UTM VMs Claude may control. Only the user's answer changes the allow-list."""
        if not _can_show_dialog(ctx):
            return NO_DIALOG
        if choice.action == "decline":
            return "Allow-list unchanged."
        # The SDK wraps any non-marker resolver value as "accept"; only the dialog's own form counts.
        if choice.action != "accept" or type(choice.data).__name__ != "AllowedVMs":
            return NO_DIALOG_OR_CANCEL
        answers = choice.data.model_dump()
        ticked = [v for v in utm.list_vms() if answers.get(_field(v.uuid)) is True]
        allow.save([(v.uuid, v.name) for v in ticked])
        return "Allowed: " + (", ".join(v.name for v in ticked) or "none")

    return server
