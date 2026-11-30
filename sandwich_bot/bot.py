"""Main program: keeps all 15 machines cooking.

    .venv/bin/python -m sandwich_bot.bot            # normal run
    .venv/bin/python -m sandwich_bot.bot --dry-run  # 100 lever pulls, never buys
    .venv/bin/python -m sandwich_bot.bot --once     # one delivery of each food, then exit

Control+Option+P (or fn+F8) pause/resume, Control+Option+Q (or fn+F9) quit.\nTouching the keyboard/trackpad pauses the bot.
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import subprocess
import sys
import time
import traceback

from . import config, console, roblox
from . import vision as V
from .capture import screen_points, snap
from .config import FOODS, ROOT
from .game import Game, NeedRecovery, NoFreeMachine
from .inputs import Controller, InputMonitor, Inputs, NotFocused, Paused, Stopped
from .notify import notify
from .rescue import Rescue
from .scheduler import Scheduler

log = logging.getLogger("bot")


def setup_logging(verbose: bool) -> None:
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(os.path.join(ROOT, "logs", "bot.log"),
                                              maxBytes=5_000_000, backupCount=5)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    root.addHandler(fh)
    root.addHandler(sh)


class Bot:
    def __init__(self, args):
        self.args = args
        self.cfg = config.load()
        self.env = config.load_env()
        self.T = self.cfg["timing"]
        self.ctl = Controller()
        self.ctl.on_change = self._on_state
        self.inp = Inputs(self.ctl, screen_points(), self.cfg["screen"]["no_click"])
        self.inp.focus_check = roblox.frontmost_is_roblox
        self.sched = Scheduler(os.path.join(ROOT, "state.json"), self.cfg["machines_per_type"],
                               self.T["ready_margin_s"])
        rc = self.cfg["rescue"]
        self.rescue = Rescue(self.env.get("ANTHROPIC_API_KEY"), self.sched, rc["daily_cap_usd"],
                             rc["enabled"] and not args.no_rescue)
        self.game = Game(self.cfg, self.inp, self.ctl, self.sched, self.env, self.rescue,
                         debug_dir=os.path.join(ROOT, "debug"))
        self.monitor = InputMonitor(self.ctl, self.inp, auto_pause=not args.no_auto_pause)
        self.failures = 0
        self.started_up = False
        self.last_safety = 0.0
        self.last_summary = 0.0
        self.once_done: set[str] = set()

    # ------------------------------------------------------------- helpers
    @property
    def holding(self) -> str | None:
        """Which food we carry; saved in state.json so a restart remembers it."""
        return self.sched.learned.get("holding")

    @holding.setter
    def holding(self, key: str | None):
        if self.sched.learned.get("holding") != key:
            self.sched.learned["holding"] = key
            self.sched.save()

    def _on_state(self, msg: str):
        notify(f"Bot {msg}")

    def preflight(self) -> bool:
        self.monitor.start()
        self.monitor.ok.wait(3)
        if not self.monitor.ok.is_set():
            print("\n!! Could not watch the keyboard/trackpad (needed for F8/F9 and auto-pause).\n"
                  "   System Settings > Privacy & Security > Input Monitoring: enable Terminal, then restart Terminal.\n")
            if not self.args.no_monitor_ok:
                return False
        if not roblox.is_running():
            log.info("Roblox is not running; it will be launched")
        else:
            roblox.focus()
        fr = snap()
        if roblox.frontmost_is_roblox() and fr.img.std() < 3:
            print("!! Screen capture returned a blank image. Grant Screen Recording to Terminal.")
            return False
        return True

    def idle_until(self, t_end: float):
        """Wait (interruptibly) while keeping Roblox from idling us out."""
        while True:
            self.ctl.check()
            now = time.time()
            if now >= t_end:
                return
            if now - self.last_safety >= self.T["safety_check_every_s"]:
                self.last_safety = now
                fr = snap()
                if V.purchase_window(fr) or V.disconnected(fr) or not V.in_game(fr):
                    raise NeedRecovery("state changed while idle")
            if now - self.game.last_input_time >= self.T["anti_afk_every_s"]:
                self.game.anti_afk()
            if now - self.last_summary >= 600:
                self.last_summary = now
                log.info("status: %s | stats %s", self.sched.summary(), self.sched.stats)
            time.sleep(min(2.0, max(0.05, t_end - now)))

    # ---------------------------------------------------------------- trip
    def trip(self, wanted_keys: set[str]):
        g = self.game
        fr = g.home()
        if V.holding_food(fr):
            if self.holding:
                candidates = [FOODS[self.holding]]
            else:   # unknown (e.g. first run after a crash): try each machine type
                guess = g.identify_held()
                candidates = ([guess] if guess else []) + [f for f in FOODS.values() if f is not guess]
            for food in candidates:
                log.info("holding food (%s?); trying to deliver it", food.name)
                try:
                    g.deliver(food)
                except NoFreeMachine:
                    if len(candidates) > 1:
                        g.home()
                        continue
                    raise
                self.holding = None
                self.once_done.add(food.key)
                return
            raise NoFreeMachine("unknown held food")
        self.holding = None
        try:
            if g.finish_pending(fr, floor="ground"):
                g.home()
        except NeedRecovery as e:
            log.warning("pending machine: %s", e)
            g.home()
        wanted_keys = self._verify_unknowns(wanted_keys)
        if not wanted_keys:
            return
        key = g.roll(wanted_keys)
        if key is None:
            raise NeedRecovery("lever produced no wanted food")
        food = FOODS[key]
        if not g.buy(food):
            raise NeedRecovery(f"could not buy {food.name}")
        self.holding = key
        g.collect()
        g.deliver(food)
        self.holding = None
        self.once_done.add(food.key)
        g.home()

    def _verify_unknowns(self, wanted_keys: set[str]) -> set[str]:
        """Never buy a food whose machines are only 'unknown' (not seen free):
        holding food with nowhere to put it would block every other machine.
        Look first; whatever is still unconfirmed is rechecked later."""
        now = time.time()
        out = set()
        for key in sorted(wanted_keys, key=lambda k: FOODS[k].priority):
            food = FOODS[key]
            if self.sched.free_count(food.machine, now) > 0:
                out.add(key)
                continue
            if food.floor == "ground":
                self.game.scan_ground()
            else:
                self.game.scan_top()
            if self.sched.free_count(food.machine) > 0:
                out.add(key)
            else:
                self.sched.presume_busy(food.machine, self.T["unknown_recheck_s"])
                log.info("no confirmed free %s; will recheck in %ds", food.machine, self.T["unknown_recheck_s"])
        return out

    def maybe_preroll(self):
        """Nothing is free yet: roll the next needed food and leave it waiting."""
        soon = self.sched.soon(self.T["preroll_window_s"])
        if not soon or self.args.no_preroll:
            return
        fr = self.game.home()
        lab = V.read_label(fr)
        if lab and lab.confident and lab.food in {f.key for f in soon}:
            return  # already waiting on the pedestal
        key = self.game.roll({f.key for f in soon}, max_pulls=150)
        if key:
            log.info("pre-rolled %s; it waits on the pedestal", key)

    # ---------------------------------------------------------------- loop
    def step(self):
        if not self.started_up:
            self.game.ensure_focus()
            fr = snap()
            if not V.in_game(fr):
                self.game.recover("startup: not in game")
            if not self.args.skip_scan:
                self.game.scan_ground()
                self.game.scan_top()
            self.started_up = True
            log.info("startup complete: %s", self.sched.summary())
        now = time.time()
        if self.args.once and len(self.once_done) >= len(FOODS):
            raise Stopped("--once finished")
        # carrying something already: it can only go into its own machine type
        if self.holding:
            food = FOODS[self.holding]
            t = self.sched.next_ready(food.machine, now)
            if t > now:
                log.info("holding %s; waiting for a free %s at %s", food.name, food.machine,
                         time.strftime("%H:%M:%S", time.localtime(t)))
                self.idle_until(t)
            self.trip({food.key})
            return
        wanted = self.sched.wanted(now)
        if self.args.once:
            wanted = [f for f in wanted if f.key not in self.once_done]
        if wanted:
            self.trip({f.key for f in wanted})
            return
        nxt = self.sched.next_event(now)
        if nxt is None:
            if self.args.once:
                raise Stopped("--once: nothing left to do")
            self.idle_until(now + 60)
            return
        wake, food = nxt
        if wake - now > self.T["preroll_window_s"] - 60:
            # far away: sleep until shortly before it, then come back to pre-roll
            log.info("all machines busy; next free: %s at %s (%s)", food.machine,
                     time.strftime("%H:%M:%S", time.localtime(wake)), self.sched.summary())
            self.idle_until(wake - 120)
            return
        self.maybe_preroll()
        self.idle_until(wake)

    def run(self):
        if not self.preflight():
            return 2
        caf = subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
        console.start(self.ctl)
        print("\nRunning. " + console.HELP + "\n(also: Control+Option+P pause/resume, Control+Option+Q quit)\n")
        notify("Sandwich bot started. Touching the trackpad pauses it; type r + Return in its Terminal window to resume.", sound=False)
        if self.args.dry_run:
            try:
                self.game.ensure_focus()
                counts = self.game.dry_roll(self.args.pulls)
                log.info("dry-run label counts: %s", counts)
                print("dry-run results:", counts)
            finally:
                self.inp.release_all()
                caf.terminate()
            return 0
        try:
            while True:
                try:
                    self.step()
                    self.failures = 0
                except Paused:
                    if not self._wait_while_paused():
                        break
                except Stopped as e:
                    log.warning("stopping: %s", e)
                    break
                except NotFocused:
                    self.inp.release_all()
                    roblox.focus()
                    time.sleep(1)
                except NoFreeMachine as e:
                    machine = str(e)
                    log.warning("no empty %s visible; rechecking in %ds", machine, self.T["unknown_recheck_s"])
                    if machine in self.sched.slots:
                        self.sched.presume_busy(machine, self.T["unknown_recheck_s"])
                    else:
                        time.sleep(60)
                except NeedRecovery as e:
                    self._safe_recover(str(e))
                except Exception as e:  # never crash overnight; log, recover, continue
                    log.error("unexpected error: %s\n%s", e, traceback.format_exc())
                    self._safe_recover(f"error: {e}")
                if self.ctl.stopped.is_set():
                    break
        finally:
            self.inp.release_all()
            caf.terminate()
            self.sched.save()
            log.info("final stats: %s", self.sched.stats)
            notify(f"Sandwich bot stopped: {self.ctl.reason or 'exit'}")
        return 0

    def _wait_while_paused(self) -> bool:
        """Block while paused. Returns False if the bot was stopped meanwhile."""
        self.inp.release_all()
        while self.ctl.paused.is_set() and not self.ctl.stopped.is_set():
            time.sleep(0.3)
        if self.ctl.stopped.is_set():
            return False
        roblox.focus()                      # back to Roblox's fullscreen space
        self.game.last_input_time = time.time()
        return True

    def _safe_recover(self, why: str):
        """Recovery that tolerates being paused/stopped half-way."""
        try:
            self._recover(why)
        except Paused:
            self._wait_while_paused()
        except Stopped:
            pass

    def _recover(self, why: str):
        self.failures += 1
        self.sched.count("failures")
        self.inp.release_all()
        try:
            if self.failures >= 3 and self.rescue.available:
                fr = snap()
                self.game.save_debug(fr, "rescue")
                res = self.rescue.ask(fr.img, f"{why}; failures in a row: {self.failures}; "
                                              f"holding: {self.holding}; machines: {self.sched.summary()}")
                if res:
                    self._apply_rescue(res[0])
                    return
            if self.failures >= 8:
                notify(f"Bot is struggling ({why}); still retrying. Check logs/bot.log.")
                time.sleep(30)
            self.game.recover(why)
        except (Paused, Stopped):
            raise
        except NeedRecovery as e:
            log.warning("recovery failed: %s", e)
            time.sleep(min(60, 5 * self.failures))
        except NotFocused:
            roblox.focus()
        except Exception:
            log.error("recovery crashed:\n%s", traceback.format_exc())
            time.sleep(10)

    def _apply_rescue(self, action: str):
        g = self.game
        step = {"walk_forward": "w", "walk_back": "s", "walk_left": "a", "walk_right": "d"}
        if action == "press_home":
            g.home()
        elif action == "go_up":
            g.go_up()
        elif action in ("rotate_left", "rotate_right"):
            g.rotate(-1 if action == "rotate_left" else 1)
        elif action in step:
            self.inp.hold([step[action]], 0.3)
        elif action == "close_purchase_window":
            fr = snap()
            pw = V.purchase_window(fr)
            if pw:
                g.close_purchase(fr, pw)
        elif action == "click_reconnect":
            g.recover("rescue: reconnect")
        elif action == "rejoin_server":
            g.rejoin()
        elif action == "wait":
            time.sleep(8)
        elif action == "stop_and_alert":
            self.ctl.stop("rescue advisor asked for a human")
            notify("STOPPED: the bot could not recover by itself. Please check Roblox.")


def main(argv=None):
    ap = argparse.ArgumentParser(description="My Giant Sandwich AFK bot")
    ap.add_argument("--dry-run", action="store_true", help="pull the lever N times without buying, log labels")
    ap.add_argument("--pulls", type=int, default=100)
    ap.add_argument("--once", action="store_true", help="deliver one of each food, then exit")
    ap.add_argument("--skip-scan", action="store_true", help="skip the startup timer scan")
    ap.add_argument("--no-rescue", action="store_true", help="never call Claude")
    ap.add_argument("--no-preroll", action="store_true")
    ap.add_argument("--no-auto-pause", action="store_true", help="only F8/F9 pause/stop")
    ap.add_argument("--no-monitor-ok", action="store_true", help="run even if the input monitor cannot start")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    setup_logging(args.verbose)
    sys.exit(Bot(args).run())


if __name__ == "__main__":
    main()
