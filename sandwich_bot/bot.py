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
        self.held_failures = 0          # times the held food's machine was not found free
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
            self.held_failures = 0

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
                fr = self.game.snap()
                if not fr.roblox:
                    raise NotFocused("Roblox is not in front")
                if not V.in_game(fr):           # a dialog dims the HUD; a disconnect hides it
                    raise NeedRecovery("state changed while idle")
            if now - self.game.last_input_time >= self.T["anti_afk_every_s"]:
                self.game.anti_afk()
            if now - self.last_summary >= 600:
                self.last_summary = now
                log.info("status: %s | stats %s", self.sched.summary(), self.sched.stats)
            time.sleep(min(2.0, max(0.05, t_end - now)))

    # ---------------------------------------------------------------- trip
    def trip(self, wanted_keys: set[str], deliver: bool = True):
        """Fetch one of ``wanted_keys`` and deliver it. With ``deliver=False``
        (every machine busy) only fetch it and keep it until its machine frees."""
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
            if self.holding:
                raise NoFreeMachine(candidates[0].machine)
            # unknown food that fits nowhere right now: not worth blocking every trip for
            if not g.trash("unknown held food with no free machine"):
                raise NeedRecovery("could not trash the unknown held food")
            return
        lost = FOODS[self.holding] if self.holding else None
        self.holding = None
        if lost is not None:
            # we thought we carried it, but the hands are empty: it went into a
            # machine before an interruption, which may still need starting. Then
            # fetch whatever is wanted now -- not only that food again.
            log.info("not holding %s any more; checking its %s, then choosing again", lost.name, lost.machine)
            wanted_keys = self._wanted_keys()
        try:
            if lost is not None and lost.floor == "top":
                g.go_up()
                g.finish_pending(g.snap(), floor="top", peek=True)
                g.home()
            elif g.finish_pending(fr, floor="ground", peek=lost is not None):
                g.home()
        except NeedRecovery as e:
            log.warning("pending machine: %s", e)
            g.home()
        if deliver:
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
        # money is rarely short: only walk to the Collect pad when the balance is low
        # misreads lose digits or the suffix ('37.78Qa' as '37.7B'), so a single low
        # reading proves nothing: the best of three must be low
        reads = [b for b in (V.read_balance(g.snap()) for _ in range(3)) if b is not None]
        bal = max(reads) if reads else None
        if bal is not None and bal < self.cfg["collect_below"]:
            log.info("balance looks low (%s): collecting", ", ".join(f"{b:.4g}" for b in reads))
            g.collect()
        if not deliver:
            log.info("holding %s until a %s frees up", food.name, food.machine)
            return
        g.deliver(food)
        self.holding = None
        self.once_done.add(food.key)
        g.home()

    def _wanted_keys(self, now: float | None = None) -> set[str]:
        """Foods worth fetching now (a free or unknown machine of their type)."""
        wanted = self.sched.wanted(now or time.time())
        if self.args.once:
            wanted = [f for f in wanted if f.key not in self.once_done]
        return {f.key for f in wanted}

    def _verify_unknowns(self, wanted_keys: set[str]) -> set[str]:
        """Never buy a food whose machines are only 'unknown' (not seen free):
        holding food with nowhere to put it would block every other machine.
        Look first; whatever is still unconfirmed is rechecked later."""
        now = time.time()
        out = set()
        for key in sorted(wanted_keys, key=lambda k: FOODS[k].priority):
            food = FOODS[key]
            # trust 'free' only from a fresh look: an expired timer may have been a
            # misread, and a bought food with nowhere to go blocks every other trip
            last = max(self.game.scanned_at.get(food.floor, 0), self.game.scanned_at.get(food.machine, 0))
            fresh = now - last < (60 if food.floor == "ground" else 120)
            if fresh and self.sched.free_count(food.machine, now) > 0:
                out.add(key)
                continue
            self.game.scan(food.machine)
            if self.sched.free_count(food.machine) > 0:
                out.add(key)
            else:
                self.sched.presume_busy(food.machine, self.T["unknown_recheck_s"])
                log.info("no confirmed free %s; will recheck in %ds", food.machine, self.T["unknown_recheck_s"])
        return out

    # ---------------------------------------------------------------- loop
    def step(self):
        if not self.started_up:
            self.game.ensure_focus()
            fr = self.game.snap()
            if not V.in_game(fr):
                self.game.recover("startup: not in game")
            self.game.normalize_camera("startup")
            if not self.args.skip_scan:
                self.game.scan_ground()
                self.game.scan_top()
            self.started_up = True
            log.info("startup complete: %s", self.sched.summary())
        # a machine loaded but never started earns nothing: start it first. Rows are
        # walked to with the camera squared on the plate, which held food hides:
        # with food in hand that waits until it is delivered
        if not self.holding:
            for m in ("toaster", "pan"):
                if self.game.pending[m]:
                    self.game.start_pending_row(m)
                    return
            # a row whose machines may be mixed up (e.g. after a delivery found by sight)
            for m in list(self.game.rescan):
                self.game.scan(m)
                if m in self.game.rescan:          # could not be read now: not again at once
                    self.game.rescan.discard(m)
                    self.game.scanned_at[m] = 0.0  # ...but soon (the idle recheck)
                return
        now = time.time()
        if self.args.once and len(self.once_done) >= len(FOODS):
            raise Stopped("--once finished")
        foods = self._foods()
        # carrying something already: it can only go into its own machine type
        if self.holding:
            food = FOODS[self.holding]
            if self.held_failures:
                # its machine was not found free: read the real timers again
                self.game.scan(food.machine)
                now = time.time()
            # after a failed look, only timers actually read count for the held food
            t = self.sched.next_ready(food.machine, now, known_only=self.held_failures > 0)
            alt = self.sched.next_event(now, [f for f in foods if f.key != food.key], known_only=True)
            # decide to trash only when the other machine is about to free: until
            # then a hidden machine may turn up free (live: a strudel was trashed
            # for a pan 43 min away, and once a minute before its toaster freed)
            look = self.T["trash_lookahead_s"]
            alt_soon = alt is not None and alt[0] - now <= look
            if alt_soon and (self.held_failures >= 3 or t - alt[0] > self.T["switch_margin_s"]):
                why = (f"no free {food.machine} found {self.held_failures} times" if self.held_failures >= 3 else
                       f"a {alt[1].machine} frees at {_hm(alt[0])}, the {food.machine} only at {_hm(t)}")
                self._drop_held(why)
                return
            # wake for the first read timer, a recheck of machines we cannot see
            # (one may be free), or the moment the trash question comes up
            wake = self.sched.next_ready(food.machine, now) if self.held_failures else t
            if alt is not None and alt[0] - look > now:
                wake = min(wake, alt[0] - look)
            if wake == float("inf"):
                wake = now + 60                  # no timer read for it at all: look again soon
            if wake > now:
                if wake - now > 120 and self._recheck_a_row(now):
                    return                       # time to spare: a row was read again first
                log.info("holding %s; next look for a free %s at %s (%s)", food.name, food.machine,
                         time.strftime("%H:%M:%S", time.localtime(wake)), self.sched.summary())
                self.idle_until(wake)
                return                           # decide again with fresh times
            self.trip({food.key})
            return
        wanted = self._wanted_keys(now)
        if wanted:
            self.trip(wanted)
            return
        # real timers decide what to fetch; an unknown machine's recheck time is not one
        nxt = self.sched.next_event(now, foods, known_only=True) or self.sched.next_event(now, foods)
        if nxt is None:
            if self.args.once:
                raise Stopped("--once: nothing left to do")
            self.idle_until(now + 60)
            return
        # every machine is busy: with time to spare, learn a missing route first
        # (empty-handed: walks to a running machine, never presses anything there)
        wake, food = nxt
        if wake - now > 240 and self.game.learn_a_route(now):
            return
        # then fetch the food whose machine frees first now, and keep it until then
        # (the roll takes a while anyway)
        log.info("all machines busy; a %s frees first, at %s: fetching %s now (%s)", food.machine,
                 time.strftime("%H:%M:%S", time.localtime(wake)), food.name, self.sched.summary())
        self.trip({food.key}, deliver=False)

    def _recheck_a_row(self, now: float) -> bool:
        """With time to spare, read a mapped row not read for a while: a timer
        misread or a delivery that went to a neighbour shows up within minutes
        instead of leaving a machine idle for an hour."""
        g = self.game
        for m in ("toaster", "pan"):
            if g.row_expected(m) is not None and now - g.scanned_at.get(m, 0) > self.T["row_recheck_s"]:
                g.scan_row(m)
                return True
        return False

    def _foods(self):
        """Foods still in play (all of them, or the ones not yet done with --once)."""
        return [f for f in FOODS.values() if not (self.args.once and f.key in self.once_done)]

    def _drop_held(self, why: str):
        """Trash the held food: it is the wrong one to wait with."""
        g = self.game
        fr = g.home()
        if V.holding_food(fr) and not g.trash(why):
            raise NeedRecovery("could not trash the held food")
        self.holding = None

    def run(self):
        if not self.preflight():
            return 2
        caf = subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
        console.start(self.ctl)
        print("\nRunning. " + console.HELP + "\n(also: Control+Option+P pause/resume, Control+Option+Q quit)\n")
        notify("Sandwich bot started. Touching the trackpad pauses it; resume with Control+Option+P or the Sandwich Bot window.", sound=False)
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
                    # holding food blocks everything else: look again soon
                    # holding food: look again in a minute (a timer read a little early),
                    # after that at the usual pace for machines hidden from view
                    recheck = 60 if self.holding and not self.held_failures else self.T["unknown_recheck_s"]
                    if self.holding:
                        self.held_failures += 1
                    log.warning("no empty %s visible; rechecking in %ds", machine, recheck)
                    if machine in self.sched.slots:
                        self.sched.presume_busy(machine, recheck)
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
        # the user may have scrolled or dragged the camera meanwhile: the next Home
        # checks the view and puts it back to the standard one
        self.game.invalidate_home()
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
                fr = self.game.snap()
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
            fr = self.game.snap()
            pw = V.purchase_window(fr) if g.is_roblox(fr) and not V.in_game(fr) else None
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


def _hm(t: float) -> str:
    return "an unknown time" if t == float("inf") else time.strftime("%H:%M:%S", time.localtime(t))


def main(argv=None):
    ap = argparse.ArgumentParser(description="My Giant Sandwich AFK bot")
    ap.add_argument("--dry-run", action="store_true", help="pull the lever N times without buying, log labels")
    ap.add_argument("--pulls", type=int, default=100)
    ap.add_argument("--once", action="store_true", help="deliver one of each food, then exit")
    ap.add_argument("--skip-scan", action="store_true", help="skip the startup timer scan")
    ap.add_argument("--no-rescue", action="store_true", help="never call Claude")
    ap.add_argument("--no-auto-pause", action="store_true", help="only F8/F9 pause/stop")
    ap.add_argument("--no-monitor-ok", action="store_true", help="run even if the input monitor cannot start")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    setup_logging(args.verbose)
    try:
        sys.exit(Bot(args).run())
    except KeyboardInterrupt:          # Control-C / the runner's 'stop': already cleaned up
        log.info("stopped")
        sys.exit(0)


if __name__ == "__main__":
    main()
