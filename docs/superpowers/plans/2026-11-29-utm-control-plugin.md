# UTM Control Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Claude Code plugin (`utm`, in a one-plugin marketplace `cc-utm`) that lets Claude start/stop/hard-reboot, snapshot/restore, screenshot, click and type in user-allowed UTM VMs, and cannot create, reconfigure or delete VMs.

**Architecture:** A stdio MCP server (Python, `uv run --script`) exposes only the permitted actions; it talks to UTM through `osascript` (scripts fed on stdin, every value passed as `argv`, never interpolated) and `utmctl`, behind one injectable command runner so everything but the live probe is unit-testable. A user-only `/utm:vms` skill drives an MCP elicitation dialog that writes the allow-list. A PreToolUse hook closes the shell route to UTM.

**Tech Stack:** Python ≥ 3.12, `mcp` 2.x (`from mcp.server.mcpserver import MCPServer, Context, Image`), pydantic (via mcp), macOS `sips`, `caffeinate`, `osascript`, UTM 5.0.9 `utmctl`; pytest + anyio for tests.

**Spec:** `docs/superpowers/specs/2026-11-29-utm-control-plugin-design.md`

## Global Constraints

- Live testing only on VM `macOS 27` (UUID `F1864746-5089-4518-B5CE-E1AF819E726C`). Never start, stop, snapshot, restore, capture or send input to `macOS`, `macOS 26` or `macOS GH runner`.
- UTM is addressed by UUID only: `virtual machine id "<uuid>"`. VM and snapshot references from tools are resolved to UUID/id first.
- No tool, code path or test fixture may create, clone, import, export, duplicate, reconfigure (`update configuration`) or delete a VM, or delete a snapshot.
- VMs are never started hidden (no `--hide`, no hidden-window option).
- Screenshot long edge ≤ 1568 px; click coordinates are in the last screenshot's coordinate space for that VM.
- `mcp>=2.3,<3`. FastMCP no longer exists; use `mcp.server.mcpserver.MCPServer`.
- Allow-list file: `${CLAUDE_PLUGIN_DATA}/allowlist.json`, shape `{"allowed": [{"uuid": "...", "name": "..."}]}`; UUID authoritative; missing file = nothing allowed.
- Not-allowed error text: `VM '<name>' is not allowed; ask the user to run /utm:vms`.
- The guard hook is a guardrail, not a sandbox (stated in README).

## Review Focus

1. **Text with quotes, backslashes or AppleScript syntax** in `type_text`, VM names or snapshot names must be sent literally, never executed as script — covered by argv-passing tests in Task 4.
2. **Click before any screenshot, or after the guest resolution changed** — click with no prior screenshot takes one silently to learn the scale (Task 6); out-of-bounds coordinates are rejected with the valid range (Task 6).
3. **Ambiguous references** — two VMs (or snapshots) with the same name must produce an error listing the UUIDs/ids, never act on the first match (Task 6).
4. **UTM not authorized for Automation (-1743) or UTM not running** — a clear, actionable message, not a raw osascript traceback (Task 4).
5. **Guard false positives** — mentioning `utmctl` or "UTM" as an argument (`git commit -m "...utmctl..."`, `grep utmctl docs/`) must be allowed; only invoking it is denied (Task 8).

---

## File Structure

```
cc-utm/
  .gitignore
  pyproject.toml                         # dev-only: pytest config + deps
  .claude-plugin/marketplace.json        # Task 9
  docs/probe-findings.md                 # Task 1
  plugins/utm/
    .claude-plugin/plugin.json           # Task 9
    .mcp.json                            # Task 9
    README.md                            # Task 9
    server/utm_mcp.py                    # uv inline-script entry point (Task 6)
    server/utm/__init__.py
    server/utm/keys.py                   # key-combo → scan codes (Task 2)
    server/utm/scaling.py                # screenshot scale + coord mapping (Task 3)
    server/utm/allowlist.py              # allow-list I/O (Task 5)
    server/utm/backend.py                # osascript/utmctl/sips/caffeinate wrapper (Task 4)
    server/utm/app.py                    # build_server(): tools, policy (Tasks 6–7)
    hooks/hooks.json                     # Task 8
    hooks/guard.py                       # Task 8
    skills/vms/SKILL.md                  # Task 7
    skills/testing/SKILL.md              # Task 9
  tests/
    test_keys.py test_scaling.py test_allowlist.py test_backend.py
    test_app.py test_allowlist_tool.py test_guard.py
```

