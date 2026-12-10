"""Top-floor scan with full logging: every timer/free sign read per view, plus a
half-size frame of each view with a short (< 15 min) timer. NO clicks."""
import logging
import os
import subprocess
import sys

import cv2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
g = Game(cfg, inp, ctl, Scheduler(os.path.join(ROOT, "state.json")), config.load_env())
roblox.focus(wait_visible=8)
try:
    g.home()
    g.go_up()
    for i in range(10):
        fr = g.snap()
        signs = V.read_signs(fr, (0, 0.12, 0.885, 0.85))
        desc = [(s.text, s.seconds, round(s.x / fr.W, 3), round(s.y / fr.H, 3)) for s in signs]
        print(f"view {i}: {desc}")
        if any(s.seconds is not None and s.seconds < 900 for s in signs):
            vis = fr.img.copy()
            for s in signs:
                cv2.circle(vis, (int(s.x), int(s.y)), 30, (0, 0, 255) if s.seconds is not None else (0, 255, 0), 6)
            cv2.imwrite(os.path.join(ROOT, "debug", f"topscan_{i}.jpg"), cv2.resize(vis, (fr.W // 2, fr.H // 2)),
                        [cv2.IMWRITE_JPEG_QUALITY, 75])
        g.rotate(1, ms=500)
finally:
    try:
        g.home()
    except Exception as e:  # noqa: BLE001
        print("home failed:", e)
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)
