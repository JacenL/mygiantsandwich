"""Live check: which inputs change the camera's pitch, zoom and yaw, and by how much.

Never presses E and never clicks anything but the Home button. Each step sends one
input, waits for the camera to settle, and measures:
  * the 'Collect' label over the plate: x, y and text height (height = zoom),
  * the whole view's shift against the previous step (phase correlation).
Saves half-size Roblox frames (only while Roblox is in front) to debug/probe_cam/.
"""
import logging
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points, snap  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "debug", "probe_cam")
os.makedirs(OUT, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
g = Game(cfg, inp, ctl, Scheduler(os.path.join(ROOT, "state.json")), config.load_env())


def small_gray(fr):
    g_ = cv2.cvtColor(fr.img, cv2.COLOR_BGR2GRAY)
    h, w = g_.shape
    g_ = g_[int(0.12 * h):int(0.88 * h), :int(0.86 * w)]
    return cv2.resize(g_, (g_.shape[1] // 4, g_.shape[0] // 4)).astype(np.float32)


def measure(fr):
    c = V.find_collect(fr)
    p = V.find_prompt(fr)
    return {
        "collect": None if c is None else (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4)),
        "prompt": None if p is None else p.action,
    }


prev = None
step_no = 0


def shot(name):
    global prev, step_no
    time.sleep(0.6)
    fr = snap()
    m = measure(fr)
    shift = None
    sg = small_gray(fr)
    if prev is not None:
        (dx, dy), resp = cv2.phaseCorrelate(prev, sg)
        shift = (round(dx * 4 / fr.W, 3), round(dy * 4 / fr.H, 3), round(resp, 2))
    prev = sg
    if roblox.frontmost_is_roblox() and V.home_visible(fr):
        cv2.imwrite(os.path.join(OUT, f"{step_no:02d}_{name}.jpg"),
                    cv2.resize(fr.img, (fr.W // 2, fr.H // 2)), [cv2.IMWRITE_JPEG_QUALITY, 70])
    print(f"STEP {step_no:02d} {name:26s} collect(x,y,h)={m['collect']} prompt={m['prompt']} "
          f"view shift(dx,dy,conf)={shift}", flush=True)
    step_no += 1
    return m


def drag_moving(dx, dy, steps=12):
    """Right-drag that also moves the cursor location (some apps read positions, not deltas)."""
    import Quartz
    ctl.check()
    cx, cy = inp.Wp * 0.5, inp.Hp * 0.45
    inp.move(cx, cy)
    src = inp._src
    down = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseDown, (cx, cy), Quartz.kCGMouseButtonRight)
    inp._post(down, ("rdown", round(cx), round(cy)))
    x, y = cx, cy
    try:
        for _ in range(steps):
            x += dx / steps
            y += dy / steps
            ev = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseDragged, (x, y), Quartz.kCGMouseButtonRight)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaX, int(round(dx / steps)))
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaY, int(round(dy / steps)))
            inp._post(ev, ("rdrag", round(dx / steps), round(dy / steps)))
            time.sleep(0.015)
    finally:
        up = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseUp, (x, y), Quartz.kCGMouseButtonRight)
        inp._post(up, ("rup", round(x), round(y)))
    inp.move(inp.Wp * 0.5, inp.Hp * 0.85)


roblox.focus(wait_visible=8)
try:
    g.home()
    inp.move(inp.Wp * 0.5, inp.Hp * 0.85)
    shot("baseline")
    inp.hold(["pagedown"], 0.3); shot("pagedown 0.3s")
    inp.hold(["pageup"], 0.6); shot("pageup 0.6s")
    inp.hold(["pagedown"], 0.3); shot("pagedown 0.3s (back?)")
    inp.hold(["o"], 0.3); shot("o 0.3s")
    inp.hold(["i"], 0.6); shot("i 0.6s")
    inp.hold(["o"], 0.3); shot("o 0.3s (back?)")
    inp.scroll(-3); shot("scroll -3")
    inp.scroll(3); shot("scroll +3 (back?)")
    inp.right_drag(0, 120); inp.move(inp.Wp * 0.5, inp.Hp * 0.85); shot("rdrag dy+120 (deltas)")
    inp.right_drag(0, -120); inp.move(inp.Wp * 0.5, inp.Hp * 0.85); shot("rdrag dy-120 (back?)")
    drag_moving(0, 120); shot("rdrag dy+120 (moving)")
    drag_moving(0, -120); shot("rdrag dy-120 moving (back?)")
    drag_moving(120, 0); shot("rdrag dx+120 (moving)")
    drag_moving(-120, 0); shot("rdrag dx-120 moving (back?)")
    inp.hold(["right"], 0.5); shot("right arrow 0.5s")
    inp.hold(["left"], 0.5); shot("left arrow 0.5s (back?)")
    g.home()
    shot("home again")
finally:
    inp.release_all()
    roblox.leave()