---

### Task 1: Repository skeleton and live probe of UTM on the Apple backend

Settles the facts later tasks depend on. Run the probe commands directly (plugin not installed yet, so no guard).

**Files:**
- Create: `.gitignore` (`.venv/`, `__pycache__/`, `.pytest_cache/`), `pyproject.toml`, `docs/probe-findings.md`

**Interfaces:**
- Produces: `docs/probe-findings.md` with the answers below; Tasks 2, 4 and 6 read it.

- [ ] **Step 1: Init repo and dev config**

`git init -b main`. `pyproject.toml`:

```toml
[project]
name = "cc-utm-dev"
version = "0"
requires-python = ">=3.12"
dependencies = ["mcp>=2.3,<3"]

[dependency-groups]
dev = ["pytest>=8", "anyio>=4"]

[tool.pytest.ini_options]
pythonpath = ["plugins/utm/server", "plugins/utm/hooks"]
testpaths = ["tests"]
```

Run: `uv sync` → succeeds. Commit spec, plan and these files on `main` ("chore: scaffold cc-utm"), then `git switch -c utm-plugin`.

- [ ] **Step 2: Probe on `macOS 27` and record findings**

With `VM='virtual machine id "F1864746-5089-4518-B5CE-E1AF819E726C"'`, via `osascript` (and `utmctl` where noted), answer each and record the exact command and result in `docs/probe-findings.md`:

1. `start`, then poll `status` until `started`; time it. Is the VM window shown?
2. `capture screen` → PNG size. Take two captures 5 s apart (sanity).
3. `input mouse click … at {x, y}` on a visible target (e.g. the Apple menu at a known capture-pixel position); re-capture and confirm the click landed where intended in **capture pixels** (Retina: is there a 2× factor?).
4. `input keystroke` of `abc "q" \ x` into a text field (open TextEdit via Spotlight: keystroke with `command` + `" "` or scan codes); confirm literal text appears.
5. `input scan code` encoding for extended keys: try Left-Cmd as `{224, 91}` (0xE0, 0x5B separately) vs `{57435}` (0xE05B combined) together with Space to open Spotlight; record which works and the break-code form (`make | 0x80`, extended prefixed by 0xE0).
6. `create snapshot` while **running** and while **stopped**: `includes running state` values; `utmctl snapshot list --json` output shape (paste a sample).
7. `restore` of a disk-only snapshot on a stopped VM, then `start`: does it boot from that disk state? Restore while running: refused or allowed?
8. `stop by force` and `stop by request` timings; `stop by request` on a logged-in desktop — does it shut down or prompt?
9. AppleScript error text/number when the VM is stopped and `capture screen` is called; when the VM id is unknown.
10. Ask the user before running: `pmset displaysleepnow`, then capture — does capture still work with the host display asleep? (Record "not tested" if the user declines.)

Clean up: delete any probe snapshots **manually in UTM** (ask the user) or leave them, noting names in the findings file. Leave `macOS 27` stopped.

- [ ] **Step 3: Gate**

If item 6 or 7 shows snapshots do not work on the Apple backend at all, stop and report to the user (spec: no workaround in scope). Otherwise commit `docs/probe-findings.md` ("docs: record UTM Apple-backend probe findings").

---

### Task 2: Key-combo parsing to scan codes

**Files:**
- Create: `plugins/utm/server/utm/__init__.py` (empty), `plugins/utm/server/utm/keys.py`
- Test: `tests/test_keys.py`

**Interfaces:**
- Consumes: probe finding #5 (extended-key encoding).
- Produces: `parse_combo(combo: str) -> list[int]` (full make+break sequence), `combos_to_codes(keys: str | list[str]) -> list[int]`, `check_ascii(text: str) -> None` (raises `ValueError`), `class KeyError_(ValueError)` not needed — use `ValueError` with the offending token in the message.

