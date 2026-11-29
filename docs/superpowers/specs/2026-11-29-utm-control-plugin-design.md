# UTM control plugin for Claude Code — design

Date: 2026-11-29
Status: draft, pending approval

## Intent

Let Claude Code drive UTM virtual machines unattended, so it can run
interactive tests of the MacFabric drivers and their user-visible UIs (for
example the iSCSI/NVMe initiator in `../iSCSI`: its Setup window, the
System Settings extension panes, mounting a LUN). The loop is: act, look,
decide, repeat — for long stretches, without a human at the keyboard.
Driver work crashes guests, so getting back to a known state (hard reset,
snapshot restore) is as important as clicking and typing.

## Goals

Claude can, on VMs the user has allowed:

- start a VM
- stop a VM (graceful by default; force and kill available)
- hard-reboot a VM
- create a snapshot
- restore a snapshot
- take a screenshot of the guest display (from the VM's own display, not the host screen)
- click at a position inside the guest
- send keystrokes inside the guest

Mouse and keyboard input must reach the guest through its virtual input
devices, indistinguishable to the guest from a real user.

## Amendment 2026-11-29: deleting the plugin's own snapshots

Requested after the first version shipped: Claude may delete snapshots, **but only
snapshots the plugin itself created**. Design: `create_snapshot` records `(vm uuid,
snapshot id, name)` in `created-snapshots.json` in the plugin data dir (beside the
allow-list, protected by the guard). A new `delete_snapshot(vm, snapshot)` tool resolves
the snapshot by exact id or name (ambiguous names refused), refuses unless the record
holds that VM+id, deletes it, and drops it from the record. Missing/corrupt record =
nothing deletable. `list_snapshots` gains a `by_plugin` column. Deletion works on a
running or stopped VM (probe #11), so there is no `stop_first`. This supersedes the
"no snapshot deletion" non-goal and call below.

## Non-goals

- Pointer movement without a click, drag, and scroll. UTM only offers
  click-at-(x, y); the user judged that equivalent to a touchpad tap and
  enough for this work.
- Deleting snapshots (not requested; protecting known-good baselines matters
  more than tidiness — the user cleans up in UTM).
- Suspend/resume, USB, guest-agent file transfer or exec, IP queries.
- Non-macOS guests or the QEMU backend as a target. Nothing should break on
  QEMU, but it is not tested.
- Selecting VMs in non-interactive (`claude -p`) sessions.

## Anti-goals (failure even if it "works")

- Claude can create, clone, import, reconfigure or delete a VM — by any
  route, including the shell.
- Claude can act on a VM the user has not allowed, or change the allow-list
  itself.
- Input reaches the host (e.g. synthesized host CGEvents aimed at the UTM
  window). Everything goes to the guest's virtual devices.
- Clicks land somewhere other than where Claude saw the target in the
  screenshot.

## Environment and constraints (verified on this Mac)

- UTM 5.0.9 at `/Applications/UTM.app`; CLI at
  `/Applications/UTM.app/Contents/MacOS/utmctl`.
- All four existing VMs (`macOS`, `macOS 26`, `macOS 27`, `macOS GH runner`)
  use the **Apple** backend (Virtualization.framework).
- UTM's AppleScript dictionary (`sdef /Applications/UTM.app`) provides
  everything needed:
  - `capture screen <vm> to <file>` → PNG of the primary display. On the
    Apple backend the VM's window must be open. Measured: ~0.2 s,
    2256×1760 for `macOS 26`.
  - `input mouse click <vm> at {x, y} [to monitor] [with mouse button left|right|middle]`.
    On the Apple backend coordinates are in the pixels of the capture-screen
    image, first monitor only.
  - `input keystroke <vm> text "<ascii>" [with modifiers {shift, control, option, command, caps lock, escape}]`.
  - `input scan code <vm> codes {…}` — PC AT set-1 scan codes, translated to
    Mac keys on the Apple backend.
  - `create snapshot <vm> [named …]`, `restore <snapshot>`, `snapshots of <vm>`
    with `id`, `name`, `creation date`, `size`, `includes running state`,
    `data missing`.
  - `start <vm>`, `stop <vm> [by force|kill|request]`, `status of <vm>`
    (`stopped`, `starting`, `started`, `pausing`, `paused`, `resuming`, `stopping`).
- `utmctl` mirrors the lifecycle and snapshot commands (`start`, `stop
  --force|--kill|--request`, `snapshot list --json|create|restore`).
- The UTM container (`~/Library/Containers/com.utmapp.UTM`) is TCC-protected
  from this shell, so VM bundles cannot be read or edited directly anyway.
- Python 3.15 and `uv` are available via Homebrew.
- Claude Code plugin facts (code.claude.com docs): plugin manifest at
  `.claude-plugin/plugin.json`; MCP servers in `.mcp.json` at the plugin
  root; hooks in `hooks/hooks.json`; skills in `skills/<name>/SKILL.md`,
  invoked as `/<plugin>:<name>`; `disable-model-invocation: true` makes a
  skill user-only; `${CLAUDE_PLUGIN_ROOT}` (install dir, changes on update)
  and `${CLAUDE_PLUGIN_DATA}` (persistent per-plugin dir) are available; plugin
  MCP tools are named `mcp__plugin_<plugin>_<server>__<tool>`; MCP
  elicitation (server-driven form dialogs) is supported in interactive
  sessions and cancelled in `claude -p`.

## Approaches considered

- **A. MCP server + PreToolUse guard hook (chosen).** A small stdio MCP
  server exposes only the permitted actions as tools; screenshots return as
  inline images; a guard hook blocks every other route to UTM. Chosen
  because test loops are long screenshot→click chains (one tool call per
  step, image inline) and because the "must not" rules get two layers: the
  tools can't do it, and the shell route is closed.
- **B. Skill + wrapper script + guard hook.** Simplest, but every step is a
  Bash call (permission prompts or an allow-list), screenshots need an
  extra Read, and the restriction rests on the hook alone.
- **C. Like A, in Swift via ScriptingBridge.** Matches the user's other
  projects and avoids `osascript` overhead, but adds a build step and code
  for little gain. Dropped.

## Design

### Repository layout

`cc-utm` becomes a single-plugin marketplace:

```
cc-utm/
  .claude-plugin/marketplace.json      # marketplace "cc-utm", one plugin "utm"
  plugins/utm/
    .claude-plugin/plugin.json
    .mcp.json                          # server "utm", run via uv
    server/utm_mcp.py                  # MCP server (uv inline-script deps)
    hooks/hooks.json
    hooks/guard.py                     # PreToolUse guard
    skills/vms/SKILL.md                # /utm:vms — user-only allow-list picker
    skills/testing/SKILL.md            # how to drive a test loop well (model-invocable)
  tests/                               # pytest: guard, key mapping, scaling, allow-list
  docs/superpowers/specs/…
```

Install: `/plugin marketplace add ~/src/MacFabric/cc-utm`, then
`/plugin install utm@cc-utm`.

### MCP server

Python, run as `uv run --script server/utm_mcp.py` with dependencies
declared inline (official `mcp` SDK; Pillow for resizing). It talks to UTM
by running `osascript` (AppleScript) for input, capture and snapshots, and
`utmctl` where its output is easier to parse (`snapshot list --json`,
`list`). VMs are referred to by name or UUID; the server resolves to UUID
and always addresses UTM by UUID (`virtual machine id "…"`).

Every tool except `list_vms` and `manage_allowlist` first checks the
resolved UUID against the allow-list and fails with "VM '<name>' is not
allowed; ask the user to run /utm:vms" otherwise.

Tools:

| Tool | Behaviour |
|---|---|
| `list_vms` | All UTM VMs: name, UUID, backend, status, allowed yes/no. |
| `vm_status(vm)` | Status string. |
| `start_vm(vm, wait=true)` | Start (never hidden — screenshots need the window). With `wait`, poll until `started` (timeout ~60 s). |
| `stop_vm(vm, method="request"\|"force"\|"kill", wait=true)` | Stop; with `wait`, poll until `stopped`. `request` may be ignored by the guest — report that on timeout rather than escalating silently. |
| `hard_reboot(vm)` | Force-stop, wait for `stopped`, start, wait for `started`. |
| `list_snapshots(vm)` | id, name, created, size, includes running state, data missing. |
| `create_snapshot(vm, name)` | Create; return id/name actually used (UTM may append a number) and whether running state was included. |
| `restore_snapshot(vm, snapshot, stop_first=false)` | Refuse if the VM is running unless `stop_first=true`, in which case force-stop and wait first. Snapshot by name or id. Does not auto-start; report whether the next start resumes or boots. |
| `screenshot(vm)` | Capture to a temp PNG, downscale so the long edge ≤ 1568 px, return as MCP image content plus the scale factor and the scaled dimensions in text. |
| `click(vm, x, y, button="left")` | `x, y` are in the coordinates of the most recent screenshot of that VM; the server maps back to capture pixels using the scale it recorded. Reject out-of-bounds coordinates. If no screenshot has been taken yet, take one silently to learn the size. |
| `type_text(vm, text)` | ASCII only (reject otherwise, naming the bad characters). Sent via `input keystroke`. |
| `press_keys(vm, keys)` | One combination like `cmd+space`, `shift+tab`, `return`, `f5`, or a list of them in sequence. Named keys and modifiers map to set-1 scan codes (make codes in order, break codes in reverse); single printable characters with modifiers may use `input keystroke … with modifiers`. |
| `manage_allowlist()` | Opens the selection dialog (below). Callable by Claude, but only the user's answer changes anything. |

Coordinate scaling is the critical correctness point: Claude sees the
downscaled image, so the server owns the mapping and keeps the per-VM scale
from the last screenshot. If the guest resolution changes between
screenshot and click, the click is wrong — the testing skill tells Claude
to re-screenshot after anything that could change resolution.

### Allow-list

- Stored at `${CLAUDE_PLUGIN_DATA}/allowlist.json` (passed to the server via
  the `.mcp.json` env), as `{"allowed": [{"uuid": …, "name": …}]}`; the
  name is informational, the UUID is authoritative. Missing file = nothing
  allowed.
- `/utm:vms` (`skills/vms/SKILL.md`, `disable-model-invocation: true`)
  instructs Claude to call `manage_allowlist` and report the result.
- `manage_allowlist` sends an MCP elicitation form: one boolean per VM,
  labelled with name and status, defaulting to its current allowed state.
  If Claude Code renders multi-select enums, a single multi-select is nicer —
  try it, fall back to booleans. Accept → write the file; decline/cancel →
  unchanged. The tool result returns only a summary.
- In `claude -p` the elicitation is cancelled; the tool says so and leaves
  the list unchanged.

### Guard hook

`hooks/guard.py` on PreToolUse, matcher `Bash|Write|Edit|MultiEdit|NotebookEdit`,
denying (with `permissionDecision: "deny"` and a reason naming the utm tools)
when:

- a Bash command invokes `utmctl` (by name or path), or scripts UTM:
  `osascript`/`swift`/`python`/JXA text containing `application "UTM"`,
  `Application("UTM")`, `com.utmapp.UTM`, or `UTM.app`;
- a Bash command or file write/edit targets the allow-list file, the plugin
  data dir, or `com.utmapp.UTM` / `*.utm` bundle paths.

Also denied: `open` of `utm://` URLs, System Events (UI) scripting that
targets the UTM process, and `defaults`/`plutil` touching `com.utmapp.UTM`.

It is a guardrail against mistakes and casual workarounds, not a sandbox: a
determined, obfuscated shell command, or another plugin's MCP tool, could
evade it. That limitation is accepted (the user framed the guard as
defense in depth behind a tool surface that cannot do forbidden things) and
is stated in the README. No OS-level sandbox profile.

### Host state and permissions

- Assumed: during runs the host is logged in, unlocked, and the VM window is
  open. Whether capture and input keep working with the host display asleep
  or locked is probed during implementation and documented; not a goal.
- While any allowed VM it started is running, the server holds a
  `caffeinate -i` (idle-sleep) assertion and releases it on stop/exit.
- The first `osascript` call to UTM triggers macOS's Automation prompt for
  the app that runs Claude Code. The server detects the "not authorized"
  error (-1743) and returns a message telling the user what to approve in
  System Settings → Privacy & Security → Automation.

### Live verification before building on it

Verified live so far: `capture screen` only. The first implementation step
is a probe, on the user-designated test VM **`macOS 27`** (UUID
`F1864746-5089-4518-B5CE-E1AF819E726C`; may be started, force-stopped,
snapshotted, restored and driven freely; never touch `macOS`, `macOS 26` or
`macOS GH runner` during development), of: `create
snapshot` / `restore` (running and stopped; does running state get
included on the Apple backend?), `input mouse click` coordinate mapping
against capture pixels, `input keystroke` with modifiers, and `input scan
code` for named keys. The sdef says a running VM is snapshotted with its
running state only on QEMU, so on the Apple backend snapshots are expected
to be disk-only: restore then means "boot from that disk state". If
snapshots fail outright on the Apple backend, stop and bring it back to the
user before continuing — no workaround is in scope (clone is forbidden).

The probe and the integration tests run against the designated test VM
directly (before the plugin and its guard are installed); unit tests
(guard matching, key mapping, scaling, allow-list I/O) need no VM.

### Testing skill

`skills/testing/SKILL.md` (model-invocable) gives Claude the operating
habits: screenshot before every click and after every action that changes
the screen; wait/retry for UI to settle rather than assuming; take a
snapshot before risky driver operations and restore on a hang or panic;
prefer keyboard shortcuts where reliable; re-screenshot after resolution
changes; report what was seen, with the final screenshot, when a test step
fails.

## Decided by the user

- Plugin, approach A.
- Mouse = click at (x, y) only; no move/drag/scroll.
- Per-VM allow-list, selected by the user from inside Claude Code.
- Development/test VM: `macOS 27` only.
- Snapshots on the Apple backend being disk-only (restore = boot from that
  disk state) is acceptable unless the probe shows otherwise.

## Calls made by Claude (correctable)

- Python + `uv` inline-script server rather than Swift.
- Screenshots downscaled to ≤ 1568 px long edge with server-side click
  mapping.
- No snapshot deletion tool.
- VMs never started hidden.
- `restore_snapshot` refuses on a running VM without `stop_first=true`.
- Guard blocks all direct `utmctl`/UTM scripting from the shell, not only
  destructive verbs.
- Allow-list keyed by UUID; empty by default.
- Server holds a `caffeinate -i` assertion while a VM it started runs.
- Guard also covers `utm://` URLs, System Events scripting of UTM, and
  `defaults`/`plutil` on UTM's prefs; no OS-level sandbox.
- Host assumed logged in and unlocked during runs.

## Left to the builder

- Exact scan-code table and key-name vocabulary.
- Polling intervals and timeouts.
- Tool error message wording.
- Whether `utmctl` or AppleScript is used for each lifecycle call, provided
  behaviour matches the table.
