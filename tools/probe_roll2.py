"""Live check of Game.roll: speed with nothing wanted, then a real roll that must
stop on one of the three foods. Never buys."""
import logging
import os
import sys
import time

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
g.T["roll_trace"] = True
N = int(sys.argv[1]) if len(sys.argv) > 1 else 25
roblox.focus(wait_visible=8)
try:
    g.home()
    t = time.time()
    g.roll(set(), max_pulls=N)
    print(f"SPEED: {N} pulls in {time.time() - t:.1f}s = {(time.time() - t) / N:.2f} s/pull", flush=True)
    t = time.time()
    got = g.roll({"kiwi", "raspberry", "strudel"}, max_pulls=150)
    print(f"REAL ROLL: stopped on {got} after {time.time() - t:.1f}s", flush=True)
    time.sleep(0.5)
    print("pedestal now shows:", V.read_label(g.snap()), flush=True)
finally:
    inp.release_all()
    roblox.leave()