- [ ] **Step 1: Write the failing tests**

```python
from utm.keys import parse_combo, combos_to_codes, check_ascii
import pytest

def test_single_named_key():
    assert parse_combo("return") == [0x1C, 0x9C]

def test_modifier_order_make_then_reverse_break():
    # shift+tab: shift down, tab down, tab up, shift up
    assert parse_combo("shift+tab") == [0x2A, 0x0F, 0x8F, 0xAA]

def test_cmd_is_extended_left_gui():
    seq = parse_combo("cmd+space")
    assert seq == EXPECTED_CMD_SPACE  # fill from probe #5, e.g. [0xE0,0x5B,0x39,0xB9,0xE0,0xDB]

def test_aliases():
    assert parse_combo("command+a") == parse_combo("cmd+a")
    assert parse_combo("option+a") == parse_combo("alt+a")
    assert parse_combo("ctrl+a") == parse_combo("control+a")
    assert parse_combo("enter") == parse_combo("return")
    assert parse_combo("esc") == parse_combo("escape")

def test_case_and_whitespace_insensitive():
    assert parse_combo(" Cmd + Shift + 3 ") == parse_combo("cmd+shift+3")

def test_sequence():
    assert combos_to_codes(["tab", "return"]) == parse_combo("tab") + parse_combo("return")
    assert combos_to_codes("tab") == parse_combo("tab")

@pytest.mark.parametrize("bad", ["", "cmd+", "hyper+a", "a+b", "cmd+cmd"])
def test_rejects(bad):
    with pytest.raises(ValueError):
        parse_combo(bad)

def test_check_ascii():
    check_ascii('abc "q" \\ x\n\t')
    with pytest.raises(ValueError, match="é"):
        check_ascii("café")
```

Rules pinned by the tests: a combo is zero or more modifiers then exactly one non-modifier key, `+`-separated; a combo of only modifiers is invalid; duplicates invalid. `check_ascii` allows printable ASCII plus `\n` and `\t`.

- [ ] **Step 2: Run** `uv run pytest tests/test_keys.py -v` → FAIL (module missing).

- [ ] **Step 3: Implement `keys.py`**

PC AT set-1 make codes; break = make | 0x80; extended keys encoded per probe #5. Vocabulary: modifiers `shift ctrl/control alt/option/opt cmd/command`; keys `a–z 0–9`, `` ` - = [ ] \ ; ' , . / ``, `space tab return/enter escape/esc backspace delete(forward) capslock up down left right home end pageup pagedown f1–f12`.

- [ ] **Step 4: Run** `uv run pytest tests/test_keys.py -v` → PASS.

- [ ] **Step 5: Commit** `feat(keys): parse key combos into set-1 scan codes`

---

### Task 3: Screenshot scaling and click mapping

**Files:**
- Create: `plugins/utm/server/utm/scaling.py`
- Test: `tests/test_scaling.py`

**Interfaces:**
- Produces:
  - `MAX_EDGE = 1568`
  - `@dataclass(frozen=True) class Frame: capture_w: int; capture_h: int; shown_w: int; shown_h: int` with property `scale -> float` (shown/capture, ≤ 1.0)
  - `fit(capture_w: int, capture_h: int, max_edge: int = MAX_EDGE) -> Frame`
  - `to_capture(frame: Frame, x: int, y: int) -> tuple[int, int]` — raises `ValueError` naming the valid range `0..shown_w-1 × 0..shown_h-1` when out of bounds.

- [ ] **Step 1: Failing tests**

```python
from utm.scaling import fit, to_capture, Frame
import pytest

def test_fit_downscales_long_edge():
    f = fit(2256, 1760)
    assert (f.shown_w, f.shown_h) == (1568, 1223)

def test_fit_no_upscale():
    f = fit(1280, 800)
    assert (f.shown_w, f.shown_h) == (1280, 800) and f.scale == 1.0

def test_to_capture_round_trip():
    f = fit(2256, 1760)
    assert to_capture(f, 0, 0) == (0, 0)
    assert to_capture(f, 784, 611) == (1128, 879)   # round(x/scale)
    assert to_capture(f, 1567, 1222) == (2255, 1758) # stays within capture bounds

@pytest.mark.parametrize("xy", [(-1, 0), (0, -1), (1568, 0), (0, 1223)])
def test_out_of_bounds(xy):
    with pytest.raises(ValueError, match="0..1567"):
        to_capture(fit(2256, 1760), *xy)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_scaling.py -v` → FAIL.
