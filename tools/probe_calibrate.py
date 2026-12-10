"""Live calibration of the plot layout (no food bought, E never pressed).

Steps (pick with argv: any of view toasters pans top routes pending; default: all):
  view      reset the camera to the standard view and report it
  toasters  read the toaster row from the left hub (Game.scan_row)
  pans      at the right hub, report the screens seen at several camera turns
  top       upstairs, report the screens seen at 8 turns round the circle
  routes    learn the routes to running toasters (they stop at 'Finish Food', never pressed)
  pending   start toasters loaded but never started ('CLICK LEVER')
Saves half-size Roblox frames to debug/probe_cal/.
"""
import logging
import os
import sys
import time

import cv2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import layout as L  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points  # noqa: E402
from sandwich_bot.game import Game, MachineBusy  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "debug", "probe_cal")
os.makedirs(OUT, exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
sched = Scheduler(os.path.join(ROOT, "state.json"))
g = Game(cfg, inp, ctl, sched, config.load_env(), debug_dir=os.path.join(ROOT, "debug"))
STEPS = sys.argv[1:] or ["view", "toasters", "pans", "top", "routes", "pending"]


def save(fr, name):
    if g.is_roblox(fr):
        cv2.imwrite(os.path.join(OUT, name + ".jpg"), cv2.resize(fr.img, (fr.W // 2, fr.H // 2)),
                    [cv2.IMWRITE_JPEG_QUALITY, 72])


def show(fr, tag):
    signs = V.machine_signs(fr, (0.0, 0.11, 0.885, 0.75), min_h=L.ROW_MIN_H)
    print(f"  {tag}: " + ", ".join(f"{s.text!r}={s.kind[0]}@({s.x / fr.W:.3f},{s.y / fr.H:.3f},h{s.h / fr.H:.3f})"
                                   for s in signs), flush=True)
    save(fr, tag)


roblox.focus(wait_visible=8)
try:
    fr = g.snap()
    if not V.in_game(fr):
        print("not in game (", V.disconnected(fr), "): recovering first", flush=True)
        g.recover("calibration start")
    if "view" in STEPS:
        t = time.time()
        fr = g.normalize_camera("calibration")
        c = V.find_collect(fr)
        print(f"VIEW: standard view in {time.time() - t:.1f}s; collect="
              f"{c and (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4))}", flush=True)
        save(fr, "view_home")
    if "toasters" in STEPS:
        for rep in range(3):
            t = time.time()
            got = g.scan_row("toaster")
            fr = g.snap()
            print(f"TOASTERS #{rep + 1} ({time.time() - t:.1f}s): " + ", ".join(
                f"{k + 1}:{s.text!r}@{s.x / fr.W:.3f}/h{s.h / fr.H:.3f}" for k, s in sorted(got.items())), flush=True)
            print("  slots:", sched.summary(), "| pending:", g.pending["toaster"],
                  "| yaw pts/x:", sched.learned.get("yaw_pts_per_x"), flush=True)
            save(fr, f"toaster_row_{rep + 1}")
    if "pans_row" in STEPS:
        t = time.time()
        got = g.scan_row("pan")
        print(f"PANS ROW ({time.time() - t:.1f}s): {got}", flush=True)
        print("  slots:", sched.summary(), flush=True)
    if "pans" in STEPS:
        g.to_hub("pan")
        time.sleep(0.3)
        total = 0
        for step in (0, 80, 40, 40, 40, 40, 40):
            g.yaw_drag(step)
            total += step
            time.sleep(0.3)
            show(g.snap(), f"pans_drag_{total:+d}")
    if "top" in STEPS:
        g.home()
        g.go_up()
        time.sleep(0.4)
        total = 0
        for i in range(12):
            show(g.snap(), f"top_drag_{total:+d}")
            g.yaw_drag(180)
            total += 180
            time.sleep(0.3)
        g.home()
    if "routes" in STEPS:
        now = time.time()
        for k in range(sched.n):
            r = sched.slots["toaster"][k]
            if r is None or r <= now + 60 or k in g.pending["toaster"]:
                continue                      # free/unknown/loaded: no prompt to stop at without food
            t = time.time()
            fr, p = g.go_to_machine("toaster", k)
            print(f"ROUTE toaster {k + 1}: prompt={p} in {time.time() - t:.1f}s; "
                  f"learned={g._routes('toaster').get(str(k))}", flush=True)
            save(fr, f"route_toaster_{k + 1}")
        # replay each learned route once: must end at the same prompt
        for k, r in sorted(g._routes("toaster").items()):
            fr, p = g.go_to_machine("toaster", int(k))
            print(f"REPLAY toaster {int(k) + 1}: prompt={p} (route {r})", flush=True)
            save(fr, f"replay_toaster_{int(k) + 1}")
    if "pending" in STEPS:
        if not g.pending["toaster"]:
            g.scan_row("toaster")
        print("PENDING toasters:", sorted(k + 1 for k in g.pending["toaster"]), flush=True)
        g.start_pending_row("toaster")
        print("  after:", sched.summary(), "| pending:", g.pending["toaster"], flush=True)
    g.home()
finally:
    inp.release_all()
    roblox.leave()
