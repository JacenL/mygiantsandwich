"""Rejoin the private server (the bot's own recovery path), then report the view."""
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points, snap  # noqa: E402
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
try:
    g.rejoin()
    fr = snap()
    c = V.find_collect(fr)
    print("in game:", V.in_game(fr), "| prompt:", V.find_prompt(fr), "| collect:",
          c and (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4)), flush=True)
finally:
    inp.release_all()
    roblox.leave()
