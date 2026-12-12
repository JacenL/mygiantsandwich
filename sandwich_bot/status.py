"""Live status for the Sandwicher app.

The app starts the bot with ``SANDWICHER_STATUS_FD`` naming the write end of a
pipe. The bot writes one JSON object per line to it:

* a *snapshot* (no ``event`` key) whenever something changes: the bot's state,
  what it is doing, what it holds, every machine's timer, loaded machines,
  learned routes and the counters;
* an *event* (``{"event": "delivered", ...}``) for things worth listing in the
  app's activity feed, and ``notify`` for messages meant for the user.

Without that variable everything here is a no-op, so the bot runs the same from
a terminal. Writing never blocks the bot: a writer thread sends the lines, and
if the app stops reading, the oldest unsent snapshots are dropped.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time

log = logging.getLogger("bot.status")

MACHINE_NAME = {"toaster": "Toaster", "pan": "Pan", "board": "Cutting board"}


def machine_label(machine: str, k: int | None = None) -> str:
    name = MACHINE_NAME.get(machine, machine)
    return name if k is None else f"{name} {k + 1}"


class Status:
    def __init__(self, fd: int | None = None):
        if fd is None:
            v = os.environ.get("SANDWICHER_STATUS_FD", "")
            fd = int(v) if v.isdigit() else None
        self.fd = fd
        self.fields: dict = {"state": "starting", "activity": "Starting up", "detail": "",
                             "target": None, "wait_until": None, "pause_reason": "", "balance": None,
                             "blocked": None}
        self.sched = None
        self.game = None
        self._q: queue.Queue = queue.Queue(maxsize=400)
        self._lock = threading.Lock()
        if fd is not None:
            threading.Thread(target=self._writer, daemon=True, name="status").start()

    @property
    def enabled(self) -> bool:
        return self.fd is not None

    def bind(self, sched=None, game=None):
        if sched is not None:
            self.sched = sched
            sched.on_save = self.emit
        if game is not None:
            self.game = game
        self.emit()

    # ---------------------------------------------------------------- input
    def set(self, **kw):
        with self._lock:
            changed = any(self.fields.get(k) != v for k, v in kw.items())
            self.fields.update(kw)
        if changed:
            self.emit()

    def activity(self, text: str, *, target: tuple[str, int] | None = None, wait_until: float | None = None,
                 detail: str = ""):
        """What the bot is doing now (shown in the app and the in-game overlay)."""
        tgt = {"machine": target[0], "k": target[1]} if target else None
        self.set(activity=text, target=tgt, wait_until=wait_until, detail=detail)

    def event(self, kind: str, **kw):
        if self.enabled:
            self._put({"event": kind, "t": time.time(), **kw})

    # --------------------------------------------------------------- output
    def snapshot(self) -> dict:
        with self._lock:
            d = dict(self.fields)
        d["t"] = time.time()
        s = self.sched
        if s is not None:
            d["slots"] = {m: list(v) for m, v in s.slots.items()}
            d["margin"] = s.margin
            d["stats"] = {k: (dict(v) if isinstance(v, dict) else v) for k, v in s.stats.items()}
            d["holding"] = s.learned.get("holding")
            routes = s.learned.get("routes", {})
            d["routes"] = {m: sorted(int(k) for k in (routes.get(m) or {})) for m in ("toaster", "pan", "board")}
            d["boards_positional"] = s.learned.get("boards_positional") == 1
        g = self.game
        if g is not None:
            d["pending"] = {m: sorted(v) for m, v in g.pending.items()}
        return d

    def emit(self):
        if self.enabled:
            try:
                self._put(self.snapshot())
            except Exception:  # noqa: BLE001 -- status must never break the bot
                log.debug("status snapshot failed", exc_info=True)

    def _put(self, obj: dict):
        try:
            line = json.dumps(obj, separators=(",", ":"), default=str, allow_nan=False)
        except ValueError:
            line = json.dumps(_finite(obj), separators=(",", ":"), default=str)
        try:
            self._q.put_nowait(line)
        except queue.Full:
            try:
                self._q.get_nowait()          # drop the oldest
                self._q.put_nowait(line)
            except (queue.Empty, queue.Full):
                pass

    def _writer(self):
        while self.fd is not None:
            line = self._q.get()
            data = (line + "\n").encode()
            try:
                while data:
                    n = os.write(self.fd, data)
                    data = data[n:]
            except OSError:
                self.fd = None                # the app went away: stop writing


def _finite(o):
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    return o


STATUS = Status()


def activity(text: str, **kw):
    STATUS.activity(text, **kw)


def event(kind: str, **kw):
    STATUS.event(kind, **kw)
