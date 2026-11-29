# UTM Apple-backend probe findings

Date: 2026-11-29. UTM 5.0.9, host macOS 27, VM `macOS 27`
(`F1864746-5089-4518-B5CE-E1AF819E726C`, Apple backend, auto-login guest).
`V` below = `virtual machine id "F1864746-…"`.

| # | Question | Finding |
|---|---|---|
| 1 | `start` and window | `tell application "UTM" to start V` returns at once; `status` = `started` after ~2 s; desktop usable ~40–50 s after a cold boot. The VM window opens (capture works). |
| 2 | `capture screen` | Works; ~0.2 s. **Size varies between boots of the same VM**: 2170×1556 on the first boot, 3840×2400 after a later boot. Always derive scale from the current capture. |
| 3 | `input mouse click … at {x, y}` | Coordinates are **capture-image pixels, no extra Retina factor**. `{54, 29}` on a 2170×1556 capture opened the Apple menu; `{1083, 990}` hit Spotlight's small "Continue" button. |
| 4 | `input keystroke` | ASCII text arrives literally. Passed via `osascript - <uuid> <text>` with `on run argv`, the string `abc "q" \ x end tell & {1}` was typed verbatim (TextEdit's own autocorrect then capitalised/smart-quoted it — guest behaviour). |
| 5 | `input scan code` encoding | Plain set-1 codes are single integers (Esc `{1, 129}`, Return `{28, 156}`, Space `{57, 185}`). **Extended keys are one combined integer**: Left-Cmd make `0xE05B` (57435), break `0xE0DB` (57563). Sending `224, 91` separately fails with -2700 "required parameters are missing or invalid". `{57435, 57, 185, 57563}` opened Spotlight; `{57435, 49, 177, 57563}` = ⌘N. Break for extended = `0xE000 | (code & 0xFF | 0x80)`. |
| 6 | snapshots: running vs stopped | **Apple backend: every snapshot operation requires a stopped VM.** `create snapshot` while running → -2700 "The virtual machine must be stopped for this snapshot operation." While stopped it works, `includes running state` = false (disk-only). A duplicate name gets " 2" appended. `utmctl snapshot list <uuid> --json` returns newest first: `[{"basedOn": "", "created": "2026-11-29T19:11:20Z", "dataMissing": false, "id": "6CA7193C-…", "includesRunningState": false, "modified": "…", "name": "probe-stopped", "size": 4194304}]`. AppleScript `create snapshot V named "x"` returns the snapshot object; `get properties of` it gives `id`, `name`, `includes running state`, etc. |
| 7 | restore | Restore while running → same -2700 "must be stopped" error. Restore while stopped, then start → boots from the snapshot's disk state (a marker file created after the snapshot was gone). |
| 8 | stop methods | `stop V by force` → `stopped` within ~6 s. `stop V by request` returns immediately, but the guest only shows its "Are you sure you want to shut down your computer now?" dialog (like the power button); status stayed `started` for 52 s. |
| 9 | error texts | Stopped VM + `capture screen`/`input mouse click` → -2700 "The virtual machine is not running." Unknown id → -1728 "Can't get virtual machine id \"…\"." AppleScript list results flatten (`get {id, name} of every virtual machine` interleaves columns) — build delimited text inside the script instead. |
| 11 | `delete snapshot` (probed 2026-11-29, later) | `delete snapshot (first snapshot of V whose id is "…")` removes only that snapshot, **whether the VM is stopped or running**. A snapshot based on the deleted one survives and becomes standalone (`basedOn` → `""`). Unknown id → -1719 "Can't get snapshot 1 of … Invalid index." |
| 10 | capture with host display asleep | Not tested (needs the user's go-ahead to sleep the host display). |

Probe snapshots left on `macOS 27`: `probe-stopped`, `probe-stopped 2`
(disk-only; delete in UTM if unwanted). `macOS 27` left stopped.

## Consequences for the plan

- Task 2: extended keys use the combined-integer encoding above.
- Task 4: snapshot listing via `utmctl snapshot list --json`; VM listing via an AppleScript that returns tab/newline-delimited text.
- Task 6: `create_snapshot` must also refuse on a running VM unless `stop_first=true` (same as restore). `stop_vm(method="request")` timing out is the normal case for a desktop guest; the message should say the guest is probably showing its shutdown dialog.
