"""Probe 3: frames around an E press at the lever (saved to debug/)."""
import os
import subprocess
import sys
import time

import cv2
import Quartz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import roblox  # noqa: E402
from sandwich_bot.capture import snap  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
B = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())


def post_key(code, down):
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(SRC, code, down))


def save(img, tag):
    cv2.imwrite(os.path.join(ROOT, "debug", f"probe3_{tag}.jpg"), cv2.resize(img, (1008, 655)),
                [cv2.IMWRITE_JPEG_QUALITY, 80])


def main():
    if not roblox.focus(wait_visible=8):
        print("Roblox not visible")
        return
    time.sleep(0.5)
    save(snap().img, "0_before")
    post_key(14, True)
    t0 = time.time()
    time.sleep(0.3)
    save(snap().img, "1_holding_0.3s")
    time.sleep(0.4)
    post_key(14, False)
    for i, dt in enumerate((0.2, 0.6, 1.2)):
        while time.time() - t0 < 0.7 + dt:
            time.sleep(0.02)
        save(snap().img, f"{i + 2}_after_{dt}s")
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)
    print("saved frames")


if __name__ == "__main__":
    main()
