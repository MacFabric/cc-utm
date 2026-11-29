# utm — UTM VM control for Claude Code

Lets Claude Code drive [UTM](https://mac.getutm.app) virtual machines for unattended
interactive testing: start, stop, hard-reboot, snapshot and restore, screenshot, click
and type — **only on VMs you allow**. It cannot create, clone, reconfigure or delete VMs,
and it can delete only snapshots it created itself.

Built for UTM 5.0.9 with Apple-backend (Virtualization.framework) macOS guests.

## Install

```
/plugin marketplace add MacFabric/cc-utm
/plugin install utm@cc-utm
```

To work from a local clone instead, use `/plugin marketplace add <path-to-clone>`.

Restart Claude Code, then run **`/utm:vms`** and tick the VMs Claude may control. The
list starts empty, so nothing is controllable until you do. Re-run `/utm:vms` any time;
changes apply immediately. Only you can change it: the dialog's answer goes straight to
the plugin's server, and `/utm:vms` cannot be run by Claude on its own.

The first UTM action triggers macOS's Automation prompt ("… wants to control UTM").
Approve it, or enable UTM under the app running Claude Code in System Settings →
Privacy & Security → Automation.

Requires [`uv`](https://docs.astral.sh/uv/) on `PATH` (the server's Python dependencies
are resolved by `uv` on first run) and `python3` for the guard hook.

## Tools

| Tool | What it does |
|---|---|
| `list_vms` | All VMs with status and whether they are allowed |
| `vm_status` | Status of one VM |
| `start_vm` | Start (window shown) and wait until started |
| `stop_vm` | `request` (guest shutdown dialog), `force` (power off), `kill` |
| `hard_reboot` | Force off, then start |
| `list_snapshots` / `create_snapshot` / `restore_snapshot` | Snapshots; VM must be stopped, or pass `stop_first=true` |
| `delete_snapshot` | Delete a snapshot **this plugin created** (any state); others are refused |
| `screenshot` | Guest display, scaled to ≤ 1568 px; click coordinates refer to it |
| `click` | Left/right/middle click at a point in the latest screenshot |
| `type_text` | ASCII text as keystrokes |
| `press_keys` | Key combos such as `cmd+space`, `shift+tab`, `return`, `f5` |
| `manage_allowlist` | Opens the selection dialog (what `/utm:vms` uses) |

VMs can be named or given by UUID. The bundled `testing` skill teaches Claude the
screenshot → act → screenshot loop and the snapshot habits below.

## Limits (Apple backend)

- **The VM window must be open** for screenshots and input; VMs are never started hidden.
- **Mouse:** click at a point only — no hover, drag or scroll (UTM offers nothing else).
  Clicks and keys reach the guest through its virtual input devices, like real input.
- **Snapshots need the VM stopped and hold disk state only:** restore + start is a fresh
  boot from that disk, not a resume.
- **`stop_vm(method="request")`** on a macOS desktop only shows the guest's shutdown dialog.
- The host must stay logged in and unlocked during runs; the server keeps it from
  idle-sleeping while a VM it started is running. Behaviour with the host display asleep
  has not been tested.
- `type_text` is ASCII-only.
- The allow-list dialog needs an interactive session; in `claude -p` it reports that it
  could not ask and leaves the list unchanged.

## The guard is a guardrail, not a sandbox

A `PreToolUse` hook blocks shell commands that run `utmctl` or script UTM (AppleScript,
JXA, System Events, `utm://` URLs, UTM's preferences), and any shell command or file
write touching the allow-list, the created-snapshots record or `.utm` bundles, so Claude cannot get around the tools
or the allow-list by accident or casually. It works by matching command text: a
determined, obfuscated command — or another plugin's tool — could evade it.

## Files

- Allow-list: `~/.claude/plugins/data/<plugin id>/allowlist.json`
  (`{"allowed": [{"uuid": …, "name": …}]}`; UUID is what counts).
- Snapshots the plugin created: `created-snapshots.json` in the same folder
  (`{"snapshots": [{"vm": …, "id": …, "name": …}]}`). `delete_snapshot` only removes
  snapshots listed here; `list_snapshots` shows them as `by_plugin yes`. Snapshots you
  make in UTM are never on it. Deleting this file makes the plugin's own snapshots
  undeletable by Claude (you can still delete them in UTM).
- Server: `plugins/utm/server/utm_mcp.py` (stdio MCP server, run with `uv run --script`).
- Guard: `plugins/utm/hooks/guard.py`.
- Design notes: `docs/` (spec, implementation plan, and probe findings about UTM's
  Apple backend).

## Development

From the repository root: `uv sync`, then `uv run pytest`.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
