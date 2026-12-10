"""Bring Roblox forward and report what it shows (nothing is saved or clicked)."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sandwich_bot import roblox  # noqa: E402
from sandwich_bot import vision as V  # noqa: E402
from sandwich_bot.capture import snap  # noqa: E402

print("roblox running:", roblox.is_running(), flush=True)
ok = roblox.focus(wait_visible=10)
time.sleep(0.5)
front = roblox.frontmost_is_roblox()
print("focused:", ok, "| frontmost:", front, flush=True)
if front:
    fr = snap()
    if roblox.frontmost_is_roblox():
        c = V.find_collect(fr)
        print("in game:", V.in_game(fr), "| home visible:", V.home_visible(fr),
              "| loading:", V.loading_screen(fr), "| disconnected:", bool(V.disconnected(fr)),
              "| purchase cues:", bool(V.purchase_window(fr)), "| prompt:", V.find_prompt(fr),
              "| floor:", V.floor(fr), "| collect:",
              c and (round(c.x / fr.W, 3), round(c.y / fr.H, 3), round(c.h / fr.H, 4)), flush=True)
        print("top texts:", [b.text for b in fr.text][:25], flush=True)
roblox.leave()
