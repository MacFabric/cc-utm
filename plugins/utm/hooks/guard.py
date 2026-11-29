#!/usr/bin/env python3
"""PreToolUse guard for the utm plugin: closes the shell and file routes around the utm tools.

Denies Bash commands that run utmctl or script UTM (AppleScript/JXA, System Events,
utm:// URLs, its preferences), and any Bash command or file write that touches the
allow-list (the plugin data dir) or UTM's VM bundles.

It is a guardrail against mistakes and casual workarounds, not a sandbox: a
determined, obfuscated command can evade string matching. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

REASON = (
    "Direct UTM control from the shell is blocked by the utm plugin. Use the "
    "mcp__plugin_utm_utm__* tools; VMs are chosen by the user with /utm:vms."
)

FALLBACK_DATA = str(Path.home() / ".claude/plugins/data/utm-cc-utm")

# Words that run the next word as a command.
_WRAPPERS = {"sudo", "env", "exec", "time", "nohup", "xargs", "command", "nice", "caffeinate",
             "which", "type", "whereis", "builtin"}
# Programs that can script UTM given the right text.
_SCRIPTERS = re.compile(r"^(osascript|osacompile|swift|python[\d.]*|node|ruby|perl|jxa|sh|bash|zsh)$")
_UTM_MARKERS = re.compile(
    r"""application\s*\(?\s*["']utm["']|application\s+id\s+["']com\.utmapp\.utm["']|process\s+["']utm["']""",
    re.I,
)
_SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n()`]|\$\(")


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment, comments=False, posix=True)
    except ValueError:
        return segment.split()


def _command_words(tokens: list[str]) -> list[str]:
    """The command word, plus whatever wrappers like sudo/env/xargs run."""
    words = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t) or (t.startswith("-") and words):
            i += 1
            continue
        words.append(os.path.basename(t))
        if os.path.basename(t) not in _WRAPPERS:
            break
        i += 1
    return words


def _expand(s: str) -> str:
    home = str(Path.home())
    s = s.replace("${HOME}", home).replace("$HOME", home)
    return home + s[1:] if s.startswith("~") else s


def _touches_protected(token: str, protected: list[str]) -> bool:
    t = _expand(token)
    if any(p and p in t for p in protected):
        return True
    return bool(re.search(r"\.utm(/|$)", t))


def _check_bash(command: str, protected: list[str]) -> bool:
    segments = [s for s in _SEGMENT_SPLIT.split(command) if s.strip()]
    scripting = False
    for seg in segments:
        toks = _tokens(seg)
        if not toks:
            continue
        words = _command_words(toks)
        if "utmctl" in words:
            return True
        if any(_SCRIPTERS.match(w) for w in words):
            scripting = True
        if words and words[0] == "open" and any(t.lower().startswith("utm://") or "com.utmapp.utm" in t.lower() for t in toks):
            return True
        if words and words[0] in ("defaults", "plutil") and "com.utmapp.utm" in seg.lower():
            return True
        if any(_touches_protected(t, protected) for t in toks):
            return True
    return scripting and bool(_UTM_MARKERS.search(command))


def decide(event: dict, protected: list[str]) -> str | None:
    tool = event.get("tool_name", "")
    args = event.get("tool_input") or {}
    if tool == "Bash":
        return REASON if _check_bash(str(args.get("command", "")), protected) else None
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(args.get("file_path") or args.get("notebook_path") or "")
        return REASON if path and _touches_protected(path, protected) else None
    return None


def main() -> int:
    try:
        event = json.loads(sys.stdin.read())
        protected = [p for p in (os.environ.get("CLAUDE_PLUGIN_DATA", ""), FALLBACK_DATA, "com.utmapp.UTM") if p]
        reason = decide(event, protected)
    except Exception as e:  # a guard bug must not wedge every tool call
        print(f"utm guard error (allowing): {e}", file=sys.stderr)
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
