"""The bot as a child process of the Sandwicher app.

The child is the app's own executable (``--bot``) in the packaged app, or
``python -m sandwich_bot.bot`` from source; either way macOS credits it to the
app, so the app's permissions (Screen Recording, Accessibility, Input
Monitoring) apply. Three channels:

* stdin   -- one-letter commands: p (pause), r (resume), q (quit), s (send status)
* stdout  -- the bot's log lines
* a pipe  -- JSON status lines (``SANDWICHER_STATUS_FD``, see sandwich_bot/status.py)

Callbacks run on reader threads; the app hands them to its main thread.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time

from ..config import DATA, FROZEN, ROOT


def command(flags: list[str]) -> list[str]:
    if FROZEN:
        return [sys.executable, "--bot", "--app", *flags]
    return [sys.executable, "-u", "-m", "sandwich_bot.bot", "--app", *flags]


def bot_flags(settings: dict, mode: str = "normal", pulls: int = 30) -> list[str]:
    """Command-line flags for the bot from the app's settings and the start mode
    ('normal', 'once': one delivery of each food, 'dry': lever pulls only)."""
    flags = []
    if not settings.get("auto_pause", True):
        flags.append("--no-auto-pause")
    if not (settings["rescue"]["enabled"] and settings["rescue"]["api_key"]):
        flags.append("--no-rescue")
    if settings.get("verbose"):
        flags.append("-v")
    if mode == "once":
        flags.append("--once")
    elif mode == "dry":
        flags += ["--dry-run", "--pulls", str(int(pulls))]
    return flags


class BotProcess:
    def __init__(self, on_log, on_status, on_exit):
        self.on_log = on_log            # (line)
        self.on_status = on_status      # (dict)
        self.on_exit = on_exit          # (exit code)
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self._stop_timers: list[threading.Timer] = []

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc is not None else None

    def start(self, flags: list[str]) -> bool:
        if self.running:
            return False
        r, w = os.pipe()
        env = dict(os.environ)
        env.update({"SANDWICHER_HOME": DATA, "SANDWICHER_STATUS_FD": str(w), "PYTHONUNBUFFERED": "1"})
        try:
            self.proc = subprocess.Popen(
                command(flags), cwd=ROOT if not FROZEN else DATA, env=env, pass_fds=(w,),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, start_new_session=True)
        except OSError as e:
            os.close(r)
            os.close(w)
            self.on_log(f"could not start the bot: {e}")
            return False
        os.close(w)
        self.started_at = time.time()
        proc = self.proc
        threading.Thread(target=self._read_log, args=(proc,), daemon=True, name="bot-log").start()
        threading.Thread(target=self._read_status, args=(r,), daemon=True, name="bot-status").start()
        return True

    def _read_log(self, proc):
        try:
            for line in proc.stdout:
                self.on_log(line.rstrip("\n"))
        except (OSError, ValueError):
            pass
        code = proc.wait()
        for t in self._stop_timers:
            t.cancel()
        self._stop_timers = []
        self.on_exit(code)

    def _read_status(self, fd: int):
        buf = b""
        try:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        self.on_status(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass
        finally:
            os.close(fd)

    def send(self, cmd: str):
        proc = self.proc
        if proc is not None and proc.poll() is None and proc.stdin:
            try:
                proc.stdin.write(cmd + "\n")
                proc.stdin.flush()
            except (OSError, ValueError):
                pass

    def stop(self, grace_s: float = 12.0):
        """Ask the bot to quit (it lets go of every key and saves); then insist."""
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        self.send("q")

        def escalate(sig):
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    pass
        for delay, sig in ((grace_s, signal.SIGINT), (grace_s + 5, signal.SIGTERM), (grace_s + 10, signal.SIGKILL)):
            t = threading.Timer(delay, escalate, args=(sig,))
            t.daemon = True
            t.start()
            self._stop_timers.append(t)

    def kill_now(self):
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
