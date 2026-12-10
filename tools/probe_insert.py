"""Replay the learned route to a machine while holding its food, press E on
'Insert' (the only key ever pressed) and save frames around it."""
import logging
import os
import sys
import time

import cv2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "debug", "probe_ins")
os.makedirs(OUT, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
sched = Scheduler(os.path.join(ROOT, "state.json"))
g = Game(cfg, inp, ctl, sched, config.load_env())
machine, k = (sys.argv[1], int(sys.argv[2])) if len(sys.argv) > 2 else ("pan", 0)


def save(fr, name):
    if g.is_roblox(fr):
        cv2.imwrite(os.path.join(OUT, name + ".jpg"), cv2.resize(fr.img, (fr.W // 2, fr.H // 2)),
                    [cv2.IMWRITE_JPEG_QUALITY, 75])


roblox.focus(wait_visible=8)
try:
    print("route:", g._routes(machine).get(str(k)), flush=True)
    fr, p = g.go_to_machine(machine, k)
    print("arrived: prompt", p, "at", p and (round(p.x / fr.W, 3), round(p.y / fr.H, 3)),
          "| holding", V.holding_food(fr), flush=True)
    save(fr, "1_arrived")
    ok = g.press_e("Insert")
    print("pressed E:", ok, flush=True)
    for i, w in enumerate((0.15, 0.3, 0.5, 1.0)):
        time.sleep(w)
        f = g.snap()
        print(f"  +{w}s: holding={V.holding_food(f)} prompt={V.find_prompt(f)}", flush=True)
        save(f, f"2_after_e_{i}")
finally:
    inp.release_all()
    roblox.leave()