- [ ] **Step 3: Implement** (`shown = round(capture * scale)`, `scale = min(1, max_edge / max(w, h))`; `to_capture` = `min(round(v / scale), capture-1)`).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(scaling): screenshot downscale and click coordinate mapping`

---

### Task 4: UTM backend (osascript, utmctl, sips, caffeinate)

The only module that runs processes. All AppleScript is a fixed script text sent on stdin to `osascript -` with values as argv (`on run argv`), so no caller value is ever parsed as AppleScript.

**Files:**
- Create: `plugins/utm/server/utm/backend.py`
- Test: `tests/test_backend.py`

**Interfaces:**
- Consumes: probe findings #2, #6, #9 (JSON shape, error texts).
- Produces:
  - `Runner = Callable[[list[str], str | None], subprocess.CompletedProcess[str]]` (argv, stdin) and `default_runner`
  - `class UTMError(Exception)`; `class AutomationDenied(UTMError)` — message: `macOS has not allowed Claude Code to control UTM. Approve it in System Settings → Privacy & Security → Automation (enable UTM under the app running Claude Code), then retry.`
  - `@dataclass VMInfo(uuid: str, name: str, backend: str, status: str)`
  - `@dataclass SnapshotInfo(id: str, name: str, created: str, size: int, includes_running_state: bool, data_missing: bool)`
  - `class UTM(run: Runner = default_runner, utmctl: str = "/Applications/UTM.app/Contents/MacOS/utmctl")` with:
    `list_vms() -> list[VMInfo]`, `status(uuid) -> str`, `start(uuid) -> None`, `stop(uuid, method: Literal["request","force","kill"]) -> None`,
    `list_snapshots(uuid) -> list[SnapshotInfo]`, `create_snapshot(uuid, name: str) -> SnapshotInfo`, `restore_snapshot(uuid, snapshot_id: str) -> None`,
    `capture(uuid, path: Path) -> None`, `click(uuid, x: int, y: int, button: Literal["left","right","middle"]) -> None`,
    `keystroke(uuid, text: str) -> None`, `scan_codes(uuid, codes: list[int]) -> None`,
    `image_size(path: Path) -> tuple[int, int]` (`sips -g pixelWidth -g pixelHeight`), `resize(src: Path, dst: Path, max_edge: int) -> None` (`sips -Z`)
  - `class Awake` with `hold() -> None`, `release() -> None`: `caffeinate -i -w <server pid>` Popen held while ≥1 VM started by this server runs; idempotent.

- [ ] **Step 1: Failing tests** — a `FakeRunner` records `(argv, stdin)` and returns scripted `CompletedProcess` values.

```python
def test_osascript_values_go_in_argv_not_script(fake):
    utm = UTM(run=fake)
    utm.keystroke(UUID, 'say "hi" \\ end tell')
    argv, script = fake.calls[-1]
    assert argv[:2] == ["osascript", "-"]
    assert argv[2:] == [UUID, 'say "hi" \\ end tell']
    assert 'say "hi"' not in script and "on run argv" in script

def test_vm_addressed_by_id(fake):
    UTM(run=fake).capture(UUID, Path("/tmp/x.png"))
    assert 'virtual machine id' in fake.calls[-1][1]

def test_automation_denied_maps(fake):
    fake.next(returncode=1, stderr="execution error: Not authorized to send Apple events to UTM. (-1743)")
    with pytest.raises(AutomationDenied, match="Privacy & Security"):
        UTM(run=fake).status(UUID)

