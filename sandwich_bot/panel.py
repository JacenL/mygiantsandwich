"""Sandwich Bot control panel: one small window.

Open it by double-clicking ``Sandwich Bot.command``; its Terminal window hides
in the Dock (the bot needs Terminal's macOS permissions, so it stays open).

* Start: a short hands-off countdown, then the bot switches to Roblox
  (fullscreen) and runs. Pause/Resume and Stop do what they say.
* A global hotkey (default Control+Option+B, changeable here) starts or stops
  the bot from anywhere. The bot's own Control+Option+P (pause/resume) and
  Control+Option+Q (quit) keep working.
* Shows each machine's time left, what is held, and deliveries.
* Also runs the job files in debug/jobs/ (see sandwich_bot/jobs.py), so live
  checks never open new windows.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox

import Quartz

from . import jobs
from .config import FOODS, ROOT

SETTINGS = os.path.join(ROOT, "panel.json")
STATE = os.path.join(ROOT, "state.json")

# ----------------------------------------------------------------- hotkeys
MODS = {"ctrl": Quartz.kCGEventFlagMaskControl, "alt": Quartz.kCGEventFlagMaskAlternate,
        "cmd": Quartz.kCGEventFlagMaskCommand, "shift": Quartz.kCGEventFlagMaskShift}
MOD_SYMBOL = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘"}
KEY_NAMES = {
    0: "A", 11: "B", 8: "C", 2: "D", 14: "E", 3: "F", 5: "G", 4: "H", 34: "I", 38: "J", 40: "K",
    37: "L", 46: "M", 45: "N", 31: "O", 35: "P", 12: "Q", 15: "R", 1: "S", 17: "T", 32: "U",
    9: "V", 13: "W", 7: "X", 16: "Y", 6: "Z", 29: "0", 18: "1", 19: "2", 20: "3", 21: "4",
    23: "5", 22: "6", 26: "7", 28: "8", 25: "9", 27: "-", 24: "=", 33: "[", 30: "]", 42: "\\",
    41: ";", 39: "'", 43: ",", 47: ".", 44: "/", 50: "`", 49: "Space", 36: "Return", 48: "Tab",
    51: "Delete", 53: "Esc", 123: "←", 124: "→", 125: "↓", 126: "↑",
    122: "F1", 120: "F2", 99: "F3", 118: "F4", 96: "F5", 97: "F6", 98: "F7", 100: "F8",
    101: "F9", 109: "F10", 103: "F11", 111: "F12",
}
F_KEYS = {122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111}
DEFAULT_HOTKEY = {"code": 11, "mods": ["ctrl", "alt"]}          # Control+Option+B


def mods_of(flags: int) -> list[str]:
    return [m for m, bit in MODS.items() if flags & bit]


def combo_name(code: int, mods) -> str:
    order = ["ctrl", "alt", "shift", "cmd"]
    return "".join(MOD_SYMBOL[m] for m in order if m in mods) + KEY_NAMES.get(code, f"key {code}")


def combo_problem(code: int, mods) -> str | None:
    """Why this combination cannot be the start/stop hotkey (None if it can)."""
    mods = set(mods)
    if code == 53:
        return "Esc cancels"
    if code not in F_KEYS and not mods & {"ctrl", "alt"}:
        return "use Control or Option with it (or an F-key), so it never fires while typing"
    if {"ctrl", "alt"} <= mods and code in (35, 12):
        return "Control+Option+P / Q already pause and quit the bot"
    return None


def load_settings() -> dict:
    try:
        with open(SETTINGS) as f:
            d = json.load(f)
        hk = d.get("hotkey", {})
        if isinstance(hk.get("code"), int) and not combo_problem(hk["code"], hk.get("mods", [])):
            return d
    except (OSError, ValueError):
        pass
    return {"hotkey": dict(DEFAULT_HOTKEY)}


def save_settings(d: dict):
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, SETTINGS)


class HotkeyListener(threading.Thread):
    """Listen-only key tap: reports the hotkey, or records a new one."""

    def __init__(self, out: queue.Queue):
        super().__init__(daemon=True, name="hotkey")
        self.out = out
        self.code = DEFAULT_HOTKEY["code"]
        self.mods = set(DEFAULT_HOTKEY["mods"])
        self.recording = False
        self.ok = threading.Event()
        self.failed = threading.Event()
        self._tap = None

    def _cb(self, proxy, etype, event, refcon):
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                Quartz.CGEventTapEnable(self._tap, True)
                return event
            if Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat):
                return event
            code = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
            mods = set(mods_of(Quartz.CGEventGetFlags(event)))
            if self.recording:
                if code not in (54, 55, 56, 57, 58, 59, 60, 61, 62, 63):   # a modifier alone
                    self.recording = False
                    self.out.put(("record", code, sorted(mods)))
            elif code == self.code and mods == self.mods:
                self.out.put(("hotkey",))
        except Exception:  # noqa: BLE001 -- never throw into the OS
            pass
        return event

    def run(self):
        self._tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap, Quartz.kCGEventTapOptionListenOnly,
            Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown), self._cb, None)
        if self._tap is None:
            self.failed.set()
            return
        src = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self._tap, True)
        self.ok.set()
        Quartz.CFRunLoopRun()


# ------------------------------------------------------------ bot output
_PREFIX = re.compile(r"^\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d) +[A-Z]+ +[\w.]+: ")
_NOISE = ("align step", "camera aligned", "saved debug frame", "status:", "NOTIFY:", "roll: ")


def bot_phase(line: str) -> tuple[str, str] | None:
    """A bot output line -> (phase, detail) when it changes the bot's state."""
    if "PAUSED:" in line:
        return "paused", line.split("PAUSED:", 1)[1].strip()
    if "RESUMED" in line or "startup complete" in line:
        return "running", ""
    if "STOPPED:" in line:
        return "stopping", line.split("STOPPED:", 1)[1].strip()
    return None


