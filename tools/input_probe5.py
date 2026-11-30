"""Probe 5: what does a Right/Left arrow press do (camera turn vs character move)?"""
import os
import subprocess
import sys
import time

import cv2
import numpy as np
import Quartz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import snap  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)


def key(code, hold):
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(SRC, code, True))
    time.sleep(hold)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(SRC, code, False))


def describe(tag, fr):
    c = V.find_collect(fr)
    p = V.find_prompt(fr)
    print(f"{tag:14s} collect_x={round(c.x / fr.W, 3) if c else None}  prompt={p}")
    im = cv2.resize(fr.img, (1008, 655))
    cv2.putText(im, tag, (10, 30), 0, 0.9, (0, 255, 255), 2)
    return im


def main():
    if not roblox.focus(wait_visible=8):
        print("Roblox not visible")
        return
    time.sleep(0.4)
    ims = [describe("start", snap())]
    key(124, 0.3)               # Right arrow
    time.sleep(0.5)
    ims.append(describe("after RIGHT", snap()))
    key(123, 0.3)               # Left arrow
    time.sleep(0.5)
    ims.append(describe("after LEFT", snap()))
    key(123, 0.3)               # Left again
    time.sleep(0.5)
    ims.append(describe("after LEFT x2", snap()))
    cv2.imwrite(os.path.join(ROOT, "debug", "probe5_sheet.jpg"),
                np.vstack([np.hstack(ims[0:2]), np.hstack(ims[2:4])]), [cv2.IMWRITE_JPEG_QUALITY, 80])
    subprocess.run(["open", "-a", "Terminal"], capture_output=True)


if __name__ == "__main__":
    main()