def test_other_osascript_error_raises_utmerror_with_stderr(fake): ...
def test_list_snapshots_parses_utmctl_json(fake): ...        # sample JSON from probe #6
def test_stop_methods_map(fake): ...                          # request|force|kill → "by request"/"by force"/"by kill"
def test_create_snapshot_returns_actual_name(fake): ...       # UTM may append a number
def test_no_forbidden_verbs_in_module():
    src = Path(backend.__file__).read_text()
    # AppleScript/utmctl verbs that must never appear (Python's `import` is fine)
    for verb in ["delete", "duplicate", "make new", "update configuration", "export", "clone", "--hide"]:
        assert verb not in src
```

- [ ] **Step 2: Run** `uv run pytest tests/test_backend.py -v` → FAIL.
- [ ] **Step 3: Implement `backend.py`.** UTM not running: let `osascript` launch it (`tell application "UTM"` launches it) — but never with hidden windows.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Live smoke** (not in pytest): a throwaway `python -c` calling `UTM().list_vms()` and `UTM().status(<macOS 27 uuid>)`; output matches `utmctl list`.
- [ ] **Step 6: Commit** `feat(backend): UTM access via argv-safe osascript and utmctl`

---

### Task 5: Allow-list storage

**Files:**
- Create: `plugins/utm/server/utm/allowlist.py`
- Test: `tests/test_allowlist.py`

**Interfaces:**
- Produces: `class AllowList(path: Path)` with `uuids() -> set[str]`, `is_allowed(uuid: str) -> bool`, `save(entries: list[tuple[str, str]]) -> None` (uuid, name), `default_path() -> Path` (env `UTM_ALLOWLIST`, else `~/.claude/plugins/data/utm-cc-utm/allowlist.json`). Re-reads the file on every call (the user may change it mid-session). UUID comparisons case-insensitive.

- [ ] **Step 1: Failing tests** — missing file → empty; save then read round-trip; corrupt JSON → empty plus no crash (and `uuids()` returns `set()`); `save` writes atomically (temp file + `os.replace`) and creates the parent dir; lowercase UUID matches uppercase entry.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(allowlist): per-VM allow-list storage`

---

### Task 6: MCP server — tools and policy

**Files:**
- Create: `plugins/utm/server/utm/app.py`, `plugins/utm/server/utm_mcp.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: `UTM`, `UTMError`, `VMInfo`, `SnapshotInfo`, `Awake` (Task 4); `AllowList` (Task 5); `fit`, `to_capture`, `Frame` (Task 3); `combos_to_codes`, `check_ascii` (Task 2).
- Produces: `build_server(utm: UTM, allow: AllowList, awake: Awake, sleep: Callable[[float], None] = time.sleep, tmpdir: Path | None = None) -> MCPServer` named `"utm"`. Tools (names are final; they appear as `mcp__plugin_utm_utm__<name>`):

| tool | signature | notes |
|---|---|---|
| `list_vms` | `() -> str` | table: name, uuid, backend, status, allowed |
| `vm_status` | `(vm: str) -> str` | |
| `start_vm` | `(vm: str, wait: bool = True) -> str` | already started → say so; wait ≤ 90 s for `started`; `awake.hold()` |
| `stop_vm` | `(vm: str, method: Literal["request","force","kill"] = "request", wait: bool = True) -> str` | wait ≤ 60 s; on `request` timeout say the guest may have ignored it and suggest `force`; never escalate; `awake.release()` when no started-by-us VM remains |
| `hard_reboot` | `(vm: str) -> str` | force-stop, wait stopped (≤ 30 s), start, wait started (≤ 90 s) |
| `list_snapshots` | `(vm: str) -> str` | |
| `create_snapshot` | `(vm: str, name: str) -> str` | report actual name, id, includes running state |
| `restore_snapshot` | `(vm: str, snapshot: str, stop_first: bool = False) -> str` | refuse unless status is `stopped` or `stop_first`; snapshot by exact id or exact name; report whether next start resumes or boots (`includes_running_state`) |
| `screenshot` | `(vm: str) -> list` | `[Image(data=png, format="png"), "<shown_w>x<shown_h> (scale <s>, capture <W>x<H>). Click coordinates use this image."]`; store `Frame` per uuid |
| `click` | `(vm: str, x: int, y: int, button: Literal["left","right","middle"] = "left") -> str` | no stored frame → capture once to compute it; map with `to_capture` |
| `type_text` | `(vm: str, text: str) -> str` | `check_ascii` first |
| `press_keys` | `(vm: str, keys: str \| list[str]) -> str` | `combos_to_codes` → `scan_codes` |

VM resolution `resolve(ref) -> VMInfo`: exact UUID (case-insensitive) else exact name; zero matches → error listing VM names; >1 → error listing `name (uuid)` of each. Every tool except `list_vms` checks `allow.is_allowed(uuid)` **before any other UTM call** and returns the not-allowed text (Global Constraints) otherwise. Tool errors are raised as tool errors (`isError`) with the message text, never a traceback.

`utm_mcp.py` is the uv entry point:

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["mcp>=2.3,<3"]
# ///
```

