"""Typed commands in the bot's Terminal window: r = resume, p = pause, q = quit."""
from __future__ import annotations

import sys
import threading

from .inputs import Controller

HELP = "type  r + Return = resume   p + Return = pause   q + Return = quit"


def start(ctl: Controller) -> threading.Thread:
    def loop():
        for line in sys.stdin:
            cmd = line.strip().lower()
            if cmd in ("r", "resume", "go", "start"):
                ctl.resume()
                print("-> resumed")
            elif cmd in ("p", "pause", "stop"):
                ctl.pause("paused from the Terminal")
                print("-> paused (type r + Return to resume)")
            elif cmd in ("q", "quit", "exit"):
                ctl.stop("quit from the Terminal")
                print("-> quitting")
                return
            elif cmd:
                print(HELP)

    t = threading.Thread(target=loop, daemon=True, name="console")
    t.start()
    return t
