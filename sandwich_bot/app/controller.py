"""What the app does, without any windows: the bot's life cycle (countdown,
start, pause, resume, stop, restart after a crash), hotkeys, settings, and the
data the pages show. ``main.py`` wires it to AppKit; everything here runs on the
main thread (reader threads only put messages in ``inbox``)."""
from __future__ import annotations

import collections
import json
import logging
import os
import queue
import re
import threading
import time

from .. import keys, roblox, sysmon
from .. import settings as S
from ..config import DATA, FOODS
from . import perms
from .botproc import BotProcess, bot_flags
from .hotkeys import matches

log = logging.getLogger("app")

VERSION = "1.0.0"
LIVE = ("countdown", "starting", "running", "paused", "stopping")     # a session is on

# the bot's exit codes (sandwich_bot/bot.py)
EXIT_SETUP, EXIT_MEMORY, EXIT_STUCK = 2, 3, 4
HARD_CAP_MB = 2500               # the app ends a bot past this (the bot's own limit is 1500)
RESTART_DELAYS = (10, 60, 300)   # after the 1st, 2nd, 3rd unexpected exit within 30 min

_LOG_RE = re.compile(r"^\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d) (\w+)\s+([\w.]+): (.*)$")
_QUIET = ("saved debug frame", "status: ", "align step", "roll: ")


def parse_log(line: str) -> dict:
    m = _LOG_RE.match(line)
    if not m:
        return {"t": "", "lvl": "plain", "src": "", "msg": line}
    t, lvl, src, msg = m.groups()
    lvl = lvl.lower()
    if lvl == "info" and any(q in msg for q in _QUIET):
        lvl = "debug"
    return {"t": t, "lvl": lvl, "src": src.replace("bot.", ""), "msg": msg}


def hotkey_names(st: dict) -> dict:
    return {slot: keys.combo_name(hk["code"], hk["mods"]) for slot, hk in st["hotkeys"].items()}


