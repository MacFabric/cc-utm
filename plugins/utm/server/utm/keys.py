"""Key-combo parsing into PC AT set-1 scan codes, as UTM's `input scan code` expects.

Extended keys (0xE0-prefixed) are sent as one combined integer, e.g. Left-Cmd
make = 0xE05B, break = 0xE0DB. UTM rejects the prefix as a separate value.
"""

from __future__ import annotations

_MODIFIERS: dict[str, int] = {
    "shift": 0x2A,
    "ctrl": 0x1D,
    "control": 0x1D,
    "alt": 0x38,
    "option": 0x38,
    "opt": 0x38,
    "cmd": 0xE05B,
    "command": 0xE05B,
}

_KEYS: dict[str, int] = {
    "escape": 0x01, "esc": 0x01,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
    "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    "-": 0x0C, "=": 0x0D, "backspace": 0x0E, "tab": 0x0F,
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14,
    "y": 0x15, "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "[": 0x1A, "]": 0x1B, "return": 0x1C, "enter": 0x1C,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22,
    "h": 0x23, "j": 0x24, "k": 0x25, "l": 0x26,
    ";": 0x27, "'": 0x28, "`": 0x29, "\\": 0x2B,
    "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30,
    "n": 0x31, "m": 0x32, ",": 0x33, ".": 0x34, "/": 0x35,
    "space": 0x39, "capslock": 0x3A,
    "f1": 0x3B, "f2": 0x3C, "f3": 0x3D, "f4": 0x3E, "f5": 0x3F,
    "f6": 0x40, "f7": 0x41, "f8": 0x42, "f9": 0x43, "f10": 0x44,
    "f11": 0x57, "f12": 0x58,
    "home": 0xE047, "up": 0xE048, "pageup": 0xE049, "left": 0xE04B,
    "right": 0xE04D, "end": 0xE04F, "down": 0xE050, "pagedown": 0xE051,
    "delete": 0xE053,
}


def _break(code: int) -> int:
    return code | 0x80  # also correct for combined 0xE0xx codes


def parse_combo(combo: str) -> list[int]:
    """`"cmd+shift+3"` -> make codes in order, then break codes in reverse."""
    parts = [p.strip().lower() for p in combo.split("+")]
    if not combo.strip() or any(p == "" for p in parts):
        raise ValueError(f"invalid key combo {combo!r}: use e.g. 'cmd+space' or 'return'")
    *mods, key = parts
    codes: list[int] = []
    for m in mods:
        if m not in _MODIFIERS:
            raise ValueError(f"unknown modifier {m!r} in {combo!r}; use shift, ctrl, alt/option, cmd")
        code = _MODIFIERS[m]
        if code in codes:
            raise ValueError(f"modifier {m!r} repeated in {combo!r}")
        codes.append(code)
    if key in _MODIFIERS:
        raise ValueError(f"{combo!r} has no non-modifier key")
    if key not in _KEYS:
        raise ValueError(f"unknown key {key!r} in {combo!r}")
    codes.append(_KEYS[key])
    return codes + [_break(c) for c in reversed(codes)]


def combos_to_codes(keys: str | list[str]) -> list[int]:
    if isinstance(keys, str):
        keys = [keys]
    out: list[int] = []
    for combo in keys:
        out.extend(parse_combo(combo))
    return out


def check_ascii(text: str) -> None:
    bad = sorted({ch for ch in text if not (32 <= ord(ch) < 127 or ch in "\n\t")})
    if bad:
        raise ValueError(
            "type_text only sends ASCII; unsupported characters: " + " ".join(repr(c) for c in bad)
        )