def tidy(line: str) -> str | None:
    """The interesting part of a bot log line, or None for noise."""
    m = _PREFIX.match(line)
    if not m:
        return None
    text = line[m.end():]
    if any(n in text for n in _NOISE):
        return None
    return f"{m.group(1)}  {text}"


def slot_text(r, now: float, margin: float = 3.0) -> str:
    if r is None:
        return "?"
    if r + margin <= now:
        return "FREE"
    return f"{max(1, round((r - now) / 60))}m"


def machine_rows(state: dict, now: float) -> list[tuple[str, str]]:
    rows = []
    for machine, label in (("toaster", "Toasters"), ("pan", "Pans"), ("board", "Boards")):
        slots = state.get("slots", {}).get(machine) or []
        known = sorted(r for r in slots if r is not None)
        order = known + [None] * (len(slots) - len(known))
        rows.append((label, "  ".join(slot_text(r, now) for r in order) or "–"))
    return rows


# -------------------------------------------------------------------- UI
COLOURS = {"stopped": "#8a8a8a", "countdown": "#d69a00", "starting": "#d69a00", "running": "#2e9e44",
           "paused": "#d69a00", "stopping": "#c0392b", "job": "#3b7dd8"}
WORDS = {"stopped": "Stopped", "countdown": "Starting…", "starting": "Starting…", "running": "Running",
         "paused": "Paused", "stopping": "Stopping…", "job": "Running a check"}


