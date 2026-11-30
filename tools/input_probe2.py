"""Probe 2: lever hold length and camera-rotation methods (prints view change)."""
import os
import subprocess
import sys
import time

import cv2
import numpy as np
import Quartz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import snap  # noqa: E402

SRC = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
B = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
WP, HP = B.size.width, B.size.height


def diff(a, b):
    h, w = a.shape[:2]
    a = cv2.resize(a[int(0.12 * h):int(0.88 * h), : int(0.88 * w)], (400, 260))
    b = cv2.resize(b[int(0.12 * h):int(0.88 * h), : int(0.88 * w)], (400, 260))
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


def key(code, hold):
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(SRC, code, True))
    time.sleep(hold)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(SRC, code, False))


def mouse(t, x, y, btn, dx=0, dy=0):
    ev = Quartz.CGEventCreateMouseEvent(SRC, t, (x, y), btn)
    if dx or dy:
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaX, int(dx))
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaY, int(dy))
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def click(x, y):
    mouse(Quartz.kCGEventMouseMoved, x, y, Quartz.kCGMouseButtonLeft)
    time.sleep(0.08)
    mouse(Quartz.kCGEventLeftMouseDown, x, y, Quartz.kCGMouseButtonLeft)
    time.sleep(0.08)
    mouse(Quartz.kCGEventLeftMouseUp, x, y, Quartz.kCGMouseButtonLeft)


def home():
    click(0.65 * WP, 0.075 * HP)
    mouse(Quartz.kCGEventMouseMoved, 0.5 * WP, 0.85 * HP, Quartz.kCGMouseButtonLeft)
    time.sleep(1.3)


def drag_fixed(dx_total):      # deltas only, cursor position fixed
    x, y = 0.5 * WP, 0.45 * HP
    mouse(Quartz.kCGEventMouseMoved, x, y, Quartz.kCGMouseButtonRight)
    mouse(Quartz.kCGEventRightMouseDown, x, y, Quartz.kCGMouseButtonRight)
    for i in range(20):
        mouse(Quartz.kCGEventRightMouseDragged, x, y, Quartz.kCGMouseButtonRight, dx_total / 20, 0)
        time.sleep(0.02)
    mouse(Quartz.kCGEventRightMouseUp, x, y, Quartz.kCGMouseButtonRight)


def drag_moving(dx_total):     # cursor actually moves while the button is held
    x0, y = 0.4 * WP, 0.45 * HP
    mouse(Quartz.kCGEventMouseMoved, x0, y, Quartz.kCGMouseButtonRight)
    mouse(Quartz.kCGEventRightMouseDown, x0, y, Quartz.kCGMouseButtonRight)
    for i in range(1, 21):
        mouse(Quartz.kCGEventRightMouseDragged, x0 + dx_total * i / 20, y, Quartz.kCGMouseButtonRight, dx_total / 20, 0)
        time.sleep(0.02)
    mouse(Quartz.kCGEventRightMouseUp, x0 + dx_total, y, Quartz.kCGMouseButtonRight)


def main():
    if not roblox.focus(wait_visible=8):
        print("Roblox not visible")
        return
    home()
    # --- lever hold lengths
    for hold in (0.6, 1.0):
        fr = snap()
        p = V.find_prompt(fr)
        print(f"lever: prompt before = {p}")
        key(14, hold)   # E
        seen = None
        t = time.time()
        while time.time() - t < 2.5:
            lab = V.read_label(snap())
            if lab:
                seen = lab
                break
            time.sleep(0.1)
        print(f"lever hold {hold:.1f}s -> label: {seen}  (after {time.time() - t:.2f}s)")
        time.sleep(0.5)
    # --- camera methods
    tests = [
        ("Right arrow 0.5s", lambda: key(124, 0.5)),
        ("Left arrow 0.5s", lambda: key(123, 0.5)),
        ("period '.' tap", lambda: key(47, 0.1)),
        ("comma ',' tap", lambda: key(43, 0.1)),
        ("right-drag (fixed cursor, deltas)", lambda: drag_fixed(200)),
        ("right-drag (moving cursor)", lambda: drag_moving(200)),
    ]
    for name, fn in tests:
        home()
        a = snap().img
        time.sleep(0.25)
        a2 = snap().img
        fn()
        time.sleep(0.5)
        b = snap().img
        print(f"{name:36s} idle-noise={diff(a, a2):5.1f}  change={diff(a2, b):5.1f}")
    home()
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)


if __name__ == "__main__":
    main()
