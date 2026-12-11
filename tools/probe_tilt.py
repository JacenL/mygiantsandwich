"""Reset the tilt (Game._set_tilt: from the top of the game's pitch range, then
fine-tuned on the Collect label or the lever prompt), from a deliberately wrong
tilt too, and check it lands at the standard height both times.

    .venv/bin/python tools/probe_tilt.py [learn]     # learn: forget the learned amount first

Nothing is bought or pressed but Home; only Roblox frames are read (nothing saved).
"""
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import layout as L  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points  # noqa: E402
from sandwich_bot.config import DATA  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
sched = Scheduler(os.path.join(DATA, "state.json"))
g = Game(cfg, inp, ctl, sched, config.load_env(), debug_dir=None)


def report(tag):
    fr = g.snap()
    c = V.find_collect(fr)
    print(f"{tag}: collect={None if c is None else (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4))}"
          f" | learned={sched.learned.get('tilt_from_top_pts')}", flush=True)
    return c


roblox.focus(wait_visible=8)
try:
    if not V.in_game(g.snap()):
        g.recover("probe start")
    g.home(check_view=False, square=False)
    report("before")
    if sys.argv[1:] == ["learn"]:
        sched.learned.pop("tilt_from_top_pts", None)
    t = time.time()
    fr = g._set_tilt()
    print(f"reset took {time.time() - t:.1f}s", flush=True)
    report("after the reset")
    fr = g.align_camera()
    report("after squaring the yaw")
    # again from a deliberately wrong tilt: must land on the same height
    g._drag_tilt(500)
    report("tilted 500 pt down")
    g._set_tilt()
    report("reset again")
    fr = g.snap()
    p = V.find_prompt(fr)
    print("lever prompt y:", None if p is None else round(p.y / fr.H, 4), "(standard", L.PROMPT_Y, ")", flush=True)
    ok = p is not None and abs(p.y / fr.H - L.PROMPT_Y) <= 2 * L.PROMPT_Y_TOL
    print("REPEATABLE" if ok else "NOT REPEATABLE", flush=True)
    g.home()
finally:
    inp.release_all()
    roblox.leave()
