"""Sweep the tilt from the top of the pitch range and print where the 'Pull Lever'
prompt and the Collect label sit at each step (at Home; nothing pressed but Home).

    .venv/bin/python tools/probe_tilt_sweep.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import layout as L  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points  # noqa: E402
from sandwich_bot.config import DATA  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
g = Game(cfg, inp, ctl, Scheduler(os.path.join(DATA, "state.json")), config.load_env(), debug_dir=None)
roblox.focus(wait_visible=8)
try:
    g.home(check_view=False, square=False)
    fr = g._drag_tilt(L.TILT_TOP_PTS, fast=True)
    down = 0
    rows = []
    while down <= 2400:
        p = V.find_prompt(fr)
        c = V.find_collect(fr)
        lab = V.read_label(fr, V.ROLL_LABEL_ROI, scale=0.5)
        rows.append((down, None if p is None else round(p.y / fr.H, 4), None if c is None else round(c.y / fr.H, 4),
                     None if lab is None else (lab.name, round(lab.cy / fr.H, 3))))
        print(f"down {down:5d}: prompt {rows[-1][1]}  collect {rows[-1][2]}  label {rows[-1][3]}", flush=True)
        fr = g._drag_tilt(100)
        down += 100
    g._drag_tilt(L.TILT_TOP_PTS, fast=True)
finally:
    inp.release_all()
    roblox.leave()
