"""Live checks to run with Roblox open (fullscreen, at the lever).

    .venv/bin/python -m sandwich_bot.calibrate test     # read the screen, print + save annotated image
    .venv/bin/python -m sandwich_bot.calibrate input    # check event tagging / auto-pause / F8/F9
    .venv/bin/python -m sandwich_bot.calibrate home     # click Home, confirm the lever prompt
    .venv/bin/python -m sandwich_bot.calibrate camera   # does Right-arrow rotate the camera?
    .venv/bin/python -m sandwich_bot.calibrate lever    # one lever pull + label read
"""
from __future__ import annotations

import os
import sys
import time

import subprocess

import cv2
import numpy as np

from . import config, roblox
from . import vision as V
from .capture import screen_points, snap
from .config import ROOT
from .game import Game
from .inputs import Controller, InputMonitor, Inputs
from .scheduler import Scheduler


def _setup():
    cfg = config.load()
    ctl = Controller()
    inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
    inp.focus_check = roblox.frontmost_is_roblox
    sched = Scheduler(os.path.join(ROOT, "state.json"), cfg["machines_per_type"])
    game = Game(cfg, inp, ctl, sched, config.load_env(), debug_dir=os.path.join(ROOT, "debug"))
    return cfg, ctl, inp, game


def back_to_terminal():
    """Switch back from fullscreen Roblox so the results can be read."""
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)


def beep():
    subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"])


def cmd_test():
    cfg, ctl, inp, game = _setup()
    print("switching to Roblox for a screenshot (nothing is pressed)...")
    roblox.focus()
    time.sleep(1.5)
    roblox_front = roblox.frontmost_is_roblox()
    fr = snap()
    back_to_terminal()
    print(f"frame {fr.W}x{fr.H}  screen points {screen_points()}  roblox was in front={roblox_front}")
    print("in_game:", V.in_game(fr), " floor:", V.floor(fr), " holding:", V.holding_food(fr))
    print("prompt:", V.find_prompt(fr))
    print("label:", V.read_label(fr))
    print("collect:", V.find_collect(fr))
    print("purchase window:", V.purchase_window(fr))
    print("disconnected:", V.disconnected(fr))
    print("ground signs:", [(int(s.x), s.seconds) for s in V.read_signs(fr, tuple(cfg["screen"]["ground_timer_band"]))])
    vis = fr.img.copy()
    for m, col in (("toaster", (255, 0, 255)), ("pan", (255, 255, 0)), ("board", (0, 255, 255))):
        for t in V.machine_targets(fr, m, cfg):
            b = t.blob
            cv2.rectangle(vis, (b.x0, b.y0), (b.x1, b.y1), col, 6)
            cv2.putText(vis, f"{m}{'*' if t.has_sign else ''}", (b.x0, b.y0 - 8), 0, 1.2, col, 3)
    ax, ay = cfg["screen"]["char_anchor"]
    cv2.circle(vis, (int(ax * fr.W), int(ay * fr.H)), 18, (0, 0, 255), 5)
    for r in cfg["screen"]["no_click"]:
        x0, y0, x1, y1 = fr.roi(r)
        cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 0, 255), 3)
    for b in fr.text:
        cv2.rectangle(vis, (int(b.x0), int(b.y0)), (int(b.x1), int(b.y1)), (0, 200, 0), 2)
    os.makedirs(os.path.join(ROOT, "debug"), exist_ok=True)
    out = os.path.join(ROOT, "debug", "calibrate_test.jpg")
    cv2.imwrite(out, cv2.resize(vis, (fr.W // 2, fr.H // 2)))
    print("annotated screenshot:", out)


def cmd_input():
    """Runs entirely in Terminal (Roblox not needed)."""
    cfg, ctl, inp, game = _setup()
    inp.focus_check = None          # this check does not need Roblox in front
    mon = InputMonitor(ctl, inp)
    mon.start()
    mon.ok.wait(3)
    print("1) event tap running:", mon.ok.is_set(), "(should be True)")
    if not mon.ok.is_set():
        print("-> grant Input Monitoring to Terminal (System Settings > Privacy & Security)")
        return
    print("   hands off the keyboard and trackpad for 3 seconds...")
    time.sleep(3)
    ctl.resume()
    x0, y0 = inp.Wp * 0.5, inp.Hp * 0.5
    for i in range(10):             # a few synthetic mouse moves
        inp.move(x0 + i * 4, y0)
        time.sleep(0.03)
    time.sleep(0.5)
    print("2) after the bot's own mouse moves, paused =", ctl.paused.is_set(), "(should be False)")
    ctl.resume()
    beep()
    print("3) NOW touch/move the trackpad (within 10 s)...")
    t = time.time()
    while time.time() - t < 10 and not ctl.paused.is_set():
        time.sleep(0.05)
    print("   your input was detected -> paused =", ctl.paused.is_set(), "(should be True)")
    beep()
    print("4) NOW press fn + F8 to resume (within 10 s)...")
    t = time.time()
    while time.time() - t < 10 and ctl.paused.is_set():
        time.sleep(0.05)
    print("   resumed =", not ctl.paused.is_set(), "(should be True)")


def cmd_home():
    cfg, ctl, inp, game = _setup()
    roblox.focus()
    fr = game.home()
    back_to_terminal()
    print("home OK; prompt:", V.find_prompt(fr), "label:", V.read_label(fr))


def _shift(a: np.ndarray, b: np.ndarray) -> float:
    ga = cv2.cvtColor(cv2.resize(a, (756, 491)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    gb = cv2.cvtColor(cv2.resize(b, (756, 491)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    (dx, dy), _ = cv2.phaseCorrelate(ga, gb)
    return dx


def cmd_camera():
    cfg, ctl, inp, game = _setup()
    roblox.focus()
    game.home()
    a = snap().img
    inp.hold(["right"], 0.35)
    time.sleep(0.4)
    b = snap().img
    print(f"Right-arrow 0.35 s -> image shift {_shift(a, b):+.1f} px (|shift| > 8 means the camera turned)")
    inp.right_drag(120)
    time.sleep(0.4)
    c = snap().img
    print(f"right-drag 120 pt -> image shift {_shift(b, c):+.1f} px")
    game.home()
    back_to_terminal()


def cmd_lever():
    cfg, ctl, inp, game = _setup()
    roblox.focus()
    game.home()
    ok = game.press_e("Pull Lever")
    print("pressed:", ok)
    reads = []
    for i in range(10):
        time.sleep(0.15)
        reads.append(V.read_label(snap()))
    back_to_terminal()
    for i, lab in enumerate(reads):
        print(f"t+{(i + 1) * 0.15:.2f}s label:", lab)


def main():
    cmds = {"test": cmd_test, "input": cmd_input, "home": cmd_home, "camera": cmd_camera, "lever": cmd_lever}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        print(__doc__)
        sys.exit(1)
    cmds[sys.argv[1]]()


if __name__ == "__main__":
    main()
