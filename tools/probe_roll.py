"""Time the lever: how fast can pulls go? Pulls only (never buys).

For each E-hold length, pulls the lever several times and times:
  press  = key down -> key up (includes the prompt check)
  label  = key down -> the new food label is readable
  cycle  = one pull start -> next pull start
Also saves debug/roll_strip.jpg: the label area every read during one pull
(small crops of the Roblox frame only).
"""
import logging
import os
import statistics as st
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
HOLDS = [float(a) for a in sys.argv[1:]] or [0.35, 0.15, 0.06]
N = 12
STRIP = (0.33, 0.10, 0.67, 0.42)


def crop(fr):
    x0, y0, x1, y1 = STRIP
    c = fr.img[int(y0 * fr.H):int(y1 * fr.H), int(x0 * fr.W):int(x1 * fr.W)]
    return cv2.resize(c, (c.shape[1] // 3, c.shape[0] // 3))


roblox.focus(wait_visible=8)
results = {}
strip = []
try:
    fr = g.home()
    lab = V.read_label(fr)
    prev = lab.name if lab else None
    for hold in HOLDS:
        g.T["lever_hold_s"] = hold
        rows = []
        for i in range(N):
            t0 = time.time()
            if not g.press_e("Pull Lever"):
                print(f"hold {hold}: no Pull Lever prompt; going home")
                g.home()
                continue
            t_up = time.time()
            t_new = None
            reads = []
            while time.time() - t0 < 3.0:
                f = g.snap()
                lab = V.read_label(f)
                now = time.time()
                reads.append((now - t0, lab.name if lab else None))
                if hold == HOLDS[0] and i == 2:
                    strip.append((now - t0, crop(f)))
                if lab and lab.rarity and lab.name != prev:
                    t_new = now
                    prev = lab.name
                    break
            rows.append((t_up - t0, (t_new - t0) if t_new else None, t0))
            seq = " ".join(f"{t:.2f}:{(n or '-')[:10]}" for t, n in reads[:12])
            print(f"hold {hold:.2f} pull {i + 1:2d}: press {t_up - t0:.2f}s  label "
                  f"{(t_new - t0) if t_new else float('nan'):.2f}s | {seq}", flush=True)
        results[hold] = rows
    print("\nsummary (median seconds):")
    for hold, rows in results.items():
        got = [r for r in rows if r[1] is not None]
        cyc = [b[2] - a[2] for a, b in zip(rows, rows[1:])]
        if got:
            print(f"  hold {hold:.2f}: new label {len(got)}/{len(rows)} | press {st.median(r[0] for r in got):.2f}"
                  f" | label after {st.median(r[1] for r in got):.2f} (min {min(r[1] for r in got):.2f})"
                  f" | cycle {st.median(cyc) if cyc else float('nan'):.2f}")
        else:
            print(f"  hold {hold:.2f}: no new labels seen ({len(rows)} pulls)")
    if strip:
        tiles = []
        for t, c in strip[:16]:
            c = c.copy()
            cv2.putText(c, f"{t:.2f}s", (8, 30), 0, 1.0, (0, 0, 255), 2)
            tiles.append(c)
        while len(tiles) % 4:
            tiles.append(np.zeros_like(tiles[0]))
        grid = np.vstack([np.hstack(tiles[k:k + 4]) for k in range(0, len(tiles), 4)])
        cv2.imwrite(os.path.join(ROOT, "debug", "roll_strip.jpg"), grid, [cv2.IMWRITE_JPEG_QUALITY, 80])
finally:
    inp.release_all()
    roblox.leave()