class Panel:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.settings = load_settings()
        self.listener = HotkeyListener(self.events)
        self._apply_hotkey()
        self.listener.start()
        self.runner = jobs.JobRunner(on_line=lambda n, l: self.events.put(("line", n, l)),
                                     on_exit=lambda n, c: self.events.put(("exit", n, c)))
        self.phase = "stopped"
        self.detail = ""
        self.countdown_end = 0.0
        self.countdown_action = None
        self.last = "—"
        self.delivered0 = None
        self._last_jobs = 0.0
        self._last_state = 0.0
        self._build()
        self.root.after(150, self._tick)
        self.root.after(1500, self._check_listener)

    # ---------------------------------------------------------- layout
    def _build(self):
        r = self.root
        r.title("Sandwich Bot")
        r.resizable(False, False)
        pad = {"padx": 14}
        top = tk.Frame(r)
        top.pack(fill="x", pady=(14, 6), **pad)
        self.dot = tk.Label(top, text="●", font=("Helvetica", 20))
        self.dot.pack(side="left")
        self.status = tk.Label(top, text="Stopped", font=("Helvetica", 17, "bold"))
        self.status.pack(side="left", padx=(6, 0))
        self.sub = tk.Label(r, text="", fg="#8e8e93", anchor="w", justify="left", wraplength=400)
        self.sub.pack(fill="x", **pad)

        btns = tk.Frame(r)
        btns.pack(fill="x", pady=10, **pad)
        self.b_start = tk.Button(btns, text="Start", width=9, command=self.on_start)
        self.b_pause = tk.Button(btns, text="Pause", width=9, command=self.on_pause)
        self.b_stop = tk.Button(btns, text="Stop", width=9, command=self.on_stop)
        for b in (self.b_start, self.b_pause, self.b_stop):
            b.pack(side="left", padx=(0, 8))

        hk = tk.Frame(r)
        hk.pack(fill="x", **pad)
        tk.Label(hk, text="Start / stop hotkey:").pack(side="left")
        self.hk_label = tk.Label(hk, text="", font=("Helvetica", 13, "bold"))
        self.hk_label.pack(side="left", padx=6)
        self.b_hk = tk.Button(hk, text="Change…", command=self.on_change_hotkey)
        self.b_hk.pack(side="left")
        self.hk_note = tk.Label(r, text="", fg="#8e8e93", anchor="w")
        self.hk_note.pack(fill="x", **pad)

        tk.Frame(r, height=1, bg="#ccc").pack(fill="x", pady=8, padx=14)
        grid = tk.Frame(r)
        grid.pack(fill="x", **pad)
        self.rows = {}
        for i, label in enumerate(("Toasters", "Pans", "Boards")):
            tk.Label(grid, text=label, width=9, anchor="w").grid(row=i, column=0, sticky="w")
            v = tk.Label(grid, text="–", anchor="w", font=("Menlo", 12))
            v.grid(row=i, column=1, sticky="w")
            self.rows[label] = v
        self.holding = tk.Label(r, text="", anchor="w")
        self.holding.pack(fill="x", pady=(6, 0), **pad)
        self.delivered = tk.Label(r, text="", anchor="w")
        self.delivered.pack(fill="x", **pad)
        self.last_label = tk.Label(r, text="", anchor="w", fg="#8e8e93", justify="left", wraplength=400,
                                   font=("Helvetica", 11))
        self.last_label.pack(fill="x", pady=(6, 14), **pad)
        self._refresh_hotkey_label()
        self._render()

    # ---------------------------------------------------------- actions
    def on_start(self):
        if self.phase == "stopped":
            self._countdown(3, "start")

    def on_pause(self):
        if self.phase == "running":
            self.runner.send("p")
        elif self.phase == "paused":
            self._countdown(3, "resume")

    def on_stop(self):
        if self.phase == "countdown":
            self.phase, self.detail = ("paused" if self.countdown_action == "resume" else "stopped"), ""
        elif self.runner.busy:
            self.phase, self.detail = "stopping", ""
            self.runner.stop()
        self._render()

    def on_hotkey(self):
        if self.phase == "stopped":
            self._countdown(2, "start")
        elif self.phase == "countdown":
            self.on_stop()
        elif self.runner.busy and self.phase != "stopping":
            self.on_stop()

    def on_change_hotkey(self):
        self.listener.recording = True
        self.hk_note.config(text="Press the new shortcut now (with Control or Option)…  Esc cancels")

    def _countdown(self, seconds: int, action: str):
        self.phase = "countdown"
        self.countdown_action = action
        self.countdown_end = time.time() + seconds
        self._render()

    def _countdown_done(self):
        if self.countdown_action == "start":
            if self.runner.start(jobs.bot_job()):
                self.phase, self.detail = "starting", "switching to Roblox…"
                self.delivered0 = None
        else:
            self.runner.send("r")
            self.phase, self.detail = "running", ""

    # ------------------------------------------------------------ loop
    def _tick(self):
        now = time.time()
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            self._handle(ev)
        if self.phase == "countdown" and now >= self.countdown_end:
            self._countdown_done()
        if now - self._last_jobs > 0.5:
            self._last_jobs = now
            self._run_job_files()
        if now - self._last_state > 2:
            self._last_state = now
            self._load_state(now)
        self._render()
        self.root.after(150, self._tick)

    def _handle(self, ev):
        kind = ev[0]
        if kind == "hotkey":
            self.on_hotkey()
        elif kind == "record":
            _, code, mods = ev
            if code == 53:
                self.hk_note.config(text="")
                return
            problem = combo_problem(code, mods)
            if problem:
                self.hk_note.config(text=f"{combo_name(code, mods)}: {problem}. Try another.")
                self.listener.recording = True
                return
            self.settings["hotkey"] = {"code": code, "mods": sorted(mods)}
            save_settings(self.settings)
            self._apply_hotkey()
            self._refresh_hotkey_label()
            self.hk_note.config(text="Saved.")
        elif kind == "line":
            _, name, line = ev
            if name != "bot":
                return
            ph = bot_phase(line)
            if ph and self.phase != "stopping":
                self.phase, self.detail = ph
            t = tidy(line)
            if t:
                self.last = t
        elif kind == "exit":
            _, name, code = ev
            self.phase, self.detail = "stopped", ("" if name == "bot" else f"{name} finished")
            jobs.log_line(f"=== {name} finished (exit {code})")

    def _run_job_files(self):
        line = jobs.next_job(self.runner.busy)
        if not line:
            return
        if line == "stop":
            jobs.log_line("=== stop requested")
            if self.runner.busy:
                self.phase = "stopping"
                self.runner.stop()
            return
        job = jobs.parse(line)
        if isinstance(job, str):
            jobs.log_line("=== " + job)
            return
        if self.phase == "countdown":
            return
        jobs.log_line(f"=== starting {job[0]}")
        if self.runner.start(job):
            self.phase, self.detail = ("starting", "") if job[2] == "bot" else ("job", job[0])

    def _load_state(self, now: float):
        try:
            with open(STATE) as f:
                st = json.load(f)
        except (OSError, ValueError):
            return
        for label, text in machine_rows(st, now):
            self.rows[label].config(text=text)
        held = (st.get("learned") or {}).get("holding")
        self.holding.config(text=f"Holding: {FOODS[held].name}" if held in FOODS else "Holding: nothing")
        d = (st.get("stats") or {}).get("delivered") or {}
        total = sum(d.values())
        if self.delivered0 is None and self.phase in ("starting", "running", "paused"):
            self.delivered0 = total
        extra = f"   (this run: {total - self.delivered0})" if self.delivered0 is not None else ""
        self.delivered.config(text="Delivered: " + " · ".join(f"{d.get(k, 0)} {k}" for k in FOODS) + extra)

    # ---------------------------------------------------------- render
    def _render(self):
        ph = self.phase
        word = WORDS[ph]
        sub = self.detail
        if ph == "countdown":
            left = max(0, int(self.countdown_end - time.time() + 0.999))
            word = ("Starting" if self.countdown_action == "start" else "Resuming") + f" in {left}…"
            sub = "Hands off the mouse and keyboard: touching them pauses the bot."
        elif ph == "paused":
            sub = (sub + "\n" if sub else "") + "Resume with the button, Control+Option+P, or your hotkey restarts it."
        elif ph == "running" and not sub:
            sub = "Touching the mouse or keyboard pauses it."
        self.dot.config(fg=COLOURS[ph])
        self.status.config(text=word)
        self.sub.config(text=sub)
        self.b_start.config(state="normal" if ph == "stopped" else "disabled")
        self.b_pause.config(text="Resume" if ph == "paused" else "Pause",
                            state="normal" if ph in ("running", "paused") else "disabled")
        self.b_stop.config(text="Cancel" if ph == "countdown" else "Stop",
                           state="normal" if ph in ("countdown", "starting", "running", "paused", "job") else "disabled")
        self.last_label.config(text=f"Last: {self.last}")

    def _apply_hotkey(self):
        hk = self.settings["hotkey"]
        self.listener.code, self.listener.mods = hk["code"], set(hk["mods"])

    def _refresh_hotkey_label(self):
        hk = self.settings["hotkey"]
        self.hk_label.config(text=combo_name(hk["code"], hk["mods"]))

    def _check_listener(self):
        if self.listener.failed.is_set():
            self.hk_note.config(text="Hotkey unavailable: allow Input Monitoring for Terminal.")

    def on_close_now(self):
        if self.runner.busy:
            self.runner.stop()
            end = time.time() + 12
            while self.runner.busy and time.time() < end:
                self.root.update()
                time.sleep(0.1)
        self.root.destroy()

    def on_close(self):
        if self.runner.busy:
            if not messagebox.askyesno("Sandwich Bot", "Stop the bot and close?"):
                return
            self.runner.stop()
            end = time.time() + 12
            while self.runner.busy and time.time() < end:
                self.root.update()
                time.sleep(0.1)
        self.root.destroy()


