---
name: testing
description: Use when driving a UTM virtual machine with the utm tools (screenshot, click, type_text, press_keys, snapshots) to test software or UI inside the guest.
---

# Driving a UTM VM for testing

The utm tools act only on VMs the user allowed with `/utm:vms`. If a tool says a VM
is not allowed, ask the user to run `/utm:vms`. Never try another route (shell,
AppleScript, utmctl): those are blocked on purpose.

## The loop

1. **Look before you act.** Take a `screenshot` before every click. Click coordinates
   are in the pixels of the *latest* screenshot of that VM, so re-screenshot after
   anything that may change the display (boot, restore, resolution or display changes).
   The display size can differ between boots.
2. **Act, then look again.** After every action that changes the screen, take a new
   screenshot. UI takes time to settle: if the expected change is not there, wait a
   moment and re-screenshot (up to ~10 s) before concluding it failed.
3. **Prefer the keyboard where it is reliable.** `press_keys("cmd+space")` then
   `type_text("TextEdit")` then `press_keys("return")` opens an app faster and more
   reliably than finding its icon. Other useful combos: `cmd+q`, `cmd+w`, `cmd+n`,
   `cmd+tab`, `return`, `escape`, `tab`/`shift+tab` to move between controls.
4. **Typing:** `type_text` sends ASCII only. The guest may autocorrect (capitalise,
   curl quotes) in apps like TextEdit; that is guest behaviour, not a send error.

## Lifecycle

- `start_vm` returns when UTM reports the VM started; a macOS desktop needs ~45 s more.
  Screenshot until the desktop or login window is ready.
- `stop_vm` defaults to `method="request"`, which on a macOS desktop only shows the
  guest's "shut down now?" dialog — click **Shut Down** in a screenshot, or use
  `method="force"` when the guest's state does not matter.
- `hard_reboot` powers off and starts again: use it when the guest hangs, panics, or
  stops responding to input.

## Snapshots (Apple-backend VMs)

- Snapshots need the VM **stopped** and hold **disk state only**. Restoring then
  starting means a fresh boot from that disk, not resuming.
- `create_snapshot` / `restore_snapshot` refuse on a running VM unless you pass
  `stop_first=true`, which force-stops it (unsaved guest state is lost — that is the
  point when recovering).
- Take a snapshot before risky driver or extension operations. After a hang or kernel
  panic: `restore_snapshot(..., stop_first=true)`, then `start_vm`.
- `delete_snapshot` removes snapshots **you created with `create_snapshot`** (shown as
  `by_plugin yes` in `list_snapshots`), whether the VM is running or not. Clean up the
  ones you no longer need at the end of a test run. Snapshots made any other way are
  refused: never ask to work around that; mention them to the user instead.

## Reporting

When a test step fails, say what you expected, what you saw, and include the final
screenshot's observations. Do not retry the same failing action more than twice
without changing something.