class Controller:
    def __init__(self, ui, proc_factory=BotProcess, clock=time.time):
        self.ui = ui
        self.clock = clock
        self.inbox: queue.Queue = queue.Queue()
        self.settings = S.load()
        self.perms = perms.status()
        self.roblox = {"running": False, "front": False, "fullscreen": None}
        self.phase = "idle"
        self.mode = "normal"
        self.countdown: dict | None = None        # {"end": t, "action": "start"|"resume"|"restart"}
        self.session: dict | None = None
        self.status: dict = {}
        self.state_file: dict = {}
        self.logs = collections.deque(maxlen=3000)
        self.timeline = collections.deque(maxlen=300)
        self.exit_info: dict | None = None
        self.pause_reason = ""
        self.stop_reason = ""
        self.user_stop = False
        self.restarts: list[float] = []          # unexpected exits restarted (last 30 min)
        self.memory_restarts: list[float] = []   # restarts for memory (last hour)
        self.quick_crashes = 0                   # crashes within 90 s of starting, in a row
        self.launched_at = 0.0
        self.killed_for_memory = False
        self.health = {"bot_mb": None, "free_pct": None, "swap_mb": None}
        self.recording = False                    # the settings page is recording a hotkey
        self._log_out: list[dict] = []
        self._status_dirty = False
        self._timers = {"perms": 0.0, "health": 0.0, "state": 0.0}
        self._health_busy = False
        self.proc = proc_factory(on_log=lambda line: self.inbox.put(("log", line)),
                                 on_status=lambda obj: self.inbox.put(("status", obj)),
                                 on_exit=lambda code: self.inbox.put(("exit", code)))
        self._read_state_file()

    # ============================================================ snapshots
    def bot_info(self) -> dict:
        return {"phase": self.phase, "mode": self.mode, "countdown": self.countdown, "session": self.session,
                "pause_reason": self.pause_reason, "stop_reason": self.stop_reason, "exit": self.exit_info,
                "now": self.clock()}

    def init_payload(self) -> dict:
        return {"version": VERSION, "settings": S.public(self.settings), "perms": self.perms,
                "roblox": self.roblox, "bot": self.bot_info(), "status": self.status, "state": self.state_file,
                "logs": list(self.logs)[-600:], "timeline": list(self.timeline)[-200:],
                "hotkeys": hotkey_names(self.settings), "dataDir": DATA, "health": self.health,
                "foods": {k: {"name": f.name, "machine": f.machine, "cook_s": f.cook_s} for k, f in FOODS.items()}}

    def push_bot(self):
        self.ui.send("bot", self.bot_info())
        badge = {"running": "▶", "starting": "▶", "paused": "❚❚", "countdown": "…"}.get(self.phase)
        self.ui.dock_badge(badge)
        self.ui.set_overlay(self.phase in LIVE and self.settings["overlay"]["enabled"])

    def _event(self, kind: str, **kw):
        e = {"t": self.clock(), "kind": kind, **kw}
        self.timeline.append(e)
        self.ui.send("timeline", e)

    # ============================================================== actions
    def start(self, mode: str = "normal"):
        if self.phase != "idle":
            return
        missing = [k for k, ok in self.perms.items() if not ok]
        if missing:
            self.ui.send("needSetup", {"missing": missing}, overlay=False)
            return
        short = sysmon.mac_is_short_of_memory()
        if short:
            self.exit_info = {"code": None, "error": "memory",
                              "text": f"Not started: {short}. Close some apps, then press Start again."}
            self.ui.toast(self.exit_info["text"], "error")
            self.push_bot()
            return
        self.mode = mode if mode in ("normal", "once", "dry") else "normal"
        self.exit_info = None
        self.stop_reason = ""
        self.user_stop = False
        self.quick_crashes = 0
        self._countdown_or("start", self._launch)

    def _countdown_or(self, action: str, now_fn):
        cd = self.settings["countdown_s"]
        if roblox.is_running():
            self.ui.activate_roblox()
        if cd <= 0:
            now_fn()
            return
        self.phase = "countdown"
        self.countdown = {"end": self.clock() + cd, "action": action, "total": cd}
        self.push_bot()
        self.ui.play("Tink")

    def _launch(self):
        self.countdown = None
        flags = bot_flags(self.settings, self.mode)
        if not self.proc.start(flags):
            self.phase = "idle"
            self.ui.toast("The bot could not be started. See Activity for details.", "error")
            self.push_bot()
            return
        now = self.clock()
        log.info("bot started (pid %s, flags %s)", self.proc.pid, " ".join(flags))
        self.launched_at = now
        self.killed_for_memory = False
        self.phase = "starting"
        self.pause_reason = ""
        self.session = {"started": now, "run_s": 0.0, "seg": now, "delivered0": None, "pulls0": None}
        self.status = {}
        self._event("session", text={"normal": "Started", "once": "Started a test run (one of each food)",
                                     "dry": "Started a lever test (nothing is bought)"}[self.mode])
        self.push_bot()
        self.ui.play("Pop")

    def pause(self):
        if self.phase == "countdown":
            self.cancel_countdown()
        elif self.phase in ("starting", "running"):
            self.proc.send("p")

    def resume(self):
        if self.phase == "paused":
            self._countdown_or("resume", self._do_resume)

    def _do_resume(self):
        self.countdown = None
        self.proc.send("r")
        self.phase = "running" if self.status.get("state") != "starting" else "starting"
        self._seg_start()
        self.push_bot()

    def cancel_countdown(self):
        if self.phase != "countdown":
            return
        action = self.countdown["action"] if self.countdown else "start"
        self.countdown = None
        self.phase = "paused" if action == "resume" else "idle"
        self.push_bot()

    def toggle(self):
        """The start / pause / resume hotkey (and the big button)."""
        if self.phase == "idle":
            self.start()
        elif self.phase == "countdown":
            self.cancel_countdown()
        elif self.phase in ("starting", "running"):
            self.pause()
        elif self.phase == "paused":
            self.resume()

    def stop(self):
        if self.phase == "countdown" and self.countdown and self.countdown["action"] != "resume":
            self.cancel_countdown()
            return
        if self.proc.running:
            self.user_stop = True
            self.countdown = None
            self.phase = "stopping"
            self.push_bot()
            self.proc.stop()

    def quit_now(self):
        if self.proc.running:
            self.user_stop = True
            self.proc.stop(grace_s=6)

    # ------------------------------------------------------------- settings
    def update_settings(self, patch: dict):
        cur = json.loads(json.dumps(self.settings))
        for k, v in (patch or {}).items():
            if k == "rescue" and isinstance(v, dict):
                if "api_key" in v and v["api_key"] is None:
                    v = {**v, "api_key": cur["rescue"]["api_key"]}
                cur["rescue"].update(v)
            elif k == "overlay" and isinstance(v, dict):
                cur["overlay"].update(v)
            else:
                cur[k] = v
        self.settings = S.save(cur)
        self.ui.send("settings", {"settings": S.public(self.settings), "hotkeys": hotkey_names(self.settings)})
        if not self.settings["overlay"]["enabled"]:
            self.ui.set_overlay(False)
        elif self.phase in LIVE:
            self.ui.set_overlay(True)

    def set_hotkey(self, slot: str, js_code: str, mods) -> str | None:
        """A hotkey recorded on the settings page. Returns an error message or None."""
        got = keys.from_js(js_code, mods)
        if slot not in ("toggle", "stop"):
            return "unknown hotkey"
        if got is None:
            return "That key can't be used for a hotkey."
        code, mods = got
        problem = keys.combo_problem(code, mods)
        if problem:
            return f"{keys.combo_name(code, mods)}: {problem}."
        other = self.settings["hotkeys"]["stop" if slot == "toggle" else "toggle"]
        if keys.same(other, {"code": code, "mods": mods}):
            return f"{keys.combo_name(code, mods)} is already the other hotkey."
        hk = dict(self.settings["hotkeys"])
        hk[slot] = {"code": code, "mods": mods}
        self.update_settings({"hotkeys": hk})
        if self.proc.running:
            self.ui.toast("New hotkey saved. The bot picks it up the next time it starts.", "info")
        return None

    def reset(self, what: str):
        """Forget learned routes/calibration or machine timers (state.json)."""
        if self.proc.running:
            self.ui.toast("Stop the bot first.", "error")
            return
        p = os.path.join(DATA, "state.json")
        try:
            with open(p) as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
        if what in ("routes", "all"):
            learned = st.get("learned", {})
            for k in ("routes", "route_fails", "yaw_pts_per_x", "turn_pts_per_x", "row_expected", "cam_dir"):
                learned.pop(k, None)
            st["learned"] = learned
        if what in ("timers", "all"):
            st["slots"] = {m: [None] * 5 for m in ("toaster", "pan", "board")}
            st["own"] = {}
            st.setdefault("learned", {}).pop("holding", None)
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, p)
        self._read_state_file()
        self.ui.send("state", self.state_file)
        self.ui.toast({"routes": "Learned routes and camera calibration cleared.",
                       "timers": "Machine timers cleared: the bot reads them again at the next start.",
                       "all": "Learned data cleared."}.get(what, "Done."), "ok")

    # ============================================================ main tick
    def tick(self):
        now = self.clock()
        for _ in range(400):            # at most this many per tick: a flood never freezes the window
            try:
                msg = self.inbox.get_nowait()
            except queue.Empty:
                break
            kind = msg[0]
            if kind == "log":
                self._on_log(msg[1])
            elif kind == "status":
                self._on_status(msg[1])
            elif kind == "exit":
                self._on_exit(msg[1])
            elif kind == "key":
                self._on_key(msg[1], msg[2])
            elif kind == "health":
                self._on_health(msg[1])
            elif kind == "memkill":
                self._end_for_memory(msg[1])
        if self.phase == "countdown" and self.countdown and now >= self.countdown["end"]:
            action = self.countdown["action"]
            if action == "resume":
                self._do_resume()
            else:
                self._launch()
        if now - self._timers["perms"] > 2.0:
            self._timers["perms"] = now
            p = perms.status()
            if p != self.perms:
                self.perms = p
                self.ui.send("perms", p, overlay=False)
        if now - self._timers["health"] > 5.0 and not self._health_busy:
            # off the main thread: a hung Roblox can stall Accessibility calls, and a
            # stuck process can stall questions about it -- the window must not freeze
            self._timers["health"] = now
            self._health_busy = True
            pid = self.proc.pid if self.proc.running else None
            threading.Thread(target=self._look, args=(pid,), daemon=True, name="health").start()
        if not self.proc.running and now - self._timers["state"] > 5.0:
            self._timers["state"] = now
            if self._read_state_file():
                self.ui.send("state", self.state_file)
        if self._log_out:
            self.ui.send("logs", self._log_out[-300:], overlay=False)
            self._log_out = []
        if self._status_dirty:
            self._status_dirty = False
            self.ui.send("status", self.status)

    def _look(self, pid):
        """(Thread) Roblox's state, the bot's memory and the Mac's."""
        try:
            info = {"roblox": roblox.window_info(), "bot_mb": sysmon.footprint_mb(pid) if pid else None,
                    "free_pct": sysmon.free_memory_percent(), "swap_mb": sysmon.swap_used_mb()}
            self.inbox.put(("health", info))
            if pid and info["bot_mb"] and info["bot_mb"] > HARD_CAP_MB:
                self.inbox.put(("memkill", info["bot_mb"]))
        except Exception:  # noqa: BLE001
            log.debug("health look failed", exc_info=True)
        finally:
            self._health_busy = False

    def _on_health(self, info: dict):
        rb = info.pop("roblox", None)
        if rb is not None and rb != self.roblox:
            self.roblox = rb
            self.ui.send("roblox", rb, overlay=False)
        h = {"bot_mb": None if info.get("bot_mb") is None else int(round(info["bot_mb"] / 10.0)) * 10,
             "free_pct": info.get("free_pct"),
             "swap_mb": None if info.get("swap_mb") is None else int(round(info["swap_mb"] / 100.0)) * 100}
        if h != self.health:
            self.health = h
            self.ui.send("health", h, overlay=False)

    def _end_for_memory(self, mb: float):
        """The bot is far past its own memory limit (its watchdog could not act):
        end it -- gently first, so it lets go of the keys and saves."""
        if not self.proc.running or self.killed_for_memory:
            return
        log.error("the bot uses %.0f MB (cap %d MB): ending it", mb, HARD_CAP_MB)
        self.killed_for_memory = True
        self.phase = "stopping"
        self.push_bot()
        self.proc.stop(grace_s=5)

    # ------------------------------------------------------------- inbound
    def _on_log(self, line: str):
        e = parse_log(line)
        self.logs.append(e)
        self._log_out.append(e)
        if "STOPPED:" in e["msg"]:
            self.stop_reason = e["msg"].split("STOPPED:", 1)[1].strip()

    def _on_status(self, obj: dict):
        if "event" in obj:
            kind = obj.pop("event")
            if kind == "notify":
                self.ui.toast(obj.get("text", ""), "warn")
                self.ui.mac_notify("Sandwicher", obj.get("text", ""))
            elif kind == "error":
                self.exit_info = {"code": None, "error": obj.get("code"), "text": obj.get("text", "")}
                self.ui.toast(obj.get("text", ""), "error")
            self._event(kind, **obj)
            return
        self.status = obj
        self._status_dirty = True
        if self.session is not None and self.session.get("delivered0") is None and "stats" in obj:
            self.session["delivered0"] = sum((obj["stats"].get("delivered") or {}).values())
            self.session["pulls0"] = obj["stats"].get("pulls", 0)
        st = obj.get("state")
        if self.phase in ("stopping", "idle"):
            return
        if st == "paused" and self.phase != "paused" and self.phase != "countdown":
            self._seg_end()
            self.phase = "paused"
            self.pause_reason = obj.get("pause_reason", "")
            self._event("paused", text=self.pause_reason)
            self.push_bot()
            self.ui.play("Morse")
        elif st == "running" and self.phase in ("starting", "paused"):
            if self.phase == "paused":
                self._event("resumed")
            self._seg_start()
            self.phase = "running"
            self.pause_reason = ""
            self.push_bot()
        elif st == "stopping" and self.phase != "stopping":
            self.phase = "stopping"
            self.push_bot()

    def _on_exit(self, code: int):
        """The bot ended. Restart it only when that can help, never in a loop:
        - stopped by the user, finished, or stopped by a safety rule: no;
        - a permission missing (2), or stopped itself as stuck (4): no, a person must look;
        - memory (3, or ended by the app's cap): once an hour, then it stays stopped;
        - a crash: after 10 s, 1 min, 5 min (3 times in 30 min at most), and not again
          after two crashes in a row within 90 s of starting;
        - never while the Mac itself is short of memory."""
        self._seg_end()
        was = self.phase
        now = self.clock()
        ran = now - self.launched_at if self.launched_at else 0.0
        self.phase = "idle"
        self.countdown = None
        if code != 0 and not self.user_stop:
            self.ui.release_keys()             # a killed bot cannot let go of keys itself
        if self.user_stop:
            self.stop_reason = ""
        if self.exit_info is None or self.exit_info.get("code") is not None:
            self.exit_info = {"code": code, "error": None, "text": ""}
        else:
            self.exit_info["code"] = code
        memory = code == EXIT_MEMORY or self.killed_for_memory
        restart_in = None
        if self.user_stop or (code == 0 and not memory):
            why = "Stopped" if self.user_stop else (f"Stopped: {self.stop_reason}" if self.stop_reason else "Finished")
            self._event("session", text=why)
            if not self.user_stop and self.mode == "normal":
                self.ui.mac_notify("Sandwicher stopped", self.stop_reason or "The bot stopped by itself.")
            self.ui.play("Bottle")
        elif code == EXIT_STUCK:
            text = f"Stopped to be safe: {self.stop_reason or 'it kept failing'}. Check Roblox, then press Start."
            self.exit_info.update(error="stuck", text=text)
            self._event("crash", text=text)
            self.ui.mac_notify("Sandwicher stopped", text)
        elif code == EXIT_SETUP:
            self._event("crash", text=self.exit_info.get("text") or "The bot could not start.")
        elif memory:
            self.memory_restarts = [t for t in self.memory_restarts if now - t < 3600]
            if self.memory_restarts or not self.settings["auto_restart"]:
                text = ("The bot used too much memory again, so it stays stopped. "
                        "Press Start to run it again; if this repeats, send the log to the developer.")
                self.exit_info.update(error="memory", text=text)
                self._event("crash", text=text)
                self.ui.mac_notify("Sandwicher stopped", text)
            else:
                self.memory_restarts.append(now)
                text = "The bot was using too much memory, so it is starting fresh."
                self.exit_info.update(error="memory", text=text)
                self._event("crash", text=text)
                restart_in = 15
        else:
            text = self.exit_info.get("text") or f"The bot quit unexpectedly (code {code})."
            self._event("crash", text=text)
            self.restarts = [t for t in self.restarts if now - t < 1800]
            self.quick_crashes = self.quick_crashes + 1 if ran < 90 else 0
            if (self.settings["auto_restart"] and len(self.restarts) < len(RESTART_DELAYS)
                    and self.quick_crashes < 2 and was != "countdown"):
                restart_in = RESTART_DELAYS[len(self.restarts)]
                self.restarts.append(now)
            else:
                why = ("it crashed twice right after starting" if self.quick_crashes >= 2 else
                       "it quit unexpectedly 3 times within 30 minutes" if self.settings["auto_restart"] else
                       "automatic restarts are off")
                self.exit_info.update(error="crash", text=f"The bot stays stopped: {why}. Press Start to try again.")
                self.ui.mac_notify("Sandwicher stopped", self.exit_info["text"])
        if restart_in is not None:
            short = sysmon.mac_is_short_of_memory()
            if short:
                self.exit_info.update(error="memory", text=f"Not restarted: {short}. Close some apps, then press Start.")
                self.ui.mac_notify("Sandwicher stopped", self.exit_info["text"])
            else:
                self.phase = "countdown"
                self.countdown = {"end": now + restart_in, "action": "restart", "total": restart_in}
                self.ui.toast(f"{self.exit_info.get('text') or 'The bot quit unexpectedly.'} "
                              f"Restarting in {restart_in} s.", "warn")
        self.user_stop = False
        self.killed_for_memory = False
        self._read_state_file()
        self.ui.send("state", self.state_file)
        self.push_bot()

    def _on_key(self, code: int, flags: int):
        if self.recording:
            return
        hk = self.settings["hotkeys"]
        if matches(hk["stop"], code, flags):
            self.stop()
        elif matches(hk["toggle"], code, flags):
            self.toggle()

    # ------------------------------------------------------------- helpers
    def _seg_start(self):
        if self.session is not None and self.session.get("seg") is None:
            self.session["seg"] = self.clock()

    def _seg_end(self):
        if self.session is not None and self.session.get("seg") is not None:
            self.session["run_s"] += self.clock() - self.session["seg"]
            self.session["seg"] = None

    def _read_state_file(self) -> bool:
        p = os.path.join(DATA, "state.json")
        try:
            with open(p) as f:
                st = json.load(f)
        except (OSError, ValueError):
            return False
        learned = st.get("learned") or {}
        routes = learned.get("routes") or {}
        new = {"slots": st.get("slots", {}), "stats": st.get("stats", {}), "holding": learned.get("holding"),
               "routes": {m: sorted(int(k) for k in (routes.get(m) or {})) for m in ("toaster", "pan", "board")},
               "boards_positional": learned.get("boards_positional") == 1,
               "saved_at": st.get("saved_at")}
        changed = new != self.state_file
        self.state_file = new
        return changed
