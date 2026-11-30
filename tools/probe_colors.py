"""Sample HSV of the live highlighted pans (holding a raspberry at the same spot)."""
import os, subprocess, sys, time, json
import cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import roblox
from sandwich_bot.capture import snap
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
roblox.focus(wait_visible=8); time.sleep(0.4)
fr = snap()
hsv = cv2.cvtColor(fr.img, cv2.COLOR_BGR2HSV)
out = {}
for name, (x, y) in {"pan1": (1020, 735), "pan2": (1680, 735), "pan3": (2190, 800), "floor": (1700, 1300), "sign": (2370, 650)}.items():
    r = hsv[y - 15:y + 15, x - 30:x + 30].reshape(-1, 3)
    out[name] = np.percentile(r, [10, 50, 90], axis=0).astype(int).tolist()
    print(name, "H", [q[0] for q in out[name]], "S", [q[1] for q in out[name]], "V", [q[2] for q in out[name]])
cv2.imwrite(os.path.join(ROOT, "debug", "live_holding_rasp.png"), fr.img)
subprocess.run(["open", "-a", "Terminal"], capture_output=True)