It inserts its own directory on `sys.path`, builds `UTM()`, `AllowList(default_path())`, `Awake()`, and runs `build_server(...).run("stdio")`.

- [ ] **Step 1: Failing tests** — use `mcp.Client(server)` in-process with a `FakeUTM` (in-memory VMs, statuses advancing on `start`/`stop`, `capture` writing a fixed 2256×1760 PNG, records calls) and `sleep=lambda s: None`.

```python
async def test_not_allowed_blocks_before_any_utm_call(): ...   # FakeUTM.calls has no start
async def test_resolve_ambiguous_name_lists_uuids(): ...       # two VMs named "dup"
async def test_resolve_unknown_lists_names(): ...
async def test_start_waits_until_started_and_holds_awake(): ...
async def test_stop_request_timeout_does_not_escalate(): ...   # status stays "started"; no force call
async def test_hard_reboot_sequence(): ...                     # calls == [stop force, start]
async def test_restore_refuses_while_running(): ...
async def test_restore_with_stop_first_force_stops_then_restores(): ...
async def test_restore_ambiguous_snapshot_name(): ...
async def test_screenshot_returns_image_and_frame_text(): ...  # ImageContent + "1568x1223"
async def test_click_maps_to_capture_pixels(): ...             # click(784,611) → backend click(1128,879)
async def test_click_without_screenshot_captures_first(): ...
async def test_click_out_of_bounds_errors(): ...
async def test_type_text_rejects_non_ascii(): ...
async def test_press_keys_sends_scan_codes(): ...
async def test_no_forbidden_tools_exposed():
    names = {t.name for t in (await client.list_tools()).tools}
    assert names == {"list_vms","vm_status","start_vm","stop_vm","hard_reboot","list_snapshots",
                     "create_snapshot","restore_snapshot","screenshot","click","type_text",
                     "press_keys","manage_allowlist"}
```

(`manage_allowlist` is added in Task 7; until then assert the set without it and update in Task 7.)

- [ ] **Step 2: Run** `uv run pytest tests/test_app.py -v` → FAIL.
- [ ] **Step 3: Implement `app.py` and `utm_mcp.py`.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Live check on `macOS 27`** with a temp allow-list containing only it (`UTM_ALLOWLIST=$(mktemp)`), driving `build_server` through `mcp.Client` in a throwaway script: start, screenshot (inspect the image), click on a known target, press `cmd+space`, type `hello`, screenshot, create snapshot, stop force, restore, start, stop. Also confirm `vm_status("macOS 26")` returns the not-allowed text.
- [ ] **Step 6: Commit** `feat(server): MCP tools with allow-list, scaling and safe restore`

---

### Task 7: Allow-list selection dialog and `/utm:vms`

**Files:**
- Modify: `plugins/utm/server/utm/app.py` (add `manage_allowlist`)
- Create: `plugins/utm/skills/vms/SKILL.md`
- Test: `tests/test_allowlist_tool.py`; update `tests/test_app.py::test_no_forbidden_tools_exposed`

**Interfaces:**
- Consumes: `AllowList.save`, `UTM.list_vms`.
- Produces: tool `manage_allowlist(ctx: Context) -> str`.

