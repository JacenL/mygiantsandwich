"""Which way of sending synthetic input does Roblox accept?

For each variant: focus Roblox, screenshot, hold W briefly (walk forward),
screenshot, compare; then click Home to return. Prints how much the view changed.
"""
import os
import sys
import time

import cv2
import numpy as np
import Quartz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import roblox  # noqa: E402
from sandwich_bot.capture import snap  # noqa: E402

W_KEY = 13


def diff(a, b):
    h, w = a.shape[:2]
    a = cv2.resize(a[int(0.12 * h):int(0.88 * h), : int(0.88 * w)], (400, 260))
    b = cv2.resize(b[int(0.12 * h):int(0.88 * h), : int(0.88 * w)], (400, 260))
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def key_variant(tap, state, set_flags, hold=0.6):
    src = Quartz.CGEventSourceCreate(state) if state is not None else None
    down = Quartz.CGEventCreateKeyboardEvent(src, W_KEY, True)
    up = Quartz.CGEventCreateKeyboardEvent(src, W_KEY, False)
    for ev in (down, up):
        if set_flags:
            Quartz.CGEventSetFlags(ev, 0)
    Quartz.CGEventPost(tap, down)
    t = time.time()
    while time.time() - t < hold:      # some games want key repeats while held
        time.sleep(0.05)
    Quartz.CGEventPost(tap, up)


def click_home():
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    x, y = 0.65 * b.size.width, 0.075 * b.size.height
    src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
    for t in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        ev = Quartz.CGEventCreateMouseEvent(src, t, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.08)


def main():
    print("post-event permission:", Quartz.CGPreflightPostEventAccess())
    variants = [
        ("HID tap, HID state, flags=0 (current)", Quartz.kCGHIDEventTap, Quartz.kCGEventSourceStateHIDSystemState, True),
        ("HID tap, HID state", Quartz.kCGHIDEventTap, Quartz.kCGEventSourceStateHIDSystemState, False),
        ("Session tap, combined state", Quartz.kCGSessionEventTap, Quartz.kCGEventSourceStateCombinedSessionState, False),
        ("HID tap, no source", Quartz.kCGHIDEventTap, None, False),
    ]
    for name, tap, state, flags in variants:
        if not roblox.focus(wait_visible=8):
            print("Roblox game screen not visible; aborting")
            return
        time.sleep(0.5)
        a = snap().img
        time.sleep(0.3)
        a2 = snap().img
        key_variant(tap, state, flags)
        time.sleep(0.4)
        b = snap().img
        print(f"{name:42s} idle-noise={diff(a, a2):5.1f}  after-W={diff(a2, b):5.1f}")
        click_home()
        time.sleep(1.2)
    # does a click on Home work? walk first with the best guess, then click and compare
    roblox.focus(wait_visible=8)
    subprocess_open_terminal()


def subprocess_open_terminal():
    import subprocess
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)


if __name__ == "__main__":
    main()
