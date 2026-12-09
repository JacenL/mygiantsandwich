"""Game actions built on perception + guarded inputs.

Every action re-reads the screen before acting. Nothing here can press E on
anything but the whitelisted prompts, and a purchase window is only ever
closed with its X (or input stops entirely).
"""
from __future__ import annotations

import logging
import math
import time

from . import roblox
from . import textmatch as tm
from . import vision as V
from .capture import Frame, snap
from .config import FOODS, Food
from .inputs import Controller, Inputs
from .notify import notify
from .scheduler import Scheduler

log = logging.getLogger("bot.game")


class NeedRecovery(Exception):
    """Something unexpected: go Home / reconnect / rejoin, then retry."""


class NoFreeMachine(Exception):
    """Holding food but no empty machine of that type could be found."""


class Game:
    def __init__(self, cfg: dict, inputs: Inputs, ctl: Controller, sched: Scheduler, env: dict,
                 rescue=None, debug_dir: str | None = None):
        self.cfg = cfg
        self.inp = inputs
        self.ctl = ctl
        self.sched = sched
        self.env = env
        self.rescue = rescue
        self.debug_dir = debug_dir
        self.T = cfg["timing"]
        self.S = cfg["screen"]
        self.anchor = tuple(self.S["char_anchor"])
        self.private_failures = 0
        for k in [k for k in sched.learned if k.startswith("part_")]:
            sched.learned.pop(k)
        self.last_input_time = time.time()

    # ---------------------------------------------------------------- basics
    def snap(self) -> Frame:
        return snap()

    def sleep(self, s: float):
        """Interruptible sleep (pause/stop take effect within ~50 ms)."""
        end = time.time() + s
        while time.time() < end:
            self.ctl.check()
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def px_to_pts(self, fr: Frame, x: float, y: float) -> tuple[float, float]:
        return self.inp.to_points(x, y, fr.W, fr.H)

    def save_debug(self, fr: Frame, tag: str, boxes=()):
        """Save a half-size copy of a Roblox frame, optionally with (x0, y0, x1, y1, bgr) boxes."""
        if not self.debug_dir:
            return
        import os
        import cv2
        os.makedirs(self.debug_dir, exist_ok=True)
        p = os.path.join(self.debug_dir, f"{time.strftime('%Y%m%d-%H%M%S')}_{tag}.jpg")
        img = fr.img.copy() if boxes else fr.img
        for x0, y0, x1, y1, col in boxes:
            cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), col, 6)
        cv2.imwrite(p, cv2.resize(img, (fr.W // 2, fr.H // 2)), [cv2.IMWRITE_JPEG_QUALITY, 70])
        log.info("saved debug frame %s", p)

    # ---------------------------------------------------------------- safety
    def guard(self, fr: Frame | None = None) -> Frame:
        """Handle purchase windows / disconnects before doing anything else."""
        fr = fr or self.snap()
        if V.in_game(fr):
            return fr        # a purchase window or disconnect box always dims the HUD
        pw = V.purchase_window(fr)
        if pw is not None:
            self.close_purchase(fr, pw)
            raise NeedRecovery("purchase window was open (closed with X)")
        if V.disconnected(fr):
            raise NeedRecovery("disconnected")
        return fr

    def close_purchase(self, fr: Frame, pw: V.PurchaseWindow):
        """The ONLY interaction ever allowed with a purchase window: its X."""
        self.sched.count("purchase_windows")
        self.save_debug(fr, "purchase_window")
        for attempt in range(3):
            if pw is None:
                notify("A Robux purchase window opened and was closed with its X. No purchase was made.")
                return
            if pw.x_point is None:
                self.ctl.stop("purchase window open but its X could not be located safely -- "
                              "close it yourself (click the X, NOT Buy)")
                notify("STOPPED: a Robux purchase window is open and the bot could not find its X. "
                       "Close it yourself with the X (never Buy).")
                self.ctl.check()
            xp, yp = self.px_to_pts(fr, *pw.x_point)
            log.warning("closing purchase window via X at %s (attempt %d)", pw.x_point, attempt + 1)
            self.inp.click(xp, yp)
            self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)  # park cursor away from the dialog
            time.sleep(1.0)
            fr = self.snap()
            pw = V.purchase_window(fr)
        if pw is not None:
            self.ctl.stop("purchase window would not close")
            notify("STOPPED: a Robux purchase window would not close. Close it yourself with the X.")
            self.ctl.check()
        notify("A Robux purchase window opened and was closed with its X. No purchase was made.")

    # ---------------------------------------------------------------- prompts
    def press_e(self, expected: str, *, food: Food | None = None) -> bool:
        """Press E only if the visible prompt is exactly the expected action."""
        fr = self.snap()
        if not V.in_game(fr):   # HUD dimmed/covered: check for a purchase window
            pw = V.purchase_window(fr)
            if pw is not None:
                self.close_purchase(fr, pw)
                raise NeedRecovery("purchase window was open")
            return False        # something covers the HUD: never press E blind
        p = V.find_prompt(fr)
        if p is None:
            return False
        if p.forbidden or p.action != expected:
            if p.forbidden or p.raw:
                log.info("refused E: saw %r (wanted %r)", p, expected)
            return False
        if expected == "Buy Food":
            if V.holding_food(fr):
                log.info("refused Buy: already holding food (would replace it)")
                return False
            got, _ = tm.match_food(p.obj)
            if food is None or got != food.key:
                log.info("refused Buy: prompt object %r is not %s", p.obj, food.name if food else None)
                return False
        hold = self.T["lever_hold_s"] if expected == "Pull Lever" else 0.06
        self.inp.tap("e", hold_s=hold)
        self.last_input_time = time.time()
        return True

    # ----------------------------------------------------------- navigation
    def ensure_focus(self):
        if not roblox.frontmost_is_roblox():
            roblox.focus()
            if not roblox.frontmost_is_roblox():
                raise NeedRecovery("could not bring Roblox to the front")

    def home(self) -> Frame:
        """Teleport to the lever; verified by the 'Pull Lever' prompt."""
        for attempt in range(4):
            self.ensure_focus()
            fr = self.guard()
            if not V.in_game(fr):
                raise NeedRecovery("not in game")
            self.close_emote_wheel(fr)
            self.inp.click_norm(*self.S["home_btn"])
            self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)   # cursor out of the way
            self.sleep(self.T["after_home_s"])
            fr = self.guard()
            p = V.find_prompt(fr)
            if not (p and p.action == "Pull Lever"):
                # the prompt can take a moment to appear after the teleport
                self.sleep(0.6)
                fr = self.snap()
                p = V.find_prompt(fr)
            if p and p.action == "Pull Lever":
                # Home does not reset the camera: square it up on the sandwich
                return self.align_camera()
            log.info("home: no Pull Lever prompt yet (attempt %d) %s", attempt + 1, p)
        raise NeedRecovery("Home did not reach the lever")

    def _plate_x(self, fr: Frame) -> float | None:
        """Screen x (0..1) of the pedestal/plate: the Collect label, or the
        food label floating over the pedestal when food hides 'Collect'."""
        c = V.find_collect(fr)
        if c is not None:
            return c.x / fr.W
        lab = V.read_label(fr)
        if lab is not None:
            return lab.cx / fr.W
        return None

    def close_emote_wheel(self, fr: Frame | None = None) -> bool:
        """Roblox's emote wheel ('Select an Emote', opened by '.') covers the
        screen. '.' toggles it closed; that is the only time '.' is pressed."""
        fr = fr or self.snap()
        if not [b for b in fr.text if "select an emote" in b.text.lower()]:
            return False
        log.warning("emote wheel is open; closing it")
        self.inp.tap("period", 0.06)
        self.sleep(0.5)
        return True

    def align_camera(self, max_steps: int = 24) -> Frame:
        """Turn the camera (arrow keys) until the 'Collect' label over the
        sandwich plate is centred, i.e. the standard view from the lever."""
        fr, ok = self.center_on(self._plate_x, what="plate", max_steps=max_steps, sweep=True)
        if not ok:
            log.warning("camera alignment did not converge")
        return fr

    def center_on(self, locate_x, *, what: str, target: float = 0.5, tol: float = 0.04,
                  max_steps: int = 12, sweep: bool = False) -> tuple[Frame, bool]:
        """Turn the camera (arrow keys) until ``locate_x(frame)`` -> normalised x
        sits at ``target``. When the thing is not in view: sweep right if
        ``sweep``, otherwise give up. Returns (last frame, converged)."""
        # measured live: Right arrow moves things LEFT on screen (+1), ~0.7 screen-widths/s
        cam_dir = self.sched.learned.get("cam_dir", 1)
        last_x = last_key = last_dur = None
        strikes = 0                 # consecutive plausible moves the wrong way
        undone = False
        fr = self.snap()
        for step in range(max_steps):
            x = locate_x(fr)
            if x is None:
                if not sweep:
                    if last_key is not None and not undone:
                        # lost it after a turn: turn back once and look again
                        undone = True
                        self.inp.hold(["left" if last_key == "right" else "right"], last_dur)
                        self.sleep(0.3)
                        fr = self.snap()
                        last_x = last_key = None
                        continue
                    return fr, False
                # looking away from it: sweep in one direction
                self.inp.hold(["right"], 0.25)
                self.sleep(0.3)
                fr = self.snap()
                last_x = None
                continue
            dx = x - target
            if abs(dx) <= tol:
                log.info("camera aligned (%s x=%.3f, %d steps)", what, x, step)
                return fr, True
            # cam_dir=+1: pressing Right moves targets left -> press Right when the target is right of target
            k = "right" if (dx > 0) == (cam_dir > 0) else "left"
            if last_x is not None:
                moved = x - last_x
                expect = (-1 if (last_key == "right") == (cam_dir > 0) else 1) * 0.7 * last_dur
                if abs(moved) > 3 * abs(expect) + 0.06:
                    # far more than one key press can turn: the camera popped in/out
                    # against a wall, or a different sign was read -- not a direction clue
                    log.info("camera: view jumped (%s x %.3f -> %.3f); keeping direction", what, last_x, x)
                    strikes = 0
                elif moved * expect < 0 and abs(moved) > 0.02:
                    strikes += 1
                    if strikes >= 2:            # twice the wrong way: our idea of the direction was wrong
                        cam_dir = -cam_dir
                        self.sched.learned["cam_dir"] = cam_dir
                        log.info("camera: flipping direction (cam_dir=%d)", cam_dir)
                        k = "left" if k == "right" else "right"
                        strikes = 0
                else:
                    strikes = 0
            dur = max(0.03, min(0.3, abs(dx) * 1.1))
            log.info("align step %d: %s x=%.3f -> %s %.2fs", step, what, x, k, dur)
            self.inp.hold([k], dur)
            last_x, last_key, last_dur = x, k, dur
            self.sleep(0.25)
            fr = self.snap()
        return fr, False

    def go_up(self) -> Frame:
        fr = self.guard()
        if V.floor(fr) == "top":
            return fr
        for attempt in range(3):
            self.inp.click_norm(*self.S["floor_btn"])
            self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
            self.sleep(self.T["after_floor_s"])
            fr = self.guard()
            if V.floor(fr) == "top":
                return fr
        raise NeedRecovery("could not go to the top floor")

    def rotate(self, direction: int = 1):
        """Turn the camera ~45° (arrow keys; right-drag fallback via config)."""
        if self.cfg.get("rotate_method", "keys") == "drag":
            self.inp.right_drag(self.cfg.get("rotate_drag_pts", 120) * direction)
        else:
            self.inp.hold(["right" if direction > 0 else "left"], self.cfg["servo"]["rotate_key_ms"] / 1000)
        self.sleep(0.15)

    def servo(self, locate, arrived, *, max_steps: int | None = None, search_rotations: int = 8):
        """Walk until ``arrived(frame)``; steer towards ``locate(frame)`` -> (nx, ny)."""
        sv = self.cfg["servo"]
        max_steps = max_steps or sv["max_steps"]
        ax, ay = self.anchor
        last = None
        stuck = 0
        rotations = 0
        for step in range(max_steps):
            fr = self.snap()
            if V.purchase_window(fr):
                self.guard(fr)
            if arrived(fr):
                return fr
            tgt = locate(fr)
            if tgt is None:
                if rotations >= search_rotations:
                    return None
                rotations += 1
                self.rotate(1)
                continue
            dx, dy = tgt[0] - ax, tgt[1] - ay
            keys = []
            if dx > sv["tol_x"]:
                keys.append("d")
            elif dx < -sv["tol_x"]:
                keys.append("a")
            if dy < -sv["tol_y"]:
                keys.append("w")
            elif dy > sv["tol_y"]:
                keys.append("s")
            if not keys:
                keys = ["w"]
            dist = math.hypot(dx, dy)
            ms = max(sv["min_ms"], min(sv["max_ms"], sv["min_ms"] + dist * 1100))
            self.inp.hold(keys, ms / 1000)
            self.last_input_time = time.time()
            if last is not None and math.hypot(tgt[0] - last[0], tgt[1] - last[1]) < 0.004:
                stuck += 1
            else:
                stuck = 0
            if stuck >= 3:
                log.info("servo: stuck, side-stepping")
                self.inp.hold(["s"], 0.2)
                self.inp.hold(["a" if step % 2 else "d"], 0.35)
                stuck = 0
            last = tgt
        return None

    # ------------------------------------------------------------- the lever
    def roll(self, wanted: set[str], max_pulls: int | None = None) -> str | None:
        """Pull the lever until a wanted target sits on the pedestal."""
        max_pulls = max_pulls or self.T["max_pulls"]
        fr = self.snap()
        p = V.find_prompt(fr)
        if not (p and p.action == "Pull Lever"):
            fr = self.home()
        # something good may already be waiting (pre-roll)
        lab = V.read_label(fr)
        if lab and lab.food in wanted and lab.confident:
            self.sleep(0.15)
            lab2 = V.read_label(self.snap())
            if lab2 and lab2.food == lab.food:
                log.info("pedestal already has %s", lab.food)
                return lab.food
        prev_name = lab.name if lab else None
        pulls = 0
        while pulls < max_pulls:
            if pulls and pulls % 20 == 0:
                self.guard()
            if not self.press_e("Pull Lever"):
                self.sleep(0.25)
                fr = self.snap()
                p = V.find_prompt(fr)
                if not (p and p.action == "Pull Lever"):
                    self.home()
                continue
            pulls += 1
            self.sched.stats["pulls"] = self.sched.stats.get("pulls", 0) + 1
            t0 = time.time()
            deadline = t0 + self.T["label_wait_s"]
            confirm = None
            seen = None
            while time.time() < deadline:
                time.sleep(self.T["label_poll_s"])
                lab = V.read_label(self.snap())
                if lab is None:
                    continue
                age = time.time() - t0
                # a label identical to the previous one this early is stale
                if (lab.name == prev_name and age < 0.9) or age < 0.3:
                    continue
                seen = lab
                if lab.food in wanted:
                    # never pull over a possible target: keep reading until it is confirmed
                    deadline = max(deadline, time.time() + 1.5)
                    if not lab.confident:
                        continue
                    if confirm == lab.food:
                        log.info("rolled %s after %d pulls", lab.food, pulls)
                        self.sched.save()
                        return lab.food
                    confirm = lab.food
                    continue
                if lab.food is None and lab.rarity and confirm is None:
                    prev_name = lab.name
                    break
            else:
                prev_name = seen.name if seen else None
            if pulls % 10 == 0:
                log.info("roll: %d pulls so far (last label %s)", pulls, seen)
        self.sched.save()
        log.warning("no wanted food after %d pulls", pulls)
        return None

    def buy(self, food: Food) -> bool:
        """Step onto the pedestal and buy the food (only if not holding)."""
        for i in range(14):
            fr = self.snap()
            if V.holding_food(fr):
                return True
            p = V.find_prompt(fr)
            if p and p.action == "Buy Food":
                got, _ = tm.match_food(p.obj)
                if got != food.key:
                    log.warning("pedestal holds %r, not %s", p.obj, food.name)
                    return False
                if self.press_e("Buy Food", food=food):
                    for _ in range(10):
                        self.sleep(0.2)
                        if V.holding_food(self.snap()):
                            log.info("bought %s", food.name)
                            return True
                continue
            self.inp.hold(["w"], 0.14)
        log.warning("could not buy %s", food.name)
        return False

    def collect(self) -> bool:
        """Walk onto the green Collect pad behind the pedestal."""
        fr = self.snap()
        bal0 = V.read_balance(fr)

        def locate(f: Frame):
            cc = V.find_collect(f)
            if cc is None:
                return 0.5, 0.35          # straight ahead (the pad is just past the pedestal)
            return cc.x / f.W, cc.y / f.H + 0.12

        def arrived(f: Frame):
            bal = V.read_balance(f)
            return bal is not None and bal0 is not None and bal0 * 1.0000001 < bal < bal0 * 1.5

        got = self.servo(locate, arrived, max_steps=12, search_rotations=0)
        if got is not None:
            self.sched.count("collects")
            log.info("collected (balance %.4g -> %.4g)", bal0 or 0, V.read_balance(got) or 0)
            return True
        log.info("collect: balance did not go up (pad empty or not reached)")
        return False

    # ------------------------------------------------------------ delivering
    def deliver(self, food: Food) -> float:
        """Carry the held food into an empty machine and start it. Returns ready_at."""
        if food.floor == "top":
            self.go_up()
            if self.finish_pending(self.snap(), floor="top"):
                # starting it turned the camera: back to the usual view of the boards
                self.home()
                self.go_up()
        ax, ay = self.anchor

        def locate(f: Frame):
            ts = V.machine_targets(f, food.machine, self.cfg)
            if not ts:
                return None
            best = min(ts, key=lambda t: (not t.has_sign,
                                          math.hypot(t.blob.cx / f.W - ax, t.blob.cy / f.H - ay)))
            b = best.blob
            return b.cx / f.W, (b.y1 - 0.25 * (b.y1 - b.y0)) / f.H

        def arrived(f: Frame):
            p = V.find_prompt(f)
            return bool(p and p.action == "Insert")

        fr = self.servo(locate, arrived)
        if fr is None:
            if not V.machine_targets(self.snap(), food.machine, self.cfg):
                raise NoFreeMachine(food.machine)
            raise NeedRecovery(f"could not reach an empty {food.machine}")
        if not self.press_e("Insert"):
            raise NeedRecovery("Insert prompt vanished")
        self.sleep(0.6)
        fr = self.snap()
        if V.holding_food(fr):
            raise NeedRecovery("still holding food after Insert")
        ready_at = self.activate(food)
        self.sched.started(food.machine, ready_at)
        self.sched.count("delivered", food=food.key)
        log.info("started %s -> ready in %d min | %s", food.name, int((ready_at - time.time()) / 60),
                 self.sched.summary())
        return ready_at

    def _find_sign(self, fr: Frame, text: str):
        hits = [b for b in fr.text if tm.ratio(b.text, text) >= 0.7]
        if not hits:
            hits = [b for b in fr.ocr((0, 0.11, 0.885, 0.9)) if tm.ratio(b.text, text) >= 0.7]
        return max(hits, key=lambda b: b.h) if hits else None

    def _read_started_timer(self, fr: Frame, near, food: Food, fresh_s: int = 20) -> int | None:
        """A timer of this food that started within the last ``fresh_s`` seconds
        (so a machine started earlier in view is never mistaken for this one)."""
        if near is not None:
            h = max(near.h, 20)
            roi = ((near.cx - 6 * h) / fr.W, (near.cy - 3 * h) / fr.H, (near.cx + 6 * h) / fr.W, (near.cy + 3 * h) / fr.H)
            signs = V.read_signs(fr, tuple(max(0.0, min(1.0, v)) for v in roi))
        else:
            signs = V.read_signs(fr, (0, 0.11, 0.885, 0.9))
        good = [s.seconds for s in signs if s.seconds is not None and food.cook_s - fresh_s <= s.seconds <= food.cook_s]
        return max(good) if good else None

    def activate(self, food: Food) -> float:
        """Click the machine's start part (lever/knob/knife) and confirm the timer.

        After walking, the camera keeps whatever angle it had, so the part can be
        off-screen or behind the paid buttons: first turn the camera to centre the
        machine's CLICK sign. Then click the part that pulses green (only a loaded,
        unstarted machine's part does), and confirm on the sign itself. The older
        hover search is the last resort."""
        sign = None
        fr = self.snap()
        for _ in range(5):                       # the sign can take a moment to change
            sign = self._find_sign(fr, food.start_sign)
            if sign is not None:
                break
            s = self._read_started_timer(fr, None, food)
            if s is not None:                    # already running (e.g. second attempt)
                return time.time() + s
            self.sleep(0.4)
            fr = self.snap()
        # centre the sign; when it is not in view at all, sweep the camera round to find it
        fr, sign = self.face_sign(food, sweep=sign is None)
        for attempt in range(2):
            found = self._start_part(food, sign)
            if found is None:
                break
            part, how = found
            nx, ny = part.cx / fr.W, part.cy / fr.H
            log.info("clicking the %s's %s (%s) at (%.3f, %.3f)", food.machine,
                     food.start_sign.split()[-1].lower(), how, nx, ny)
            self.guard()                         # final safety: no purchase window, then click
            t_click = time.time()
            self.inp.click(*self.px_to_pts(fr, part.cx, part.cy))
            self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
            ready_at = self._confirm_started(food, sign, t_click, part if how == "pulsing" else None)
            if ready_at is not None:
                return ready_at
            log.info("%s did not start after clicking (attempt %d)", food.name, attempt + 1)
        return self._hover_search(food, sign)

    def face_sign(self, food: Food, sweep: bool = False) -> tuple[Frame, object]:
        """Turn the camera until the machine's CLICK sign is centred (with
        ``sweep``, first turn round until it comes into view). Returns the new
        frame and the sign as seen in it (None if it was not found)."""
        def sx(f: Frame):
            s = self._find_sign(f, food.start_sign)
            return None if s is None else s.cx / f.W

        self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
        if sweep:
            log.info("'%s' sign not in view; turning to look for it", food.start_sign)
        self.center_on(sx, what=food.start_sign.lower(), target=0.5, tol=0.05,
                       max_steps=26 if sweep else 8, sweep=sweep)
        self.sleep(0.3)                          # let the camera settle before sampling
        fr = self.snap()
        return fr, self._find_sign(fr, food.start_sign)

    def _start_part(self, food: Food, sign) -> tuple[V.Blob, str] | None:
        """The part to click: the green part that pulses (sampled over ~1.4 s),
        nearest the CLICK sign. For a pan, a solid green knob below the sign is
        accepted too (the knob is green whatever the pulse phase)."""
        frames = self._sample(7)
        fr = frames[-1]
        cands = [(p, "pulsing") for p in V.pulsing_parts(frames, self.cfg)]
        if not cands and food.machine == "pan":
            cands = [(p, "green") for p in V.green_parts(fr, self.cfg) if sign is None or p.cy > sign.cy]
        h = max(sign.h, 0.02 * fr.H) if sign is not None else 0.03 * fr.H
        ref = (sign.cx, sign.cy) if sign is not None else (self.anchor[0] * fr.W, self.anchor[1] * fr.H)

        def ok(p: V.Blob) -> bool:
            nx, ny = p.cx / fr.W, p.cy / fr.H
            if not (0.02 < nx < 0.88 and 0.12 < ny < 0.9) or self.inp.in_no_click(nx, ny):
                return False
            if sign is not None and sign.x0 - h <= p.cx <= sign.x1 + h and sign.y0 - h <= p.cy <= sign.y1 + h:
                return False                     # the sign's own lettering
            return abs(p.cx - ref[0]) <= 18 * h and abs(p.cy - ref[1]) <= 18 * h

        allc = cands
        cands = [c for c in cands if ok(c[0])]
        best = min(cands, key=lambda c: math.hypot(c[0].cx - ref[0], c[0].cy - ref[1])) if cands else None
        boxes = [(p.x0, p.y0, p.x1, p.y1, (0, 255, 255)) for p, _ in allc]
        if sign is not None:
            boxes.append((sign.x0, sign.y0, sign.x1, sign.y1, (0, 0, 255)))
        if best is not None:
            boxes.append((best[0].x0, best[0].y0, best[0].x1, best[0].y1, (255, 0, 255)))
        self.save_debug(fr, f"start_{food.machine}", boxes)
        if best is None:
            log.info("no pulsing/green %s part found near the sign (%d elsewhere)", food.machine, len(allc))
        return best

    def _sample(self, n: int, gap: float = 0.2) -> list[Frame]:
        """``n`` frames ``gap`` seconds apart (7 x 0.2 s covers one ~1.2 s pulse)."""
        frames = []
        for i in range(n):
            frames.append(self.snap())
            if i < n - 1:
                self.sleep(gap)
        return frames

    def _confirm_started(self, food: Food, sign, t_click: float, part=None,
                         waits=(0.7, 0.7, 0.9, 1.2)) -> float | None:
        """ready_at from this machine's fresh timer, read on its sign (or anywhere
        in view when the sign is unknown). When the timer cannot be read (the
        board's knife chops in front of its screen) it started at the click if the
        CLICK sign has gone from its place in two reads running, or -- with no sign
        in view -- if the clicked ``part`` no longer pulses. None: not started."""
        gone = 0
        for w in waits:
            self.sleep(w)
            f = self.snap()
            s = self._read_started_timer(f, sign, food)
            if s is not None:
                return time.time() + s
            if sign is not None:
                gone = 0 if self._sign_still_there(f, food, sign) else gone + 1
                if gone >= 2:
                    log.info("%s timer hidden, but the '%s' sign is gone: started", food.name, food.start_sign)
                    return t_click + food.cook_s
        if part is not None:
            pad = 0.02 * f.H
            still = any(b.x0 - pad <= part.cx <= b.x1 + pad and b.y0 - pad <= part.cy <= b.y1 + pad
                        for b in V.pulsing_parts(self._sample(7), self.cfg))
            if not still:
                log.info("%s timer not readable, but the clicked part stopped pulsing: started", food.name)
                return t_click + food.cook_s
        return None

    def _sign_still_there(self, f: Frame, food: Food, sign) -> bool:
        h = max(sign.h, 20)
        roi = ((sign.cx - 5 * h) / f.W, (sign.cy - 2.5 * h) / f.H, (sign.cx + 5 * h) / f.W, (sign.cy + 2.5 * h) / f.H)
        return any(tm.ratio(b.text, food.start_sign) >= 0.7
                   for b in f.ocr(tuple(max(0.0, min(1.0, v)) for v in roi)))

    def _hover_search(self, food: Food, sign) -> float:
        """Last resort: hover candidate points until something lights up green,
        click it, and check for a fresh timer."""
        fr = self.snap()
        ax, ay = self.anchor
        pts: list[tuple[float, float, str]] = []   # (x px, y px, how)
        seen: set[tuple[int, int]] = set()

        def add(x: float, y: float, how: str):
            k = (int(x // 25), int(y // 25))
            if k not in seen and 0.02 * fr.W < x < 0.88 * fr.W and 0.12 * fr.H < y < 0.9 * fr.H:
                seen.add(k)
                pts.append((x, y, how))

        # 1) relative to the CLICK sign (offsets measured from the recordings)
        h = max(sign.h, 30.0) if sign is not None else 0.03 * fr.H
        if sign is not None:
            prior = {"toaster": (0.2, -3.5), "pan": (-2.9, 5.6), "board": (0.3, 5.9)}[food.machine]
            for r in range(0, 4):
                for i in range(-r, r + 1):
                    for j in range(-r, r + 1):
                        if max(abs(i), abs(j)) == r:
                            add(sign.cx + (prior[0] + i * 0.8) * h, sign.cy + (prior[1] + j * 0.8) * h, "sign")
        # 2) a grid around the character, nearest first
        grid = [(ax + i * 0.03, ay + j * 0.04) for i in range(-9, 10) for j in range(-9, 5)]
        grid.sort(key=lambda p: math.hypot(p[0] - ax, (p[1] - ay) * 0.8))
        for gx, gy in grid:
            add(gx * fr.W, gy * fr.H, "grid")
        win = int(max(2.5 * h, 0.04 * fr.H))
        for (x, y, how) in pts[:260]:
            nx, ny = x / fr.W, y / fr.H
            if not (0.02 < nx < 0.88 and 0.12 < ny < 0.9) or self.inp.in_no_click(nx, ny):
                continue
            x0, y0, x1, y1 = int(max(0, x - win)), int(max(0, y - win)), int(min(fr.W, x + win)), int(min(fr.H, y + win))
            base = V.hover_green(self.snap().img[y0:y1, x0:x1], self.cfg)
            xp, yp = self.px_to_pts(fr, x, y)
            self.inp.move(xp, yp)
            time.sleep(0.09)
            after = V.hover_green(self.snap().img[y0:y1, x0:x1], self.cfg)
            if after - base >= max(400, self.cfg["hover_min_delta_frac"] * fr.W * fr.H):
                log.info("hover hit for %s (%s) at (%.3f, %.3f) [+%d green px]", food.machine, how, nx, ny, after - base)
                self.guard()                     # final safety: no purchase window, then click
                t_click = time.time()
                self.inp.click(xp, yp)
                self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
                ready_at = self._confirm_started(food, sign, t_click, waits=(0.9, 0.8, 0.8))
                if ready_at is not None:
                    return ready_at
        self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
        raise NeedRecovery(f"could not find the {food.start_sign.split()[-1].lower()} to click")

    def finish_pending(self, fr: Frame, floor: str) -> bool:
        """A machine on this floor shows 'CLICK LEVER/KNOB/KNIFE' (loaded but never
        started, e.g. after an interrupted trip): walk to it and start it."""
        want = {"ground": ("strudel", "raspberry"), "top": ("kiwi",)}[floor]
        pend = [(k, b) for k, b in V.click_signs(fr) if k in want]
        if not pend:
            return False
        key, _ = max(pend, key=lambda kb: kb[1].h)
        food = FOODS[key]
        log.warning("found a loaded but unstarted %s; starting it", food.machine)

        def locate(f: Frame):
            ps = [b for k, b in V.click_signs(f) if k == key]
            if not ps:
                return None
            b = max(ps, key=lambda b: b.h)
            return b.cx / f.W, min(0.9, b.cy / f.H + 0.18)

        def arrived(f: Frame):
            ps = [b for k, b in V.click_signs(f) if k == key]
            return bool(ps) and max(b.h for b in ps) >= 0.035 * f.H

        got = self.servo(locate, arrived, max_steps=25, search_rotations=0)
        if got is None:
            log.warning("could not reach the unstarted %s", food.machine)
            return False
        ready_at = self.activate(food)
        self.sched.started(food.machine, ready_at)
        log.info("started pending %s -> ready in %d min", food.name, int((ready_at - time.time()) / 60))
        return True

    # ----------------------------------------------------------- scanning
    def scan_ground(self) -> None:
        """Read toaster + pan timers from the Home view."""
        fr = self.home()
        signs = V.read_signs(fr, tuple(self.S["ground_timer_band"]))
        c = V.find_collect(fr)
        mid = c.x if c else fr.W * 0.47
        toasters = [s for s in signs if s.x < mid]
        pans = [s for s in signs if s.x >= mid]
        for machine, ss in (("toaster", toasters), ("pan", pans)):
            timers = [s.seconds for s in ss if s.seconds is not None]
            frees = sum(1 for s in ss if s.seconds is None)
            self.sched.observe(machine, timers, frees)
        log.info("ground scan: %s", self.sched.summary())

    def scan_top(self) -> None:
        """Go up, turn the camera a full circle, collect distinct board timers."""
        self.go_up()
        seen: list[tuple[float, int]] = []   # (time read, seconds) -> ready_at
        frees = 0   # most 'PLACE FOOD' signs visible in any single view (a safe lower bound)
        for i in range(9):
            fr = self.snap()
            in_view = 0
            for s in V.read_signs(fr, (0, 0.12, 0.885, 0.85)):
                if s.seconds is None:
                    in_view += 1
                else:
                    seen.append((fr.ts, s.seconds))
            frees = max(frees, in_view)
            self.rotate(1)
        ready = sorted(t + s for t, s in seen)
        distinct: list[float] = []
        for r in ready:
            if all(abs(r - d) > 8 for d in distinct):
                distinct.append(r)
        now = time.time()
        timers = [int(r - now) for r in distinct if r > now][: self.sched.n]
        # boards never seen stay 'unknown' (None) -- never assumed free
        self.sched.observe("board", timers, frees, complete=True)
        log.info("top scan: %s", self.sched.summary())
        self.home()

    # ------------------------------------------------------------- recovery
    def wait_in_game(self, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.ctl.check()
            fr = self.snap()
            if V.purchase_window(fr):
                self.guard(fr)
            if V.in_game(fr):
                return True
            time.sleep(2)
        return False

    def recover(self, why: str) -> None:
        """Get back to a known state: in game, at the lever."""
        log.warning("recovering: %s", why)
        fr = self.snap()
        pw = V.purchase_window(fr)
        if pw:
            self.close_purchase(fr, pw)
            fr = self.snap()
        dc = V.disconnected(fr)
        if dc and dc.reconnect is not None:
            log.warning("disconnected (%s) -> Reconnect", dc.text)
            self.ensure_focus()
            xp, yp = self.px_to_pts(fr, dc.reconnect.cx, dc.reconnect.cy)
            self.inp.click(xp, yp)
            if self.wait_in_game(90):
                self.sched.count("rejoins")
                self.sleep(4)  # let the mic toast clear
                self.home()
                return
        if roblox.is_running():
            # a toast (e.g. the microphone notice) can hide the HUD for a few seconds
            if not roblox.frontmost_is_roblox():
                roblox.focus()
            if V.in_game(fr) or self.wait_in_game(15):
                self.ensure_focus()
                self.home()
                return
        if roblox.is_running() and V.loading_screen(fr):
            if self.wait_in_game(60):
                self.sleep(4)
                self.home()
                return
        self.rejoin()

    def rejoin(self) -> None:
        link = self.env.get("ROBLOX_SERVER_LINK", "")
        private = roblox.deep_link_private(link) if link else None
        use_public = private is None or self.private_failures >= 3
        url = roblox.deep_link_public(self.cfg["roblox"]["place_id"]) if use_public else private
        log.warning("rejoining (%s)", "PUBLIC server" if use_public else "private server")
        if roblox.is_running():
            roblox.quit_app()
        roblox.open_url(url)
        ok = self.wait_in_game(150)
        if ok:
            self.sched.count("rejoins")
            if use_public and private:
                notify("Could not join the private server 3 times; playing on a public server instead.")
            self.private_failures = 0 if not use_public else self.private_failures
            roblox.focus()
            self.sleep(5)  # mic toast
            self.home()
            return
        if not use_public:
            self.private_failures += 1
        raise NeedRecovery("rejoin timed out")

    def identify_held(self) -> Food | None:
        """Best guess of the carried food after a restart: the matching machines
        glow green. Returns None when it cannot tell (caller then tries each)."""
        fr = self.home()
        best, best_n = None, 0
        for f in FOODS.values():
            if f.floor != "ground":
                continue
            n = sum(b.area for b in V.green_blobs(fr, f.machine, self.cfg))
            if n > best_n:
                best, best_n = f, n
        return best if best_n > 0 else None

    def dry_roll(self, pulls: int) -> dict[str, int]:
        """Pull the lever N times WITHOUT buying; log every label read."""
        self.home()
        counts: dict[str, int] = {}
        for i in range(pulls):
            if not self.press_e("Pull Lever"):
                self.home()
                continue
            t0 = time.time()
            lab = None
            while time.time() - t0 < 1.6:
                time.sleep(self.T["label_poll_s"])
                cand = V.read_label(self.snap())
                if cand is not None and time.time() - t0 > 0.3 and cand.rarity:
                    lab = cand
                    break
            name = (lab.food or lab.name) if lab else "(no label)"
            counts[name] = counts.get(name, 0) + 1
            log.info("dry-run pull %d: %s", i + 1, lab)
        return counts

    def anti_afk(self):
        """Tiny movement so Roblox's 20-minute idle kick never fires (no Space)."""
        self.ensure_focus()
        self.inp.hold(["w"], 0.08)
        self.inp.hold(["s"], 0.08)
        self.last_input_time = time.time()