def main():
    import signal
    print("Sandwich Bot control panel: this window hides itself in the Dock; keep it open.", flush=True)
    if jobs.already_running():
        if _pidfile_owner_kind() == "runner":
            jobs.log_line("closing the plain runner; this panel takes over")
            _terminate_pidfile_owner()
        else:
            print("Sandwich Bot is already open (look for its window).")
            return
    jobs.claim()
    win = jobs.own_window_id()
    jobs.minimise_window(win)
    threading.Thread(target=jobs.close_stale_windows, daemon=True).start()
    root = tk.Tk()
    panel = Panel(root)
    root.protocol("WM_DELETE_WINDOW", panel.on_close)
    # Command-Q (the app menu's Quit) would end the process at once, skipping the
    # tidy-up below; route it through the same close as the window's red button
    root.createcommand("tk::mac::Quit", panel.on_close)
    # a polite quit (SIGTERM) closes the window the same way, from the Tk loop
    signal.signal(signal.SIGTERM, lambda *_: root.after(0, panel.on_close_now))
    root.lift()
    root.attributes("-topmost", True)
    root.after(600, lambda: root.attributes("-topmost", False))
    try:
        root.mainloop()
    finally:
        if panel.runner.busy:
            panel.runner.stop()
        jobs.release()
        jobs.close_window_after_exit(win)


def _pidfile_owner_kind() -> str:
    import subprocess
    try:
        with open(jobs.PIDFILE) as f:
            pid = int(f.read().strip())
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    except (OSError, ValueError):
        return ""
    return "runner" if "runner.py" in cmd else "panel"


def _terminate_pidfile_owner():
    """Stop the plain runner (this panel replaces it); its finished window is
    closed by jobs.close_stale_windows()."""
    import signal
    try:
        with open(jobs.PIDFILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        return
    end = time.time() + 15
    while time.time() < end and jobs.already_running():
        time.sleep(0.2)


if __name__ == "__main__":
    main()
