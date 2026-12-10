"""Commands on the bot's standard input: r = resume, p = pause, q = quit
(typed in its Terminal window, or sent by the Sandwicher app)."""
from __future__ import annotations

import sys
import threading

from .inputs import Controller

HELP = "type  r + Return = resume   p + Return = pause   q + Return = quit"


def start(ctl: Controller, source: str = "the Terminal", on_status=None) -> threading.Thread:
    def loop():
        for line in sys.stdin:
            cmd = line.strip().lower()
            if cmd in ("r", "resume", "go", "start"):
                ctl.resume()
                print("-> resumed", flush=True)
            elif cmd in ("p", "pause", "stop"):
                ctl.pause(f"paused from {source}")
                print("-> paused", flush=True)
            elif cmd in ("q", "quit", "exit"):
                ctl.stop(f"stopped from {source}")
                print("-> quitting", flush=True)
                return
            elif cmd == "s" and on_status is not None:
                on_status()
            elif cmd:
                print(HELP, flush=True)

    t = threading.Thread(target=loop, daemon=True, name="console")
    t.start()
    return t
