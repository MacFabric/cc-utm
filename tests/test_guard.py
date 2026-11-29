import io
import json
import os
from pathlib import Path

import pytest

import guard
from guard import REASON, decide

DATA = str(Path.home() / ".claude/plugins/data/utm-cc-utm")
PROTECTED = [DATA, "com.utmapp.UTM"]


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


DENY = [
    "utmctl delete 'macOS 26'",
    "/Applications/UTM.app/Contents/MacOS/utmctl stop x",
    "cd /tmp && utmctl clone a",
    "sudo utmctl list",
    "env FOO=1 utmctl list",
    "echo x | xargs utmctl delete",
    "$(which utmctl) list",
    "osascript -e 'tell application \"UTM\" to delete virtual machine 1'",
    "osascript <<'EOF'\ntell application \"UTM\"\nend tell\nEOF",
    "osascript -l JavaScript -e 'Application(\"UTM\").virtualMachines()'",
    "python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['osascript','-e','tell application \"UTM\" to start'])\nEOF",
    "osascript -e 'tell application \"System Events\" to tell process \"UTM\" to click menu item 1'",
    "osascript -e 'tell application id \"com.utmapp.UTM\" to quit'",
    "open 'utm://start?name=x'",
    "open -b com.utmapp.UTM",
    "defaults write com.utmapp.UTM Foo 1",
    "plutil -p ~/Library/Preferences/com.utmapp.UTM.plist",
    "cat > ~/.claude/plugins/data/utm-cc-utm/allowlist.json <<<'{}'",
    f"echo '{{}}' > {DATA}/allowlist.json",
    "rm -rf $HOME/.claude/plugins/data/utm-cc-utm",
    "cp -r ~/Library/Containers/com.utmapp.UTM/Data/Documents/x.utm /tmp/",
    "mv /tmp/macOS.utm /tmp/y",
    # final review, Important #1: ordinary AppleScript idioms
    "osascript -e 'tell app \"UTM\" to delete virtual machine named \"x\"'",
    "osascript -e \"tell application \\\"UTM\\\" to start virtual machine named \\\"x\\\"\"",
    "osascript -e 'tell application \"/Applications/UTM.app\" to quit'",
    "osascript -e 'open location \"utm://start?name=x\"'",
    "osascript <<EOF\ntell app \"UTM\"\nstart virtual machine 1\nend tell\nEOF",
    "`which utmctl` list",
    "echo hi > ~/.claude/plugins/data/utm-cc-utm/allowlist.json",
]

ALLOW = [
    "git commit -m 'document utmctl usage'",
    "grep -rn utmctl docs/",
    # final review, Important #2: mentions inside quotes / heredocs are not invocations
    'git commit -m "fix; utmctl list is blocked"',
    "git commit -m \"$(cat <<'EOF'\nfeat: guard\n\nutmctl list is now denied; see `utmctl` docs\nEOF\n)\"",
    'rg "(utmctl|osascript)" docs/',
    'grep -rE "foo|utmctl list" docs/',
    'echo "see (utmctl list)"',
    "grep -rn com.utmapp.UTM docs/",
    "git commit -m 'paths like ~/Library/Containers/com.utmapp.UTM are blocked'",
    "echo UTM",
    "uv run pytest tests",
    "osascript -e 'tell application \"Finder\" to activate'",
    "ls /Applications",
    "python3 -c 'print(1)'",
    "open -a Safari https://example.com",
    "git log --oneline",
]


@pytest.mark.parametrize("cmd", DENY)
def test_denies(cmd):
    assert decide(bash(cmd), PROTECTED) == REASON


@pytest.mark.parametrize("cmd", ALLOW)
def test_allows(cmd):
    assert decide(bash(cmd), PROTECTED) is None


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
def test_file_write_to_allowlist_denied(tool):
    ev = {"tool_name": tool, "tool_input": {"file_path": f"{DATA}/allowlist.json", "content": "{}"}}
    assert decide(ev, PROTECTED) == REASON


def test_file_write_into_utm_bundle_denied():
    ev = {"tool_name": "Write", "tool_input": {"file_path": "/tmp/macOS 27.utm/config.plist", "content": ""}}
    assert decide(ev, PROTECTED) == REASON


def test_notebook_path_checked():
    ev = {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": f"{DATA}/x.ipynb"}}
    assert decide(ev, PROTECTED) == REASON


def test_ordinary_file_write_allowed():
    ev = {"tool_name": "Write", "tool_input": {"file_path": "/Users/me/src/docs/x.md", "content": "utmctl delete"}}
    assert decide(ev, PROTECTED) is None


def test_unrelated_tool_allowed():
    assert decide({"tool_name": "Read", "tool_input": {"file_path": f"{DATA}/allowlist.json"}}, PROTECTED) is None


def test_unparseable_shell_still_checked():
    assert decide(bash("utmctl delete 'unterminated"), PROTECTED) == REASON


def run_main(monkeypatch, capsys, payload):
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", DATA)
    rc = guard.main()
    return rc, capsys.readouterr()


def test_main_denies_with_hook_json(monkeypatch, capsys):
    rc, out = run_main(monkeypatch, capsys, json.dumps(bash("utmctl list")))
    assert rc == 0
    assert json.loads(out.out) == {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": REASON}}


def test_main_allows_silently(monkeypatch, capsys):
    rc, out = run_main(monkeypatch, capsys, json.dumps(bash("ls")))
    assert rc == 0 and out.out == ""


def test_main_malformed_input_allows(monkeypatch, capsys):
    rc, out = run_main(monkeypatch, capsys, "not json")
    assert rc == 0 and out.out == ""


def test_main_uses_plugin_data_env(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(bash(f"cat {tmp_path}/allowlist.json"))))
    monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path))
    guard.main()
    assert "deny" in capsys.readouterr().out


def test_hooks_json_wires_guard():
    hooks = json.loads((Path(guard.__file__).parent / "hooks.json").read_text())
    entry = hooks["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "Bash|Write|Edit|MultiEdit|NotebookEdit"
    assert entry["hooks"][0]["command"] == 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/guard.py"'


def test_created_snapshots_record_is_protected():
    ev = {"tool_name": "Write", "tool_input": {"file_path": f"{DATA}/created-snapshots.json", "content": "{}"}}
    assert decide(ev, PROTECTED) == REASON
    assert decide(bash(f"echo '{{}}' > {DATA}/created-snapshots.json"), PROTECTED) == REASON
    assert decide(bash("python3 -c 'x' > ~/.claude/plugins/data/utm-cc-utm/created-snapshots.json"), PROTECTED) == REASON
