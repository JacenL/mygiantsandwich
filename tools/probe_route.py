"""Live route exploration: run move scripts from Home and record where they end.

Usage: probe_route.py            (scripts from debug/probe_route/scripts.txt, one per line)
A script is ';'-separated steps:
  home                 teleport to the lever and square the camera on the plate
  zoom                 hold I (zoom in to the game's limit)
  w 0.8 / wa 0.5 / ... hold those keys together for that many seconds
  left 0.3 / right 0.3 turn the camera with the arrow keys
  shot NAME            save a half-size Roblox frame as debug/probe_route/NAME.jpg
  look                 print the prompt and the large signs in view
Never presses E and never clicks anything but the Home button.
"""
import logging
import os
import sys
import time

import cv2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points, snap  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "debug", "probe_route")
os.makedirs(OUT, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
g = Game(cfg, inp, ctl, Scheduler(os.path.join(ROOT, "state.json")), config.load_env())
KEYS = {"w", "a", "s", "d"}


def drag_at(dx, dy, x=0.70, y=0.62):
    """Right-drag starting at (x, y) of the screen, away from the prompt panel."""
    import Quartz
    cx, cy = inp.Wp * x, inp.Hp * y
    inp.move(cx, cy)
    time.sleep(0.05)
    src = inp._src
    inp._post(Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseDown, (cx, cy), Quartz.kCGMouseButtonRight), ("rdown",))
    steps = max(12, int(max(abs(dx), abs(dy)) // 10))
    try:
        for _ in range(steps):
            ev = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseDragged, (cx, cy), Quartz.kCGMouseButtonRight)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaX, int(round(dx / steps)))
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaY, int(round(dy / steps)))
            inp._post(ev, ("rdrag",))
            time.sleep(0.015)
    finally:
        inp._post(Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseUp, (cx, cy), Quartz.kCGMouseButtonRight), ("rup",))
    inp.move(inp.Wp * 0.5, inp.Hp * 0.85)
    time.sleep(0.3)


def look(tag=""):
    time.sleep(0.35)
    fr = snap()
    p = V.find_prompt(fr)
    signs = [b for b in fr.ocr((0.0, 0.11, 0.885, 0.9)) if b.h >= 0.012 * fr.H and len(b.text) >= 3]
    signs.sort(key=lambda b: -b.h)
    c = V.find_collect(fr)
    print(f"  LOOK {tag}: prompt={p} at {None if p is None else (round(p.x / fr.W, 3), round(p.y / fr.H, 3))} "
          f"| collect={c and (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4))} "
          f"| signs: " + ", ".join(f"{b.text!r}@({b.cx / fr.W:.2f},{b.cy / fr.H:.2f},h{b.h / fr.H:.3f})"
                                    for b in signs[:6]), flush=True)
    return fr


def run(script):
    print(f"SCRIPT: {script}", flush=True)
    for step in [s.strip() for s in script.split(";") if s.strip()]:
        parts = step.split()
        cmd = parts[0]
        if cmd == "home":
            g.home()
        elif cmd == "zoom":
            inp.hold(["i"], 0.8)
            time.sleep(0.3)
        elif cmd == "look":
            look(parts[1] if len(parts) > 1 else "")
        elif cmd == "shot":
            fr = look(parts[1])
            if roblox.frontmost_is_roblox() and V.home_visible(fr):
                cv2.imwrite(os.path.join(OUT, parts[1] + ".jpg"), cv2.resize(fr.img, (fr.W // 2, fr.H // 2)),
                            [cv2.IMWRITE_JPEG_QUALITY, 70])
        elif cmd in ("left", "right"):
            inp.hold([cmd], float(parts[1]))
        elif set(cmd) <= KEYS:
            t = time.time()
            inp.hold(list(cmd), float(parts[1]))
            print(f"  moved {cmd} {float(parts[1]):.2f}s (took {time.time() - t:.2f}s)", flush=True)
        elif cmd == "rdrag":
            x = float(parts[3]) if len(parts) > 3 else 0.70
            y = float(parts[4]) if len(parts) > 4 else 0.62
            drag_at(float(parts[1]), float(parts[2]), x, y)
            time.sleep(0.3)
            fr = snap()
            c = V.find_collect(fr)
            print(f"  after rdrag {parts[1:]}: collect={c and (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4))}", flush=True)
        elif cmd == "out":
            inp.hold(["o"], float(parts[1]))
            time.sleep(0.3)
        elif cmd == "pitchscan":
            # drag up in steps of N points and report where the Collect label sits
            n, k = float(parts[1]), int(parts[2])
            for i in range(k):
                drag_at(0, -n)
                inp.move(inp.Wp * 0.5, inp.Hp * 0.85)
                time.sleep(0.45)
                fr = snap()
                c = V.find_collect(fr)
                print(f"  pitch up {n * (i + 1):.0f}pt: collect={c and (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4))}",
                      flush=True)
        elif cmd == "pitchto":
            # closed loop: Collect label y -> target (about 0.0007 of the screen height per point)
            target = float(parts[1])
            for i in range(8):
                fr = snap()
                c = V.find_collect(fr)
                if c is None:
                    print("  pitchto: no Collect label", flush=True)
                    break
                y = c.y / fr.H
                print(f"  pitchto {i}: collect y={y:.3f}", flush=True)
                if abs(y - target) <= 0.012:
                    break
                drag_at(0, max(-300, min(300, (y - target) / 0.0007)))
                time.sleep(0.3)
        elif cmd == "wait":
            time.sleep(float(parts[1]))
        else:
            print("  unknown step", step, flush=True)


roblox.focus(wait_visible=8)
try:
    with open(os.path.join(OUT, "scripts.txt")) as f:
        scripts = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    for sc in scripts:
        run(sc)
finally:
    inp.release_all()
    roblox.leave()
