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
# Searched in the whole command (heredoc bodies included) when a scripter runs.
_UTM_MARKERS = re.compile(
    r"""\bapp(?:lication)?\s*\(?\s*\\?["'][^"'\n]*\butm(?:\.app)?\\?["']"""  # tell app "UTM", Application('UTM'), "/Applications/UTM.app"
    r"""|com\.utmapp\.utm|\butm\.app\b|utm://"""
    r"""|process\s+\\?["']utm\\?["']""",
    re.I,
)
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
_SEPARATOR = set(";&|()\n")
_REDIRECT = set("<>")
# Commands whose arguments are text, not files they act on (redirect targets are still checked).
_TEXT_ONLY = {"git", "echo", "printf", "grep", "egrep", "fgrep", "rg", "ag", "ack"}


def _strip_heredocs(command: str) -> str:
    """Drop heredoc bodies (keep the `<<EOF` operator line) so their text is never parsed as commands."""
    return _HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)


def _segments(command: str) -> list[list[str]]:
    """Quote-aware split into simple commands; quoted text stays a single token."""
    text = _strip_heredocs(command)
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        lex.commenters = ""
        tokens = list(lex)
    except ValueError:  # unbalanced quotes: fall back to a blunt split
        tokens = re.split(r"\s+", text)
    segs: list[list[str]] = [[]]
    for t in tokens:
        if t and set(t) <= _SEPARATOR:
            segs.append([])
        elif t.startswith("`") and len(t) > 1:  # unquoted backtick command substitution
            segs.append([t.strip("`")])
        elif t:
            segs[-1].append(t.strip("`") if t.endswith("`") else t)
    return [s for s in segs if s]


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


def _path_like(token: str) -> bool:
    return "/" in token or token.startswith(("~", "$HOME", "${HOME}"))


def _check_bash(command: str, protected: list[str]) -> bool:
    scripting = False
    for toks in _segments(command):
        words = _command_words([t for t in toks if not set(t) <= _REDIRECT])
        if "utmctl" in words:
            return True
        if any(_SCRIPTERS.match(w) for w in words):
            scripting = True
        lowered = [t.lower() for t in toks]
        if words and words[0] == "open" and any(t.startswith("utm://") or "com.utmapp.utm" in t for t in lowered):
            return True
        if words and words[0] in ("defaults", "plutil") and any("com.utmapp.utm" in t for t in lowered):
            return True
        text_only = bool(words) and words[0] in _TEXT_ONLY
        after_redirect = False
        for t in toks:
            if set(t) <= _REDIRECT:
                after_redirect = True
                continue
            if (after_redirect or not text_only) and _path_like(t) and _touches_protected(t, protected):
                return True
            after_redirect = False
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
