"""Holding a raspberry at Home: what do the pan detectors see? (saves debug/probe_pans.jpg)"""
import os, subprocess, sys, time
import cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import config, roblox, vision as V
from sandwich_bot.capture import snap
cfg = config.load()
roblox.focus(wait_visible=8); time.sleep(0.5)
fr = snap()
print("holding:", V.holding_food(fr), "| in_game:", V.in_game(fr))
for m in ("toaster", "pan", "board"):
    print(m, "blobs:", [(b.area, b.cx, b.cy) for b in V.green_blobs(fr, m, cfg)][:5],
          "targets:", [(t.blob.area, t.has_sign) for t in V.machine_targets(fr, m, cfg)][:5])
hsv = cv2.cvtColor(fr.img, cv2.COLOR_BGR2HSV)
lo, hi = cfg["highlight_hsv"]["pan"]
m = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
vis = fr.img.copy(); vis[m > 0] = (255, 0, 255)
cv2.imwrite(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "debug", "probe_pans.jpg"),
            np.hstack([cv2.resize(fr.img, (1008, 655)), cv2.resize(vis, (1008, 655))]))
subprocess.run(["open", "-a", "Terminal"], capture_output=True)
