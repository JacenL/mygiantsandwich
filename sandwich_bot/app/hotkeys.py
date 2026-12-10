"""Global hotkeys and real-mouse tracking for the app (one listen-only event tap).

Listen-only: nothing is blocked or delayed, so a slow moment in the app can
never hold up the keyboard. Needs Input Monitoring (the bot needs it anyway).
Callbacks run on the tap's thread; the app queues them for its main thread.

Mouse moves are reported with whether the bot posted them (its events carry a
tag): the in-game overlay only becomes clickable under the user's own pointer,
so the bot's clicks always pass through it to Roblox.
"""
from __future__ import annotations

import threading

import Quartz

from .. import keys
from ..inputs import MAGIC

_MOD_MASK = keys.FLAG["ctrl"] | keys.FLAG["alt"] | keys.FLAG["shift"] | keys.FLAG["cmd"]


class HotkeyTap(threading.Thread):
    MASK = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
            | Quartz.CGEventMaskBit(Quartz.kCGEventMouseMoved)
            | Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDragged))

    def __init__(self, on_key, on_mouse):
        super().__init__(daemon=True, name="hotkeys")
        self.on_key = on_key            # (code, modifier flags) of a real key press
        self.on_mouse = on_mouse        # (x, y in points from the top left, by the bot?)
        self.ok = threading.Event()
        self.failed = threading.Event()
        self._tap = None

    def _cb(self, proxy, etype, event, refcon):
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                Quartz.CGEventTapEnable(self._tap, True)
                return event
            ours = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) == MAGIC
            if etype == Quartz.kCGEventKeyDown:
                if ours or Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat):
                    return event
                code = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                self.on_key(code, int(Quartz.CGEventGetFlags(event)) & _MOD_MASK)
            else:
                loc = Quartz.CGEventGetLocation(event)
                self.on_mouse(float(loc.x), float(loc.y), ours)
        except Exception:  # noqa: BLE001 -- never throw into the OS
            pass
        return event

    def run(self):
        self._tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap, Quartz.kCGTailAppendEventTap, Quartz.kCGEventTapOptionListenOnly,
            self.MASK, self._cb, None)
        if self._tap is None:
            self.failed.set()
            return
        src = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self._tap, True)
        self.ok.set()
        Quartz.CFRunLoopRun()


def matches(hk: dict, code: int, flags: int) -> bool:
    return hk["code"] == code and keys.flags_of(hk["mods"]) == flags
