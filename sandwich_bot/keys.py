"""Hotkeys: macOS key codes, names, the browser key codes the app's settings page
records, and which combinations are allowed. Pure Python (shared by the app and
the bot, which ignores the app's hotkeys when deciding to auto-pause)."""
from __future__ import annotations

# CGEvent modifier flag bits
FLAG = {"ctrl": 0x40000, "alt": 0x80000, "shift": 0x20000, "cmd": 0x100000}
MOD_ORDER = ("ctrl", "alt", "shift", "cmd")
MOD_SYMBOL = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘"}

KEY_NAMES = {
    0: "A", 11: "B", 8: "C", 2: "D", 14: "E", 3: "F", 5: "G", 4: "H", 34: "I", 38: "J", 40: "K",
    37: "L", 46: "M", 45: "N", 31: "O", 35: "P", 12: "Q", 15: "R", 1: "S", 17: "T", 32: "U",
    9: "V", 13: "W", 7: "X", 16: "Y", 6: "Z", 29: "0", 18: "1", 19: "2", 20: "3", 21: "4",
    23: "5", 22: "6", 26: "7", 28: "8", 25: "9", 27: "-", 24: "=", 33: "[", 30: "]", 42: "\\",
    41: ";", 39: "'", 43: ",", 47: ".", 44: "/", 50: "`", 49: "Space", 36: "Return", 48: "Tab",
    51: "Delete", 53: "Esc", 123: "←", 124: "→", 125: "↓", 126: "↑",
    122: "F1", 120: "F2", 99: "F3", 118: "F4", 96: "F5", 97: "F6", 98: "F7", 100: "F8",
    101: "F9", 109: "F10", 103: "F11", 111: "F12", 105: "F13", 107: "F14", 113: "F15",
}
F_KEYS = {122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113}
MODIFIER_KEYCODES = {54, 55, 56, 57, 58, 59, 60, 61, 62, 63}

# KeyboardEvent.code (what the settings page records) -> macOS virtual key code
JS_CODE = {f"Key{n}": c for c, n in KEY_NAMES.items() if len(n) == 1 and n.isalpha()}
JS_CODE.update({f"Digit{n}": c for c, n in KEY_NAMES.items() if len(n) == 1 and n.isdigit()})
JS_CODE.update({f"F{i}": c for c, n in KEY_NAMES.items() for i in range(1, 16) if n == f"F{i}"})
JS_CODE.update({"Minus": 27, "Equal": 24, "BracketLeft": 33, "BracketRight": 30, "Backslash": 42,
                "Semicolon": 41, "Quote": 39, "Comma": 43, "Period": 47, "Slash": 44, "Backquote": 50,
                "Space": 49, "Enter": 36, "Tab": 48, "Backspace": 51, "Escape": 53,
                "ArrowLeft": 123, "ArrowRight": 124, "ArrowDown": 125, "ArrowUp": 126})

DEFAULT = {
    "toggle": {"code": 35, "mods": ["ctrl", "alt"]},     # ⌃⌥P  start / pause / resume
    "stop": {"code": 12, "mods": ["ctrl", "alt"]},       # ⌃⌥Q  stop
}

# the keys the bot itself sends to Roblox: never a hotkey without a modifier
_GAME_KEYS = {0, 1, 2, 13, 14, 34, 31, 123, 124, 125, 126, 47}


def mods_of(flags: int) -> list[str]:
    return [m for m in MOD_ORDER if flags & FLAG[m]]


def flags_of(mods) -> int:
    out = 0
    for m in mods:
        out |= FLAG[m]
    return out


def combo_name(code: int, mods) -> str:
    return "".join(MOD_SYMBOL[m] for m in MOD_ORDER if m in mods) + KEY_NAMES.get(code, f"key {code}")


def combo_problem(code: int, mods) -> str | None:
    """Why this combination cannot be a hotkey (None if it can)."""
    mods = set(mods)
    if code in MODIFIER_KEYCODES:
        return "press a key together with the modifiers"
    if code not in KEY_NAMES:
        return "that key cannot be used"
    if code == 53:
        return "Esc cancels recording"
    if code in (36, 48, 49, 51) and not mods & {"ctrl", "alt"}:
        return "Return, Tab, Space and Delete need Control or Option"
    if code not in F_KEYS and not mods & {"ctrl", "alt"}:
        if code in _GAME_KEYS:
            return "the bot presses that key in the game; add Control or Option"
        return "add Control or Option (or use an F-key), so it never fires while you type"
    if mods == {"cmd"} or (mods >= {"cmd"} and code in (12, 13, 48, 49, 4, 46)):
        return "that is a macOS shortcut"
    return None


def same(a: dict, b: dict) -> bool:
    return a["code"] == b["code"] and set(a["mods"]) == set(b["mods"])


def from_js(code: str, mods) -> tuple[int, list[str]] | None:
    """A recorded browser KeyboardEvent.code + modifier names -> (key code, mods)."""
    kc = JS_CODE.get(code)
    if kc is None:
        return None
    return kc, [m for m in MOD_ORDER if m in set(mods)]