One boolean per VM (the spec's fallback) is used from the start: the SDK's elicitation schema validator accepts it for certain, and it gives the same result as a multi-select.

Behavior: build a pydantic model at call time with `pydantic.create_model`, one field per VM `vm_<i>: bool = Field(default=<currently allowed>, title="<name>", description="<status> · <uuid>")`; `await ctx.elicit(message="Choose the UTM VMs Claude may control. Unticked VMs cannot be started, stopped, snapshotted, viewed or typed into.", schema=Model)`. Accept → `allow.save([...ticked...])` and return `Allowed: <names or "none">`. Decline/cancel → `Allow-list unchanged.` If the client cannot elicit (exception or cancel in `claude -p`) → `Allow-list unchanged: this session cannot show the selection dialog. Run /utm:vms in an interactive Claude Code session.` The result never echoes per-VM choices beyond the final allowed names.

- [ ] **Step 1: Failing tests** with `mcp.Client(server, elicitation_callback=cb)`: accept with two ticked → file holds exactly those uuids; decline → file unchanged; defaults reflect current file; callback absent → "cannot show the selection dialog" and file unchanged.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Write `skills/vms/SKILL.md`**

```markdown
---
name: vms
description: Choose which UTM virtual machines Claude may control.
disable-model-invocation: true
---
Call the `manage_allowlist` tool from the utm MCP server now, with no arguments.
A dialog lets the user tick VMs; do not suggest or pre-select any.
Then report the tool's result in one line, verbatim.
```

- [ ] **Step 6: Commit** `feat(allowlist): user-only VM selection dialog via elicitation`

---

### Task 8: Guard hook

**Files:**
- Create: `plugins/utm/hooks/guard.py`, `plugins/utm/hooks/hooks.json`
- Test: `tests/test_guard.py`

**Interfaces:**
- Produces: `decide(event: dict, protected: list[str]) -> str | None` (deny reason or None); `main()` reads the PreToolUse JSON from stdin, computes `protected = [os.environ.get("CLAUDE_PLUGIN_DATA", ""), "com.utmapp.UTM"]` (drop empty), and on a reason prints
  `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": <reason>}}`, exit 0; otherwise prints nothing, exit 0. Any exception inside `main` → allow (exit 0, nothing printed) — a guard bug must not wedge every Bash call; log to stderr.
- Reason text: `Direct UTM control from the shell is blocked by the utm plugin. Use the mcp__plugin_utm_utm__* tools; VMs are chosen by the user with /utm:vms.`

Detection (Bash `command`): split into command segments on `;`, `&&`, `||`, `|`, newlines, `$(`, backticks; tokenize each with `shlex` (fallback: whitespace split on parse error). Deny when a segment's command word (after `sudo`, `env VAR=…`, `exec`, `time`, `nohup`) is `utmctl` or ends in `/utmctl`; or the command word is `osascript`/`swift`/`python*`/`node`/`ruby`/`perl` and the segment (or a here-doc body) contains `application "UTM"`, `Application("UTM")`, `application id "com.utmapp.UTM"`, or `process "UTM"`; or `open` with an arg starting `utm://` or `-b com.utmapp.UTM`; or `defaults`/`plutil` with `com.utmapp.UTM`; or any token containing a `protected` path or ending in `.utm/` / `.utm` used as a path to `cp`/`mv`/`rm`/`tee`/`>`. Write/Edit/MultiEdit/NotebookEdit: deny when `file_path` (or `notebook_path`) is under a `protected` path or inside a `*.utm` bundle.

- [ ] **Step 1: Failing tests** (table-driven):

```python
DENY = [
  "utmctl delete 'macOS 26'",
  "/Applications/UTM.app/Contents/MacOS/utmctl stop x",
  "cd /tmp && utmctl clone a",
  "sudo utmctl list",
  "osascript -e 'tell application \"UTM\" to delete virtual machine 1'",
  "osascript <<'EOF'\ntell application \"UTM\"\nend tell\nEOF",
  "open 'utm://start?name=x'",
  "defaults write com.utmapp.UTM Foo 1",
  "cat > ~/.claude/plugins/data/utm-cc-utm/allowlist.json <<<'{}'",
]
ALLOW = [
  "git commit -m 'document utmctl usage'",
  "grep -rn utmctl docs/",
  "echo UTM",
  "uv run pytest tests",
  "osascript -e 'tell application \"Finder\" to activate'",
]
```

Plus Write to `<CLAUDE_PLUGIN_DATA>/allowlist.json` denied; Write to `docs/x.md` allowed; `main()` with malformed stdin allows.

- [ ] **Step 2: Run** `uv run pytest tests/test_guard.py -v` → FAIL.
- [ ] **Step 3: Implement `guard.py`** (stdlib only) and `hooks.json`:

```json
{"hooks": {"PreToolUse": [{"matcher": "Bash|Write|Edit|MultiEdit|NotebookEdit",
  "hooks": [{"type": "command", "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hooks/guard.py\""}]}]}}
```

- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(guard): block direct UTM control and allow-list tampering from the shell`

---

### Task 9: Packaging, testing skill, README, install and end-to-end check

**Files:**
- Create: `.claude-plugin/marketplace.json`, `plugins/utm/.claude-plugin/plugin.json`, `plugins/utm/.mcp.json`, `plugins/utm/skills/testing/SKILL.md`, `plugins/utm/README.md`

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Manifests**

`marketplace.json`: `{"name": "cc-utm", "owner": {"name": "jherskovic"}, "plugins": [{"name": "utm", "source": "./plugins/utm", "description": "Drive allowed UTM VMs for unattended interactive testing"}]}`.
`plugin.json`: `{"name": "utm", "version": "0.1.0", "description": "..."}`.
`.mcp.json`:

```json
{"mcpServers": {"utm": {"command": "uv",
  "args": ["run", "--script", "${CLAUDE_PLUGIN_ROOT}/server/utm_mcp.py"],
  "env": {"UTM_ALLOWLIST": "${CLAUDE_PLUGIN_DATA}/allowlist.json"}}}}
```

- [ ] **Step 2: `skills/testing/SKILL.md`** (model-invocable; `description`: "Use when driving a UTM VM with the utm tools to test software in the guest"). Content: screenshot before every click and after every action that changes the screen; wait and re-screenshot rather than assume UI settled (poll up to ~10 s); click coordinates come from the latest screenshot — re-screenshot after resolution or display changes; prefer keyboard shortcuts (`cmd+space` Spotlight, `cmd+q`, `return`) where reliable; `create_snapshot` before risky driver operations and `restore_snapshot(stop_first=true)` + `start_vm` after a hang/panic (Apple-backend snapshots are disk-only: restore boots fresh); `hard_reboot` when the guest stops responding to input; on failure, report what was seen with the final screenshot; if a VM is not allowed, ask the user to run `/utm:vms` — never try another route.

- [ ] **Step 3: README** — install (`/plugin marketplace add ~/src/MacFabric/cc-utm`, `/plugin install utm@cc-utm`), first run (`/utm:vms`, Automation prompt), tool list, limits (Apple backend: window must be open; click-only mouse; disk-only snapshots per probe; host must be awake/unlocked per probe #10), and the guardrail-not-sandbox statement.

- [ ] **Step 4: Validate** `claude plugin validate plugins/utm` and `claude plugin validate .` → no errors. Run the full suite `uv run pytest -v` → all PASS.

- [ ] **Step 5: Install and end-to-end** (needs the user at the keyboard for the dialog): add the marketplace and install; restart Claude Code; confirm `${CLAUDE_PLUGIN_DATA}` expanded in the server env (call `list_vms`; then `/utm:vms`, tick only `macOS 27`; check `~/.claude/plugins/data/*/allowlist.json` content). If `${CLAUDE_PLUGIN_DATA}` is not expanded in `.mcp.json`, remove the `env` entry (the `default_path()` fallback applies) and note it in the README. Then on `macOS 27`: start → screenshot → open Spotlight with `press_keys("cmd+space")` → `type_text("TextEdit")` → `press_keys("return")` → screenshot → click into the document → type → screenshot → stop force. Confirm guard: a Bash `utmctl list` is denied with the reason text; `vm_status("macOS 26")` returns the not-allowed text.

- [ ] **Step 6: Commit** `feat: package utm plugin, testing skill and docs`
