"""Walk to a pan showing 'CLICK KNOB', then map where hovering lights up green.
Saves debug/knob_frame.png and debug/knob_heat.jpg (no clicks are made)."""
import logging
import os
import subprocess
import sys
import time

import cv2
import numpy as np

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
fr = g.home()
print("click signs from home:", [(k, round(b.cx), round(b.cy), round(b.h)) for k, b in V.click_signs(fr)])


def locate(f):
    ps = [b for k, b in V.click_signs(f) if k == "raspberry"]
    if not ps:
        return None
    b = max(ps, key=lambda b: b.h)
    print(f"  sign at ({b.cx / f.W:.2f},{b.cy / f.H:.2f}) h={b.h / f.H:.3f}")
    return b.cx / f.W, min(0.9, b.cy / f.H + 0.18)


def arrived(f):
    ps = [b for k, b in V.click_signs(f) if k == "raspberry"]
    return bool(ps) and max(b.h for b in ps) >= 0.035 * f.H


got = g.servo(locate, arrived, max_steps=25, search_rotations=0)
fr = g.snap()
print("arrived:", got is not None, "| prompt:", V.find_prompt(fr))
cv2.imwrite(os.path.join(ROOT, "debug", "knob_frame.png"), fr.img)
# hover map over the middle/lower screen (no clicking)
heat = []
step = 0.04
for gy in np.arange(0.30, 0.86, step):
    for gx in np.arange(0.20, 0.84, step):
        x, y = gx * fr.W, gy * fr.H
        win = 90
        crop = lambda im: im[int(y - win):int(y + win), int(x - win):int(x + win)]  # noqa: E731
        base = V.hover_green(crop(g.snap().img), cfg)
        inp.move(*inp.to_points(x, y, fr.W, fr.H))
        time.sleep(0.09)
        after = V.hover_green(crop(g.snap().img), cfg)
        heat.append((gx, gy, after - base))
inp.move(inp.Wp * 0.5, inp.Hp * 0.85)
vis = fr.img.copy()
for gx, gy, d in heat:
    col = (0, 0, 255) if d > 400 else (0, 255, 255) if d > 100 else (120, 120, 120)
    cv2.circle(vis, (int(gx * fr.W), int(gy * fr.H)), 10 if d > 100 else 4, col, -1)
    if d > 100:
        cv2.putText(vis, str(d), (int(gx * fr.W) + 12, int(gy * fr.H)), 0, 0.8, col, 2)
cv2.imwrite(os.path.join(ROOT, "debug", "knob_heat.jpg"), cv2.resize(vis, (1512, 982)))
print("hits:", sorted([h for h in heat if h[2] > 100], key=lambda h: -h[2])[:8])
subprocess.run(["open", "-a", "Terminal"], capture_output=True)
