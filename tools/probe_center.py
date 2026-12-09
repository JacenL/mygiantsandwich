"""Walk to a pan showing 'CLICK KNOB', turn the camera (arrow keys) so that sign
is centred, then map where hovering lights up green. NO clicks are made.

Saves (Roblox frames only, half size):
  debug/center_A.jpg     view on arrival (before turning)
  debug/center_B.jpg     view after centring the sign
  debug/center_heat.jpg  hover map on the centred view
"""
import logging
import os
import subprocess
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox  # noqa: E402
from sandwich_bot import textmatch as tm  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import screen_points  # noqa: E402
from sandwich_bot.game import Game  # noqa: E402
from sandwich_bot.inputs import Controller, Inputs  # noqa: E402
from sandwich_bot.scheduler import Scheduler  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "debug")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
cfg = config.load()
ctl = Controller()
inp = Inputs(ctl, screen_points(), cfg["screen"]["no_click"])
inp.focus_check = roblox.frontmost_is_roblox
g = Game(cfg, inp, ctl, Scheduler(os.path.join(ROOT, "state.json")), config.load_env())
lo, hi = (np.array(v, np.uint8) for v in cfg["hover_hsv"])
MODE = sys.argv[1] if len(sys.argv) > 1 else "map"


def save(fr, name, marks=()):
    vis = fr.img.copy()
    for x, y, col, r, txt in marks:
        cv2.circle(vis, (int(x), int(y)), r, col, -1)
        if txt:
            cv2.putText(vis, txt, (int(x) + r + 4, int(y) + 8), 0, 0.9, col, 2)
    cv2.imwrite(os.path.join(OUT, name), cv2.resize(vis, (fr.W // 2, fr.H // 2)), [cv2.IMWRITE_JPEG_QUALITY, 82])


def knob_signs(f, full=False):
    boxes = f.ocr((0.0, 0.12, 0.885, 0.75)) if full else f.text
    # a clear 'CLICK KNOB' read only (the flag text merges with a half-hidden 'NOB')
    return [b for b in boxes if tm.ratio(b.text, "CLICK KNOB") >= 0.75]


def best(f, full=False):
    ks = knob_signs(f) or (knob_signs(f, True) if full else [])
    return max(ks, key=lambda b: b.h) if ks else None


def desc(b, f):
    return None if b is None else f"'{b.text}' at ({b.cx / f.W:.3f},{b.cy / f.H:.3f}) h={b.h / f.H:.4f}"


def green(img):
    return cv2.inRange(cv2.cvtColor(img, cv2.COLOR_BGR2HSV), lo, hi) > 0


def park():
    inp.move(inp.Wp * 0.30, inp.Hp * 0.80)


roblox.focus(wait_visible=8)
try:
    fr = g.home()
    b = best(fr, full=True)
    print("knob sign from home:", desc(b, fr))
    for i in range(5):          # hidden behind the flag/sandwich: step right until it shows
        if b is not None:
            break
        inp.hold(["d"], 0.3)
        time.sleep(0.35)
        fr = g.snap()
        b = best(fr, full=True)
        print(f"after {i + 1} step(s) right:", desc(b, fr))

    def locate(f):
        s = best(f)
        return None if s is None else (s.cx / f.W, min(0.9, s.cy / f.H + 0.18))

    def arrived(f):
        s = best(f)
        return s is not None and s.h >= 0.035 * f.H

    got = g.servo(locate, arrived, max_steps=25, search_rotations=0)
    fr = g.snap()
    b = best(fr, full=True)
    print("arrived:", got is not None, "| sign:", desc(b, fr))
    save(fr, "center_A.jpg", [(b.cx, b.cy, (0, 0, 255), 14, "sign")] if b else [])

    def sx(f):
        s = best(f)
        return None if s is None else s.cx / f.W

    fr, ok = g.center_on(sx, what="knob sign", target=0.5)
    time.sleep(0.3)
    fr = g.snap()
    b = best(fr, full=True)
    print("centred:", ok, "| sign:", desc(b, fr))
    save(fr, "center_B.jpg", [(b.cx, b.cy, (0, 0, 255), 14, "sign")] if b else [])

    W, H = fr.W, fr.H
    if MODE == "click":
        parts = V.green_parts(fr, cfg)
        for p in parts:
            rel = f" rel sign ({(p.cx - b.cx) / b.h:+.1f},{(p.cy - b.cy) / b.h:+.1f}) h" if b else ""
            print(f"  green part at ({p.cx / W:.3f},{p.cy / H:.3f}) area {p.area / (W * H):.4f}{rel}")
        below = [p for p in parts if b is None or p.cy > b.cy + b.h]
        save(fr, "center_parts.jpg", [(p.cx, p.cy, (255, 0, 255), 12, f"{p.area / (W * H):.3f}") for p in parts]
             + ([(b.cx, b.cy, (0, 0, 255), 14, "sign")] if b else []))
        if not below or b is None:
            print("no green part below the sign -- not clicking")
        else:
            p = min(below, key=lambda p: abs(p.cx - b.cx) + 0.5 * abs(p.cy - b.cy))
            vals = []
            for i in range(8):                 # does it pulse? (mean V inside the part's box)
                c = cv2.cvtColor(g.snap().img[p.y0:p.y1, p.x0:p.x1], cv2.COLOR_BGR2HSV).reshape(-1, 3)
                vals.append(f"H{np.median(c[:, 0]):.0f}/V{np.median(c[:, 2]):.0f}")
                time.sleep(0.2)
            print("  part colour over ~2.4s:", " ".join(vals))
            print(f"clicking green part at ({p.cx / W:.3f},{p.cy / H:.3f})")
            g.guard()
            inp.click(*inp.to_points(p.cx, p.cy, W, H))
            park()
            roi = tuple(max(0.0, min(1.0, v)) for v in
                        ((b.cx - 5 * b.h) / W, (b.cy - 2 * b.h) / H, (b.cx + 5 * b.h) / W, (b.cy + 2 * b.h) / H))
            t0 = time.time()
            for wait in (0.5, 0.5, 0.7, 1.0, 1.5):
                time.sleep(wait)
                f2 = g.snap()
                txt = [bx.text for bx in f2.ocr(roi)]
                print(f"  t+{time.time() - t0:.1f}s sign area reads {txt} | green parts {len(V.green_parts(f2, cfg))}")
            save(f2, "center_after.jpg", [])
        raise SystemExit

    # ---- hover map (no clicks): single parked baseline per row, gain = new green pixels
    rows = []
    win = 130
    for gy in np.arange(0.30, 0.86, 0.045):
        park()
        time.sleep(0.15)
        base = green(g.snap().img)
        for gx in np.arange(0.20, 0.85, 0.04):
            x, y = gx * W, gy * H
            if inp.in_no_click(gx, gy):
                continue
            inp.move(*inp.to_points(x, y, W, H))
            time.sleep(0.1)
            gain = green(g.snap().img) & ~base
            gain[: int(0.11 * H)] = False
            local = int(gain[int(max(0, y - win)):int(y + win), int(max(0, x - win)):int(x + win)].sum())
            tot = int(gain.sum())
            if tot > 300:
                ys, xs = np.nonzero(gain)
                cx, cy = float(xs.mean()), float(ys.mean())
            else:
                cx = cy = None
            rows.append((gx, gy, local, tot, cx, cy))
    park()

    marks = []
    for gx, gy, local, tot, cx, cy in rows:
        col = (0, 0, 255) if local > 400 else (0, 255, 255) if local > 100 else (140, 140, 140)
        marks.append((gx * W, gy * H, col, 10 if local > 100 else 4, str(local) if local > 100 else ""))
        if local > 400 and cx is not None:
            marks.append((cx, cy, (255, 0, 255), 6, ""))
    if b is not None:
        marks.append((b.cx, b.cy, (255, 0, 0), 14, "sign"))
    save(fr, "center_heat.jpg", marks)

    hits = sorted([r for r in rows if r[2] > 400], key=lambda r: -r[2])
    print(f"{len(rows)} points, {len(hits)} hover hits")
    for gx, gy, local, tot, cx, cy in hits[:25]:
        rel = ""
        if b is not None:
            rel = f" | rel sign ({(gx * W - b.cx) / b.h:+.1f},{(gy * H - b.cy) / b.h:+.1f}) h"
        gc = f" glow at ({cx / W:.3f},{cy / H:.3f})" if cx is not None else ""
        print(f"  hover ({gx:.2f},{gy:.2f}) local+{local} total+{tot}{gc}{rel}")
finally:
    try:
        park()
        g.home()
    except Exception as e:  # noqa: BLE001
        print("home failed:", e)
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)
