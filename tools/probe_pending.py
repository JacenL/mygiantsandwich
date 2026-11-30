"""Start any loaded-but-unstarted ground machines (walk to the CLICK sign, click the part)."""
import logging, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox
from sandwich_bot.capture import screen_points
from sandwich_bot.game import Game
from sandwich_bot.inputs import Controller, Inputs
from sandwich_bot.scheduler import Scheduler
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load(); ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"]); inp.focus_check = roblox.frontmost_is_roblox
g = Game(cfg, inp, ctl, Scheduler(os.path.join(ROOT, "state.json")), config.load_env())
roblox.focus(wait_visible=8)
for i in range(3):
    fr = g.home()
    try:
        done = g.finish_pending(fr, floor="ground")
    except Exception as e:
        print("error:", e); done = False
    print("pending started:", done)
    if not done:
        break
g.home()
print("machines:", g.sched.summary(), "| learned:", g.sched.learned)
subprocess.run(["open", "-a", "Terminal"], capture_output=True)
