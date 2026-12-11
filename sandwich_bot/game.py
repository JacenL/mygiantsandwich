"""Game actions built on perception + guarded inputs.

Every action re-reads the screen before acting. Nothing here can press E on
anything but the whitelisted prompts, and a purchase window is only ever
closed with its X (or input stops entirely).
"""
from __future__ import annotations

import logging
import math
import statistics
import time

from . import layout as L
from . import roblox
from . import status
from . import textmatch as tm
from . import vision as V
from .capture import Frame, snap
from .config import FOOD_BY_MACHINE, FOODS, Food
from .inputs import Controller, Inputs, NotFocused
from .notify import notify
from .scheduler import Scheduler
from .status import machine_label

log = logging.getLogger("bot.game")

_STAMPED = __import__("re").compile(r"^\d{8}-\d{6}_[\w-]+\.jpg$")


def prune_debug(debug_dir: str, keep: int) -> int:
    """Delete all but the newest ``keep`` timestamped debug frames; returns how many went.
    Only the bot's own '<date>-<time>_<tag>.jpg' files are touched."""
    import os
    try:
        names = sorted(n for n in os.listdir(debug_dir) if _STAMPED.match(n))
    except OSError:
        return 0
    gone = 0
    for n in names[:max(0, len(names) - keep)]:
        try:
            os.remove(os.path.join(debug_dir, n))
            gone += 1
        except OSError:
            pass
    return gone


class NeedRecovery(Exception):
    """Something unexpected: go Home / reconnect / rejoin, then retry."""


class NoFreeMachine(Exception):
    """Holding food but no empty machine of that type could be found."""


class ScreenBlocked(Exception):
    """A system dialog covers the game: wait for the user to answer it (the bot
    never does), without counting it as a failure."""


class MachineBusy(Exception):
    """The machine walked to is running after all (its prompt says Finish Food);
    its timer, when read, is already recorded."""


def _distinct(ready_ats: list, n: int, now: float | None = None) -> list[float]:
    """Machine ready-times from several readings: one machine read in two views
    agrees within ~1 s (two machines can be 8 s apart). Readings may be
    ``(ready_at, suspect)``: a suspect one (a sign by the sandwich or its flag,
    perhaps half hidden: '5:12' of '1:05:12') only counts when read twice.
    A reading exactly an hour short of another is that timer with its hour
    dropped ('44:27' for '1:44:27'). With ``now``: a timer about to run out
    (< 5 min) must be read twice too. If more than ``n`` are left, the ones read
    only once go first (misreads)."""
    items = [r if isinstance(r, tuple) else (r, False) for r in ready_ats]
    vals = [r for r, _ in items]
    items = [(r, sus) for r, sus in items if not any(abs(o - r - 3600) <= 3 for o in vals)]
    groups: list[list[tuple[float, bool]]] = []
    for r, sus in sorted(items):
        if groups and r - groups[-1][-1][0] <= 3:
            groups[-1].append((r, sus))
        else:
            groups.append([(r, sus)])
    groups = [g for g in groups if len(g) > 1 or not g[0][1]]
    if now is not None:
        groups = [g for g in groups if len(g) > 1 or g[0][0] - now >= 300]
    if len(groups) > n:
        groups = sorted(groups, key=lambda g: -len(g))[:n]
    return sorted(sum(r for r, _ in g) / len(g) for g in groups)


def _is_finish(p) -> bool:
    """A running machine's 'Finish Food' prompt (never pressed: it sells Robux)."""
    return p is not None and "finish" in (p.raw + " " + p.obj).lower()


def _sign_txt(sg) -> str:
    if sg is None:
        return "?"
    if sg.kind == "timer":
        return f"{sg.seconds // 60}m"
    return "FREE" if sg.kind == "free" else "CLICK"


def _merge_ground(view_signs: list, view_ts: list[float], mid0: float, width: float = 3024.0):
    """Toaster/pan readings from the straight-on Home view (first) and turned views.

    Straight on, toasters are left of the plate and pans right of it. Turning the
    camera swings it round the character, so the machines (far) shift more than
    the plate (near) and a pan by the sandwich can land left of it: map each
    turned view back by the machines' own shift, measured on timers seen in both
    views (a view with fewer than two such matches is not used).
    Returns ({machine: [(ready_at, suspect), ...]}, {machine: most free signs in
    one view}); suspect = straight on, the sign is by the sandwich or its flag."""
    reads: dict[str, list] = {"toaster": [], "pan": []}
    frees = {"toaster": 0, "pan": 0}
    base = [(x, view_ts[0] + x.seconds) for x in view_signs[0] if x.seconds is not None]
    for i, signs in enumerate(view_signs):
        if i == 0:
            shift = 0.0
        else:
            d = [x.x - y.x for x in signs if x.seconds is not None
                 for y, r in base if abs(view_ts[i] + x.seconds - r) <= 2]
            if len(d) < 2:
                continue
            shift = statistics.median(d)
        in_view = {"toaster": 0, "pan": 0}
        for x in signs:
            m = "toaster" if x.x - shift < mid0 else "pan"
            if x.seconds is None:
                in_view[m] += 1
            elif x.seconds <= FOOD_BY_MACHINE[m].cook_s + 5:
                x0 = x.x - shift
                reads[m].append((view_ts[i] + x.seconds, mid0 - 0.10 * width < x0 < mid0 + 0.14 * width))
        for m in in_view:
            frees[m] = max(frees[m], in_view[m])
    return reads, frees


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
        self._rejoins: list[float] = []            # when Roblox was last rejoined (capped per hour)
        self._learn_later: dict[str, float] = {}   # machine -> not before (its screen went unread)
        self._learn_walked = False                 # the last go_to_machine walked to learn a route
        self._blocked_checked = 0.0
        self.scanned_at: dict[str, float] = {}   # floor -> time of the last timer scan
        self._home_post: float | None = None      # inputs' last_post when Home last finished
        self._lever_sig = None                     # (Prompt, text pixels) of the last 'Pull Lever' read
        # machines loaded but never started ('CLICK ...' on their screen), by type
        self.pending: dict[str, set[int]] = {"toaster": set(), "pan": set(), "board": set()}
        self.rescan: set[str] = set()              # rows whose states may be wrong: read again soon
        self._pending_tries: dict[tuple[str, int], int] = {}
        # yaw bookkeeping: mouse-drag points turned since the camera was last squared
        # precisely (undone at Home); None once arrow keys turned it (squared again then)
        self._yaw_drag: int | None = None
        for k in [k for k in sched.learned if k.startswith("part_")]:
            sched.learned.pop(k)
        self.last_input_time = time.time()

    # ---------------------------------------------------------------- basics
    def snap(self) -> Frame:
        """A screen capture, flagged ``roblox=False`` unless Roblox was the active app
        both before and after it (a capture during a Space switch or with another
        app in front may show the desktop: it is never acted on or saved)."""
        before = roblox.frontmost_is_roblox()
        fr = snap()
        fr.roblox = before and roblox.frontmost_is_roblox()
        return fr

    def check_blocked(self):
        """Raise ScreenBlocked while a system dialog sits over the game (checked at
        most every 2 s: it is a WindowServer question, cheap but not free)."""
        now = time.time()
        if now - self._blocked_checked < 2.0:
            return
        self._blocked_checked = now
        owner = roblox.blocking_dialog()
        if owner:
            raise ScreenBlocked(owner)

    @staticmethod
    def is_roblox(fr: Frame) -> bool:
        """A capture of Roblox itself (its top bar on screen, Roblox in front)."""
        return getattr(fr, "roblox", True) and V.hud_present(fr)

    def sleep(self, s: float):
        """Interruptible sleep (pause/stop take effect within ~50 ms)."""
        end = time.time() + s
        while time.time() < end:
            self.ctl.check()
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def px_to_pts(self, fr: Frame, x: float, y: float) -> tuple[float, float]:
        return self.inp.to_points(x, y, fr.W, fr.H)

    def click_world(self, fr: Frame, x: float, y: float) -> bool:
        """Click something in the 3D view at pixel (x, y) of ``fr`` -- unless a prompt
        panel is there, in that frame or a fresh one (Roblox lets a click trigger a
        prompt, and a running machine's 'Finish Food' opens a Robux purchase)."""
        fresh = self.guard()                     # also: no purchase window or dialog open
        for f in (fr, fresh):
            if V.on_prompt_panel(f, x, y):
                log.warning("not clicking at (%.3f, %.3f): a prompt panel is there", x / fr.W, y / fr.H)
                return False
        self.inp.click(*self.px_to_pts(fr, x, y))
        return True

    def save_debug(self, fr: Frame, tag: str, boxes=(), stamp: bool = True):
        """Save a half-size copy of a Roblox frame, optionally with (x0, y0, x1, y1, bgr)
        boxes. ``stamp=False`` keeps one file per tag (the latest), for frequent views."""
        if not self.debug_dir:
            return
        if not self.is_roblox(fr):
            return               # never save anything but Roblox's own screen
        import os
        import cv2
        os.makedirs(self.debug_dir, exist_ok=True)
        name = f"{time.strftime('%Y%m%d-%H%M%S')}_{tag}.jpg" if stamp else f"latest_{tag}.jpg"
        p = os.path.join(self.debug_dir, name)
        img = fr.img.copy() if boxes else fr.img
        for x0, y0, x1, y1, col in boxes:
            cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), col, 6)
        cv2.imwrite(p, cv2.resize(img, (fr.W // 2, fr.H // 2)), [cv2.IMWRITE_JPEG_QUALITY, 70])
        if stamp:
            log.info("saved debug frame %s", p)
            prune_debug(self.debug_dir, self.cfg.get("debug_keep", 40))

    # ---------------------------------------------------------------- safety
    def guard(self, fr: Frame | None = None) -> Frame:
        """Handle purchase windows / disconnects before doing anything else."""
        self.check_blocked()
        fr = fr or self.snap()
        if V.in_game(fr):
            return fr        # a purchase window or disconnect box always dims the HUD
        if not getattr(fr, "roblox", True):
            # another app was in front: its text ('purchase', 'disconnected' in a
            # browser or editor) must never be taken for a Roblox dialog
            raise NotFocused("Roblox was not in front for that capture")
        if not V.hud_present(fr):
            return fr        # loading screen or the like: no in-game dialog possible
        pw = V.purchase_window(fr)
        if pw is not None:
            self.close_purchase(fr, pw)
            raise NeedRecovery("purchase window was open (closed with X)")
        dc = V.disconnected(fr)
        if dc:
            # a real disconnect box stays; a passing word does not (e.g. a Terminal
            # window's 'disconnected' caught mid Space switch). Look again first.
            self.sleep(1.0)
            fr2 = self.snap()
            front = self.inp.focus_check() if self.inp.focus_check else True
            if front and not V.in_game(fr2) and V.disconnected(fr2):
                raise NeedRecovery(f"disconnected ({dc.text})")
            log.info("ignored a passing 'disconnected' reading (%s)", dc.text)
            return fr2
        return fr

    def close_purchase(self, fr: Frame, pw: V.PurchaseWindow):
        """The ONLY interaction ever allowed with a purchase window: its X."""
        if not self.is_roblox(fr):
            raise NotFocused("not a Roblox screen: no dialog to close")
        self.sched.count("purchase_windows")
        self.save_debug(fr, "purchase_window")
        status.activity("Closing a Robux purchase window (with its X)")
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
            if not self.is_roblox(fr):
                raise NotFocused("Roblox left the front while closing a purchase window")
            pw = V.purchase_window(fr)
        if pw is not None:
            self.ctl.stop("purchase window would not close")
            notify("STOPPED: a Robux purchase window would not close. Close it yourself with the X.")
            self.ctl.check()
        notify("A Robux purchase window opened and was closed with its X. No purchase was made.")

    # ---------------------------------------------------------------- prompts
    def press_e(self, expected: str, *, food: Food | None = None, frame: Frame | None = None) -> bool:
        """Press E only if the visible prompt is exactly the expected action.
        ``frame``: a capture taken a moment ago (the roll's last label read) to
        check instead of a new one; nothing was sent since it was taken."""
        fr = frame if frame is not None else self.snap()
        hold = self.T["lever_hold_s"] if expected == "Pull Lever" else 0.06
        if expected == "Pull Lever" and self._lever_sig is not None:
            # the same text as the 'Pull Lever' prompt read last time (no OCR needed).
            # After a pull the game hides the prompt and fades it back in: give it a
            # moment to settle before reading it the slow way
            why = ""
            for i in range(4):
                if V.in_game(fr):
                    same, why = V.same_prompt_detail(fr, *self._lever_sig)
                    if same:
                        self.inp.tap("e", hold_s=hold)
                        self.last_input_time = time.time()
                        return True
                if i < 3:
                    time.sleep(0.04)
                    fr = self.snap()
            if self.T.get("roll_trace"):
                log.info("quick lever check failed: %s", why)
        self._lever_sig = None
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
        if expected == "Pull Lever":
            self._lever_sig = (p, V.prompt_signature(fr, p))
        self.inp.tap("e", hold_s=hold)
        self.last_input_time = time.time()
        return True

    # ----------------------------------------------------------- navigation
    def ensure_focus(self):
        if not roblox.frontmost_is_roblox():
            roblox.focus()
            if not roblox.frontmost_is_roblox():
                raise NeedRecovery("could not bring Roblox to the front")

    def home(self, check_view: bool = True, square: bool = True) -> Frame:
        """Teleport to the lever; verified by the 'Pull Lever' prompt. The camera is
        squared on the plate, and (``check_view``) put back to the standard zoom and
        tilt if something changed them."""
        if self._home_post is not None and self.inp.last_post == self._home_post:
            # nothing sent since the last Home: still there if the prompt shows and
            # the plate is centred (the user may have turned the camera while paused)
            fr = self.guard()
            p = V.find_prompt(fr)
            x = self._plate_x(fr) if p and p.action == "Pull Lever" else None
            if x is not None and abs(x - 0.5) <= L.ALIGN_TOL:
                return fr
        self._home_post = None
        for attempt in range(4):
            self.ensure_focus()
            fr = self.guard()
            if not V.home_visible(fr):           # (off our plot the floor button goes; Home still works)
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
            if not (p and p.action == "Pull Lever") and attempt == 1:
                # still none: the camera may be looking up (the prompt is below the
                # view then). Put the standard tilt back blind and look again
                log.info("home: no lever prompt; resetting the tilt")
                fr = self._set_tilt()
                p = V.find_prompt(fr)
            if p and p.action == "Pull Lever":
                # Home does not reset the camera: turn back what routes turned (drags
                # add up exactly), then check it is square on the sandwich
                if self._yaw_drag:
                    self.yaw_drag(-self._yaw_drag, fr)
                    self.sleep(0.2)
                    fr = self.snap()
                if square:
                    fr = self._square_at_home(fr)
                if check_view and self.view_off(fr):
                    fr = self.normalize_camera("zoom or tilt changed")
                self._home_post = self.inp.last_post
                return fr
            log.info("home: no Pull Lever prompt yet (attempt %d) %s", attempt + 1, p)
            self._blocked_checked = 0.0
            self.check_blocked()                 # a dialog over the lever hides its prompt
        raise NeedRecovery("Home did not reach the lever")

    def _square_at_home(self, fr: Frame) -> Frame:
        """At the lever: square the camera on the plate. When it was squared precisely
        before and only turned by drags since (turned back exactly), that is kept
        when the plate cannot be seen -- held food hides it from the lever, and a
        guess from a hidden plate is several degrees off."""
        if self._yaw_drag == 0:
            c = V.find_collect(fr)
            if c is None or c.h < 0.014 * fr.H:
                return fr
            dx = c.x / fr.W - 0.5
            if abs(dx) <= 2 * L.YAW_FINE_TOL:
                return fr
            if abs(dx) <= L.ALIGN_TOL:
                return self.fine_yaw(fr)
        fr = self.align_camera()
        if self._yaw_drag != 0 and not V.holding_food(fr):
            # hands empty but the plate unreadable right after the turn (the camera
            # still easing): one more look before settling for a rough square --
            # live, a rough square here kept rows and route learning off
            self.sleep(0.4)
            fr = self.fine_yaw(self.snap())
        return fr

    def invalidate_home(self):
        """The next Home teleports and checks the view again (e.g. after a pause:
        the user may have moved the character or the camera)."""
        self._home_post = None

    # ------------------------------------------------------- standard view
    @staticmethod
    def view_off(fr: Frame) -> str | None:
        """At the lever: why the camera is not in the standard view (zoom or tilt
        changed, e.g. by a trackpad scroll), or None. Unknown when the Collect label
        is not read (held food can hide it): then None."""
        c = V.find_collect(fr)
        if c is None or c.h < 0.012 * fr.H:
            # food on the pedestal hides the label: the lever's prompt tells the tilt
            p = V.find_prompt(fr)
            if p is not None and p.action == "Pull Lever" and abs(p.y / fr.H - L.PROMPT_Y) > 3 * L.PROMPT_Y_TOL:
                return f"tilted (lever prompt at y={p.y / fr.H:.3f})"
            return None
        if c.h < L.COLLECT_H_MIN * fr.H:
            return f"zoomed out (label height {c.h / fr.H:.3f})"
        if abs(c.y / fr.H - L.COLLECT_Y) > 2.5 * L.COLLECT_Y_TOL:
            return f"tilted (label at y={c.y / fr.H:.3f})"
        return None

    def normalize_camera(self, why: str = "") -> Frame:
        """Put the camera in the standard view everything is calibrated for: zoom
        in to the game's limit (I), tilt until the Collect label sits at its usual
        height (right-drag from open 3D view), square the yaw on the plate."""
        log.info("camera: standard view%s", f" ({why})" if why else "")
        status.activity("Setting up the camera")
        self.inp.hold(["i"], L.ZOOM_IN_S)
        self.sleep(0.3)
        self._home_post = None
        # tilt first: squaring the yaw needs the plate where the standard tilt puts it
        self.home(check_view=False, square=False)
        fr = self._set_tilt()
        fr = self.align_camera()               # tilting can shift the plate sideways a little
        c = V.find_collect(fr)
        log.info("camera: Collect label at %s", None if c is None else
                 f"({c.x / fr.W:.3f}, {c.y / fr.H:.3f}) h={c.h / fr.H:.4f}")
        self._home_post = self.inp.last_post
        return fr

    def _set_tilt(self) -> Frame:
        """The standard tilt, from any tilt: look up to the game's limit (the pitch is
        clamped, so this is the same angle every time), down by the learned amount,
        then fine-tune on the Collect label -- or on the 'Pull Lever' prompt when food
        on the pedestal hides the label (live: a blind search for the label once left
        the camera looking at the floor). The amount is learned as it is corrected."""
        x = self.sched.learned.get("tilt_from_top_pts") or L.TILT_FROM_TOP_DEFAULT
        self._drag_tilt(L.TILT_TOP_PTS, fast=True)
        fr = self._drag_tilt(x, fast=True)
        down = x
        how = "as learned"
        for _ in range(5):
            c = V.find_collect(fr)
            if c is not None and c.h >= 0.012 * fr.H:
                off, per, tol, how = c.y / fr.H - L.COLLECT_Y, L.PITCH_PER_PT, L.COLLECT_Y_TOL, "on the Collect label"
            else:
                p = V.find_prompt(fr)
                if p is None or p.action != "Pull Lever":
                    break
                off, per, tol, how = p.y / fr.H - L.PROMPT_Y, L.PROMPT_PER_PT, L.PROMPT_Y_TOL, "on the lever prompt"
            if abs(off) <= tol:
                break
            dy = max(-400.0, min(400.0, off / per))
            fr = self._drag_tilt(dy)
            down += dy
        if abs(down - x) > 15 and 600 <= down <= 2100:
            self.sched.learned["tilt_from_top_pts"] = int(round(down))
            self.sched.save()
        log.info("camera: tilt %+d pt from the top (%s)", int(round(down)), how)
        return fr

    def _drag_tilt(self, dy: float, fast: bool = False) -> Frame:
        self.inp.right_drag(0, dy, at=L.DRAG_AT, step_pts=60 if fast else 10)
        self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
        self.sleep(0.3)
        return self.snap()

    def _plate_x(self, fr: Frame) -> float | None:
        """Screen x (0..1) of the pedestal/plate: the Collect label, or the
        food label floating over the pedestal when food hides 'Collect'."""
        c = V.find_collect(fr)
        if c is not None and c.h >= 0.014 * fr.H:   # ours is ~0.023 H at Home; smaller = someone else's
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

    def align_camera(self, max_steps: int = 24, fine: bool = True) -> Frame:
        """Turn the camera until the 'Collect' label over the sandwich plate is
        centred, i.e. the standard view from the lever: arrow keys while far off,
        then (``fine``) small mouse drags to well under a degree."""
        fr, ok = self.center_on(self._plate_x, what="plate", max_steps=max_steps, sweep=True)
        if not ok:
            log.warning("camera alignment did not converge")
        elif fine:
            fr = self.fine_yaw(fr)
        return fr

    def center_on(self, locate_x, *, what: str, target: float = 0.5, tol: float = L.ALIGN_TOL,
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
            if x is None and last_x is not None:
                est = last_x + (-1 if (last_key == "right") == (cam_dir > 0) else 1) * 0.8 * last_dur
                if abs(est - target) <= max(tol, 0.06):
                    # lost just as it reached the middle: hidden there (held food
                    # covers the Collect label), not turned away
                    log.info("camera aligned (%s hidden at the centre, est. x=%.3f)", what, est)
                    return fr, True
            if x is None:
                if not sweep:
                    if last_key is not None and not undone:
                        # lost it after a turn: turn back once and look again
                        undone = True
                        self._yaw_drag = None
                        self.inp.hold(["left" if last_key == "right" else "right"], last_dur)
                        self.sleep(0.3)
                        fr = self.snap()
                        last_x = last_key = None
                        continue
                    return fr, False
                # looking away from it: sweep in one direction
                self._yaw_drag = None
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
            self._yaw_drag = None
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

    def rotate(self, direction: int = 1, ms: float | None = None):
        """Turn the camera (arrow keys; right-drag fallback via config). The
        default 350 ms is ~25 degrees (measured live: ~0.8 screen-widths/s)."""
        self._yaw_drag = None
        if self.cfg.get("rotate_method", "keys") == "drag":
            self.inp.right_drag(self.cfg.get("rotate_drag_pts", 120) * direction)
        else:
            ms = ms or self.cfg["servo"]["rotate_key_ms"]
            self.inp.hold(["right" if direction > 0 else "left"], ms / 1000)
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
        short = [{"strudel": "Strudel"}.get(k, FOODS[k].name) for k in sorted(wanted, key=lambda k: FOODS[k].priority)]
        names = short[0] if len(short) == 1 else ", ".join(short[:-1]) + " or " + short[-1]
        status.activity(f"Pulling the lever for {names}")
        fr = self.snap()
        p = V.find_prompt(fr)
        if not (p and p.action == "Pull Lever"):
            fr = self.home()
        else:
            # at the lever, but a scan may have left the camera turned: square it up
            # (the label is read near the plate, and buying walks straight ahead) --
            # precisely, while the plate can be seen: the food bought next hides it
            x = self._plate_x(fr)
            if x is None or abs(x - 0.5) > (2 * L.YAW_FINE_TOL if self._yaw_drag != 0 else L.ALIGN_TOL):
                fr = self.align_camera()
        # something good may already be waiting (left over from an earlier roll)
        lab = V.read_label(fr)
        if lab and lab.food in wanted and lab.confident:
            self.sleep(0.15)
            lab2 = V.read_label(self.snap())
            if lab2 and lab2.food == lab.food:
                log.info("pedestal already has %s", lab.food)
                return lab.food
        prev_name = lab.name if lab else None
        # live (probe_roll): the old label vanishes during the reveal and the new one
        # is readable ~0.6-1.0 s after the key is released; 'Secret' foods (all
        # three targets) can take ~2 s. Read only around the plate, at half scale.
        roi = V.ROLL_LABEL_ROI
        last_fr = None          # latest capture: its prompt is checked before the next pull
        pulls = 0
        blind = 0               # pulls in a row without any label read
        reset_done = False
        t_roll = time.time()
        while pulls < max_pulls:
            if pulls and pulls % 20 == 0:
                self.guard()
                last_fr = None
            t_press = time.time()
            if not self.press_e("Pull Lever", frame=last_fr):
                last_fr = None
                self.sleep(0.25)
                fr = self.snap()
                p = V.find_prompt(fr)
                if not (p and p.action == "Pull Lever"):
                    self.home()
                continue
            pulls += 1
            self.sched.stats["pulls"] = self.sched.stats.get("pulls", 0) + 1
            t0 = time.time()                       # key released
            deadline = t0 + self.T["label_wait_s"]
            confirm = None
            seen = None
            gone = False                           # the old label vanished: the reveal began
            any_label = False
            trace = []                             # what each read saw (logged when it matters)
            t_pre = t_press
            while time.time() < deadline:
                if self.T["label_poll_s"]:
                    time.sleep(self.T["label_poll_s"])
                last_fr = self.snap()
                lab = V.read_label(last_fr, roi, scale=0.5 if roi is V.ROLL_LABEL_ROI else 1.0)
                age = time.time() - t0
                trace.append(f"{age:.2f}:{(lab.name if lab else '-')[:8]}")
                if lab is None:
                    gone = gone or age >= 0.15
                    continue
                any_label = True
                # what is read before the reveal is the previous label (or a misread of it)
                if age < 0.45:
                    continue
                if not gone and (age < 0.7 or (lab.name == prev_name and age < 0.9)):
                    continue
                seen = lab
                if lab.food in wanted:
                    # never pull over a possible target: keep reading until it is
                    # confirmed -- but not forever (a label that never reads as sure
                    # would otherwise hold this loop for good)
                    deadline = min(max(deadline, time.time() + 1.5), t0 + 8.0)
                    if not lab.confident:
                        continue
                    if confirm == lab.food:
                        log.info("rolled %s after %d pulls (%.2f s/pull)", lab.food, pulls,
                                 (time.time() - t_roll) / pulls)
                        self.sched.save()
                        status.event("rolled", food=lab.food, pulls=pulls)
                        return lab.food
                    confirm = lab.food
                    continue
                if lab.rarity and confirm is None:
                    # not wanted (any other food, or one of ours not wanted now): pull again
                    prev_name = lab.name
                    break
            else:
                prev_name = seen.name if seen else None
                if not any_label and roi is not V.LABEL_ROI:
                    p_now = V.find_prompt(last_fr) if last_fr is not None else None
                    log.info("no label near the plate (press %.2fs, prompt now %s, plate x %s | %s); "
                             "reading the wide area for now", t0 - t_pre, p_now,
                             f"{self._plate_x(last_fr):.3f}" if last_fr is not None and self._plate_x(last_fr) else None,
                             " ".join(trace[:6] + ["..."] + trace[-3:]))
                    roi = V.LABEL_ROI
            blind = 0 if any_label else blind + 1
            if blind >= 20:
                if reset_done:
                    # still nothing after putting the camera back: pulling on blind only
                    # spends money and time (live: 300 pulls, twice) -- recover instead
                    raise NeedRecovery("no lever label readable, even after a camera reset")
                # nothing readable for a long time: the camera is probably off (a
                # scroll, a drag): put the standard view back once
                reset_done = True
                blind = 0
                log.warning("roll: no label read for 20 pulls; resetting the camera")
                self.normalize_camera("no lever label readable")
                roi, last_fr = V.ROLL_LABEL_ROI, None
                continue
            if roi is V.LABEL_ROI and seen is not None and last_fr is not None:
                x0, y0, x1, y1 = V.ROLL_LABEL_ROI      # the label is back in its usual place
                if x0 + 0.04 < seen.cx / last_fr.W < x1 - 0.04 and y0 + 0.03 < seen.cy / last_fr.H < y1 - 0.03:
                    roi = V.ROLL_LABEL_ROI
            if self.T.get("roll_trace"):
                log.info("pull %d: press %.2fs | %s", pulls, t0 - t_pre, " ".join(trace))
            if pulls % 10 == 0:
                log.info("roll: %d pulls so far, %.2f s/pull (last label %s)", pulls,
                         (time.time() - t_roll) / pulls, seen)
        self.sched.save()
        log.warning("no wanted food after %d pulls", pulls)
        return None

    def buy(self, food: Food) -> bool:
        """Step onto the pedestal and buy the food (only if not holding)."""
        blanks = 0
        for i in range(14):
            fr = self.snap()
            if V.holding_food(fr):
                return True
            p = V.find_prompt(fr)
            if p and p.action == "Buy Food":
                got, _ = tm.match_food(p.obj)
                if got != food.key:
                    if not p.obj.strip() and blanks < 4:
                        blanks += 1             # the food name was not read this time: look again
                        self.sleep(0.2)
                        continue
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
        status.activity("Collecting money")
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
            bal = V.read_balance(got)
            log.info("collected (balance %.4g -> %.4g)", bal0 or 0, bal or 0)
            status.event("collected", before=bal0, after=bal)
            if bal is not None:
                status.STATUS.set(balance=bal)
            return True
        log.info("collect: balance did not go up (pad empty or not reached)")
        return False

    def trash(self, why: str) -> bool:
        """Throw the held food away with the red Trash button (bottom centre).

        The button is on the no-click list; this is its one deliberate use. It
        only clicks the button's own 'Trash' label, and only while holding food
        with no purchase window open. Returns True once the hands are empty."""
        for attempt in range(3):
            fr = self.guard()
            if not V.holding_food(fr):
                return True
            labels = [b for b in fr.ocr(tuple(self.S["trash_roi"]))
                      if tm.ratio(b.text, "Trash") >= 0.7 or "trash" in b.text.lower()]
            if not labels:
                return False
            b = labels[0]
            log.warning("trashing the held food: %s", why)
            status.activity("Throwing away the food in hand", detail=why)
            self.inp.click(*self.px_to_pts(fr, b.cx, b.cy), allow_masked=True)
            self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
            for _ in range(5):
                self.sleep(0.3)
                if not V.holding_food(self.snap()):
                    self.sched.count("trashed")
                    status.event("trashed", text=why)
                    return True
        return False

    # ------------------------------------------------------------ delivering
    def deliver(self, food: Food) -> float:
        """Carry the held food into an empty machine and start it. Returns ready_at.
        Toasters and pans go to a known free machine along its route when their row
        is mapped (deliver_row); otherwise the machine is found by sight."""
        if self.row_expected(food.machine) is not None:
            return self.deliver_row(food)
        status.activity(f"Taking {food.name} to a free {machine_label(food.machine).lower()}")
        ready_at = self._deliver_by_sight(food)
        self.sched.started(food.machine, ready_at)
        self.sched.count("delivered", food=food.key)
        status.event("delivered", food=food.key, machine=food.machine, k=None, ready_at=ready_at)
        log.info("started %s -> ready in %d min | %s", food.name, int((ready_at - time.time()) / 60),
                 self.sched.summary())
        return ready_at

    def _deliver_by_sight(self, food: Food) -> float:
        """Walk to any glowing empty machine of the held food's type (steering on the
        screen), insert, start. Returns ready_at; no bookkeeping."""
        if food.floor == "top":
            self.go_up()
            if self.finish_pending(self.snap(), floor="top"):
                # starting it turned the camera: back to the usual view of the boards
                self.home()
                self.go_up()
        ax, ay = self.anchor

        def locate(f: Frame):
            # on the ground a glow whose sign is hidden (flag, sandwich) is fine too
            ts = V.machine_targets(f, food.machine, self.cfg, unsigned_ok=food.floor == "ground")
            if not ts:
                return None
            best = min(ts, key=lambda t: (not t.has_sign,
                                          math.hypot(t.blob.cx / f.W - ax, t.blob.cy / f.H - ay)))
            b = best.blob
            return b.cx / f.W, (b.y1 - 0.25 * (b.y1 - b.y0)) / f.H

        def arrived(f: Frame):
            # 'Insert' shows at every empty machine while holding food; only the
            # ones that take this food glow
            p = V.find_prompt(f)
            return bool(p and p.action == "Insert" and V.glow_at(f, self.cfg, p.x, p.y))

        if food.floor == "ground":
            fr = self.servo(locate, arrived, search_rotations=0)
            # from the lever the sandwich and its flag hide the machines right behind
            # them, whichever way the camera turns: step towards that row (sideways,
            # then forwards past the flag) and look again after each step
            side = "a" if food.machine == "toaster" else "d"
            for key in (side, side, "w", "w"):
                if fr is not None:
                    break
                self.inp.hold([key], 0.35)
                self.sleep(0.3)
                fr = self.servo(locate, arrived, search_rotations=0)
        else:
            fr = self.servo(locate, arrived, search_rotations=10)    # ~39 degrees a turn: a full circle
        if fr is None:
            self.save_debug(self.snap(), f"no_free_{food.machine}")
            log.info("no empty %s reached; trying once more from a fresh view", food.machine)
            self.home()
            if food.floor == "top":
                self.go_up()
            fr = self.servo(locate, arrived, search_rotations=10)
        if fr is None:
            last = self.snap()
            if not V.machine_targets(last, food.machine, self.cfg):
                self.save_debug(last, f"no_free_{food.machine}")
                raise NoFreeMachine(food.machine)
            raise NeedRecovery(f"could not reach an empty {food.machine}")
        for attempt in range(3):
            if self.press_e("Insert"):
                self.sleep(0.6)
                if not V.holding_food(self.snap()):
                    break
                log.info("Insert did not take the %s (another kind of machine); stepping back", food.name)
                self.inp.hold(["s"], 0.35)
            else:
                # a neighbour's prompt (e.g. a running machine's 'Finish Food') took
                # over: step a little and walk up to the empty one again
                self.inp.hold(["s"], 0.15)
            fr = self.servo(locate, arrived, max_steps=12, search_rotations=0)
            if fr is None:
                raise NeedRecovery("Insert prompt vanished")
        else:
            raise NeedRecovery("could not put the food into a machine that takes it")
        return self.activate(food)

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
        st = status.STATUS.fields
        status.activity(f"Starting the {machine_label(food.machine).lower()}" if not st.get("target") else
                        f"Starting {machine_label(st['target']['machine'], st['target']['k'])}",
                        target=(st["target"]["machine"], st["target"]["k"]) if st.get("target") else None)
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
        backed = 0
        for attempt in range(4):
            found = self._start_part(food, sign)
            if found is None and backed < 2:
                # too close (a pan's knob is in front of it, below the view when
                # standing at the pan): step back and look again
                backed += 1
                log.info("no %s in view; stepping back to look again", food.start_sign.split()[-1].lower())
                self.inp.hold(["s"], 0.35)
                self.sleep(0.3)
                fr, sign = self.face_sign(food, sweep=False)
                continue
            if found is None:
                break
            part, how = found
            nx, ny = part.cx / fr.W, part.cy / fr.H
            log.info("clicking the %s's %s (%s) at (%.3f, %.3f)", food.machine,
                     food.start_sign.split()[-1].lower(), how, nx, ny)
            t_click = time.time()
            if not self.click_world(fr, part.cx, part.cy):
                break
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
        self.center_on(sx, what=food.start_sign.lower(), target=0.5, tol=0.12,
                       max_steps=26 if sweep else 8, sweep=sweep)
        self.sleep(0.3)                          # let the camera settle before sampling
        fr = self.snap()
        return fr, self._find_sign(fr, food.start_sign)

    def _start_part(self, food: Food, sign) -> tuple[V.Blob, str] | None:
        """The part to click: the green part that pulses (sampled over ~1.4 s),
        nearest the CLICK sign. For a pan, a solid green knob below the sign is
        accepted too (the knob is green whatever the pulse phase)."""
        frames = self._sample(4)                 # ~0.8 s: usually enough to see the pulse
        fr = frames[-1]
        h = max(sign.h, 0.02 * fr.H) if sign is not None else 0.03 * fr.H
        ref = (sign.cx, sign.cy) if sign is not None else (self.anchor[0] * fr.W, self.anchor[1] * fr.H)

        # real text only (a timer, a sign): a plain bar can come back from OCR as 'I' or '1'
        texts = [b for b in fr.text if sum(ch.isalnum() for ch in b.text) >= 3]

        def ok(p: V.Blob) -> bool:
            nx, ny = p.cx / fr.W, p.cy / fr.H
            if not (0.02 < nx < 0.88 and 0.12 < ny < 0.9) or self.inp.in_no_click(nx, ny):
                return False
            # timer digits change every second and can look like a pulse: a start
            # part (lever, knob, knife) carries no text
            if any(b.x0 - 0.3 * b.h <= p.cx <= b.x1 + 0.3 * b.h and b.y0 - 0.5 * b.h <= p.cy <= b.y1 + 0.5 * b.h
                   for b in texts):
                return False
            if sign is not None:
                pad = min(h, 0.03 * fr.H)        # (a sign seen at an angle has a tall box)
                if sign.x0 - pad <= p.cx <= sign.x1 + pad and sign.y0 - pad <= p.cy <= sign.y1 + pad:
                    return False                 # the sign's own lettering
                # a toaster's lever sits on top, above its sign; a pan's knob and a
                # board's knife are in front of the machine, below the sign
                if (p.cy >= sign.cy) if food.machine == "toaster" else (p.cy <= sign.y1):
                    return False
            return abs(p.cx - ref[0]) <= 18 * h and abs(p.cy - ref[1]) <= 18 * h

        allc = [(p, "pulsing") for p in V.pulsing_parts(frames, self.cfg)]
        if not any(ok(p) for p, _ in allc):
            frames += self._sample(3)            # a full ~1.2 s pulse
            fr = frames[-1]
            allc = [(p, "pulsing") for p in V.pulsing_parts(frames, self.cfg)]
        if not allc and food.machine == "pan":
            allc = [(p, "green") for p in V.green_parts(fr, self.cfg) if sign is None or p.cy > sign.cy]
        cands = [c for c in allc if ok(c[0])]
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
        if sign is not None and self._sign_still_there(f, food, sign):
            return None                          # still says CLICK ...: not started, whatever else moved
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
                t_click = time.time()
                if not self.click_world(fr, x, y):
                    continue
                self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
                ready_at = self._confirm_started(food, sign, t_click, waits=(0.9, 0.8, 0.8))
                if ready_at is not None:
                    return ready_at
        self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
        raise NeedRecovery(f"could not find the {food.start_sign.split()[-1].lower()} to click")

    def finish_pending(self, fr: Frame, floor: str, peek: bool = False, record: bool = True) -> float | None:
        """A machine on this floor shows 'CLICK LEVER/KNOB/KNIFE' (loaded but never
        started, e.g. after an interrupted trip): walk to it and start it.

        ``peek``: one is probably there (food went in, then the trip broke off),
        so look harder -- on the ground, step right once (from Home the flag on
        the sandwich can hide a pan's sign); on the top floor, turn full circle."""
        want = {"ground": ("strudel", "raspberry"), "top": ("kiwi",)}[floor]
        pend = [(k, b) for k, b in V.click_signs(fr) if k in want]
        if not pend and peek:
            log.info("looking for an unstarted machine on the %s floor", floor)
            for i in range(1 if floor == "ground" else 16):
                if floor == "ground":
                    self.inp.hold(["d"], 0.3)
                    self.sleep(0.35)
                else:
                    self.rotate(1)
                fr = self.snap()
                pend = [(k, b) for k, b in V.click_signs(fr) if k in want]
                if pend:
                    break
        if not pend:
            return None
        key, _ = max(pend, key=lambda kb: kb[1].h)
        food = FOODS[key]
        log.warning("found a loaded but unstarted %s; starting it", food.machine)
        status.activity(f"Starting a loaded {machine_label(food.machine).lower()}")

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
            return None
        ready_at = self.activate(food)
        if record:
            if self.row_expected(food.machine) is not None:
                self.rescan.add(food.machine)     # which one it was is not known: read the row later
            self.sched.started(food.machine, ready_at)
        log.info("started pending %s -> ready in %d min", food.name, int((ready_at - time.time()) / 60))
        return ready_at

    # ----------------------------------------------------- rows and routes
    def row_expected(self, machine: str) -> list[float] | None:
        """Where the row's screens sit in its hub view (None: row not mapped)."""
        if machine not in L.HUB_ROUTE:
            return None
        return self.sched.learned.get("row_expected", {}).get(machine) or L.ROW_EXPECTED.get(machine)

    def turn(self, seconds: float):
        """Turn the camera with the arrow keys: ``seconds`` > 0 right, < 0 left."""
        if abs(seconds) >= 0.01:
            self._yaw_drag = None
            self.inp.hold(["right" if seconds > 0 else "left"], abs(seconds))

    def drag_point(self, fr: Frame | None = None) -> tuple[float, float]:
        """Where a camera drag can start: open 3D view, off any prompt panel (Roblox
        ignores a drag that starts on a panel or the chat window)."""
        fr = fr or self.snap()
        for pt in (L.DRAG_AT, (0.30, 0.62), (0.70, 0.30), (0.30, 0.80)):
            if not self.inp.in_no_click(*pt) and not V.on_prompt_panel(fr, pt[0] * fr.W, pt[1] * fr.H):
                return pt
        return L.DRAG_AT

    def yaw_drag(self, pts: int, fr: Frame | None = None):
        """Turn the camera by a horizontal right-drag of ``pts`` points (> 0: right,
        like the Right arrow). About 0.17 degrees a point; drags add up exactly, so
        one turned back by the same amount returns to the same yaw."""
        pts = int(round(pts))
        if not pts:
            return
        self.inp.right_drag(pts, 0, at=self.drag_point(fr))
        self.inp.move(self.inp.Wp * 0.5, self.inp.Hp * 0.85)
        if self._yaw_drag is not None:
            self._yaw_drag += pts

    def fine_yaw(self, fr: Frame) -> Frame:
        """At the lever: square the camera on the plate to well under a degree with
        small drags (an arrow-key tap turns 2-4 degrees; the plate is close, so a
        small error on screen is a large one in where 'forward' points)."""
        g = float(self.sched.learned.get("yaw_pts_per_x") or 1800.0)
        for _ in range(4):
            x = self._plate_x(fr)
            if x is None:
                return fr
            dx = x - 0.5
            if abs(dx) <= L.YAW_FINE_TOL:
                self._yaw_drag = 0
                return fr
            pts = int(round(max(-150.0, min(150.0, dx * g * self.sched.learned.get("cam_dir", 1)))))
            if pts == 0:
                pts = 1 if dx > 0 else -1
            self._yaw_drag = None
            self.yaw_drag(pts, fr)
            self.sleep(0.25)
            fr = self.snap()
            x2 = self._plate_x(fr)
            if x2 is not None and (x - x2) * dx > 0 and abs(x - x2) > 0.002:
                g_now = abs(pts) / abs(x - x2)          # learn the drag's strength
                g = 0.5 * g + 0.5 * g_now if self.sched.learned.get("yaw_pts_per_x") else g_now
                self.sched.learned["yaw_pts_per_x"] = round(max(300.0, min(8000.0, g)), 1)
            elif x2 is not None and (x2 - x) * dx > 0.003:
                log.warning("camera: a drag turned the other way than expected; squaring with keys")
                return self.center_on(self._plate_x, what="plate", max_steps=12, sweep=True)[0]
        x = self._plate_x(fr)
        self._yaw_drag = 0 if x is not None and abs(x - 0.5) <= 2 * L.YAW_FINE_TOL else None
        return fr

    def to_hub(self, machine: str) -> bool:
        """From the lever, camera squared, to the hub beside the sandwich that faces
        this machine's row (the first, sideways step ends against the lever spot's
        wall; the camera is squared to under a degree, so the walk is repeatable).
        False (and no walk) when the camera could not be squared precisely."""
        self.home()
        if not self.yaw_precise():
            return False
        for keys, sec in L.HUB_ROUTE[machine]:
            self.inp.hold(list(keys), sec)
        self.last_input_time = time.time()
        self._home_post = None
        return True

    def row_view(self, machine: str) -> Frame:
        """At the hub: the view of the row (turned as the layout says)."""
        self.yaw_drag(L.HUB_VIEW_DRAG.get(machine, 0))
        self.sleep(0.3)
        return self.guard()

    def read_row(self, machine: str, fr: Frame) -> dict[int, V.MSign]:
        exp = self.row_expected(machine)
        if exp is None:
            return {}
        # only this row's screens: from the toaster hub pan 1's screen peeks out by
        # the sandwich (no toaster body above it). Not used the other way round: a
        # pan's grey monitor bezel can look like a toaster body, and the pan view
        # shows no toaster anyway
        signs = V.machine_signs(fr, L.ROW_ROI, min_h=L.ROW_MIN_H)
        if machine == "toaster":
            signs = [q for q in signs if V.is_toaster_screen(fr, q)]
        # squared precisely, the view is never off by more than ~0.03: a larger
        # shift could match the row one machine over
        return V.assign_row(signs, exp, fr.W, max_shift=0.04, heights=L.ROW_HEIGHTS.get(machine), height=fr.H)

    def yaw_precise(self) -> bool:
        """Is the camera squared to under a degree (routes and row views rely on it)?"""
        return self._yaw_drag == 0

    def scan_row(self, machine: str) -> dict[int, V.MSign] | None:
        """Walk to the row's hub and read every machine's screen in one view.
        Machines not read keep what was known. None: the row is not mapped."""
        if self.row_expected(machine) is None:
            return None
        status.activity(f"Checking the {machine_label(machine).lower()}s")
        if not self.to_hub(machine):
            log.info("%s row: camera not squared precisely (plate hidden?); read later", machine)
            self.rescan.add(machine)
            return None
        fr = self.row_view(machine)
        got = self.read_row(machine, fr)
        self.save_debug(fr, f"row_{machine}", stamp=False)
        self.apply_row(machine, got, fr.ts)
        self.rescan.discard(machine)
        self.scanned_at[machine] = time.time()
        log.info("%s row: %s | %s", machine, " ".join(
            f"{k + 1}:{_sign_txt(got[k])}" if k in got else f"{k + 1}:-" for k in range(self.sched.n)),
            self.sched.summary())
        return got

    def apply_row(self, machine: str, got: dict[int, V.MSign], ts: float):
        now = time.time()
        food = FOOD_BY_MACHINE[machine]
        for k, sg in got.items():
            old = self.sched.slots[machine][k]
            if sg.kind == "timer":
                if sg.seconds <= food.cook_s + 5:
                    self.sched.set_machine(machine, k, ts + sg.seconds, save=False)
                    self.pending[machine].discard(k)
            elif sg.kind == "free":
                if old is None or old > now:
                    self.sched.set_machine(machine, k, now - self.sched.margin, save=False)
                self.pending[machine].discard(k)
            else:
                # loaded but never started: busy for now (started first thing),
                # never a target for more food
                self.pending[machine].add(k)
                self.sched.set_machine(machine, k, now + food.cook_s, save=False)
        self.sched.save()

    def _routes(self, machine: str) -> dict:
        return self.sched.learned.setdefault("routes", {}).setdefault(machine, {})

    def go_to_machine(self, machine: str, k: int, *, learn_ok: bool = True) -> tuple[Frame, V.Prompt | None]:
        """Hub -> face machine k -> walk up to it. A known route is replayed (turn,
        walk); otherwise the machine's screen is centred and the walk lasts until a
        prompt shows (the route is then saved). Returns the frame on arrival and the
        prompt there (None: nothing showed)."""
        routes = self._routes(machine)
        r = routes.get(str(k))
        if not self.to_hub(machine):
            return self.snap(), None             # not squared: the caller finds a machine by sight
        if r and r.get("walk") and "turn_pts" in r:
            self.yaw_drag(r["turn_pts"])
            self.inp.hold(["w"], r["walk"])
            self.last_input_time = time.time()
            self.sleep(0.15)
            fr = self.guard()
            return fr, V.find_prompt(fr)
        if not learn_ok or self.sched.learned.get("route_fails", {}).get(f"{machine}{k}", 0) >= 2:
            return self.snap(), None             # no straight way there: found by sight instead
        if V.holding_food(self.snap()):
            # held food floats over the character's head and hides the middle of the
            # view, where the machine would be centred: routes are learned empty-handed
            return self.snap(), None
        turned = self._face_row_machine(machine, k)
        if turned is None:
            return self.snap(), None
        self._learn_walked = True
        walked, fr, p = self._walk_until_prompt(L.WALK_MAX_S)
        if p is not None and (p.action == "Insert" or _is_finish(p)) and abs(p.x / fr.W - 0.5) < 0.25:
            # Insert, or a running machine's 'Finish Food': either way the machine
            # straight ahead is reached
            routes[str(k)] = {"turn_pts": int(turned), "walk": round(walked, 3)}
            self.sched.save()
            log.info("learned the route to %s %d: turn %+d pt, walk %.2fs", machine, k + 1, turned, walked)
        return fr, p

    def _face_row_machine(self, machine: str, k: int) -> int | None:
        """At the hub: turn (mouse drags) until machine k's screen is in the middle
        of the view. Returns the total turn in drag points from the squared camera,
        or None if the screen was lost."""
        fr = self.row_view(machine)
        total = L.HUB_VIEW_DRAG.get(machine, 0)
        sg = self.read_row(machine, fr).get(k)
        if sg is None:
            log.info("%s %d: its screen is not in the hub view", machine, k + 1)
            return None
        learned = self.sched.learned.get("turn_pts_per_x")
        g = float(learned or L.TURN_PTS_PER_X)
        cam_dir = self.sched.learned.get("cam_dir", 1)
        x = sg.x / fr.W
        for i in range(6):
            if abs(x - 0.5) <= L.CENTER_TOL:
                return total
            # until the drag strength is known, aim short: an overshoot could put a
            # neighbour's screen where this one was expected
            frac = 1.0 if learned else 0.7
            pts = int(round(max(-900.0, min(900.0, (x - 0.5) * g * frac * cam_dir))))
            if pts == 0:
                return total
            self.yaw_drag(pts, fr)
            total += pts
            self.sleep(0.25)
            fr = self.snap()
            signs = V.machine_signs(fr, L.ROW_ROI, min_h=L.ROW_MIN_H)
            x_pred = x - pts / g * cam_dir
            near = [q for q in signs if abs(q.x / fr.W - x_pred) <= 0.12]
            if not near:
                log.info("%s %d: lost its screen while turning", machine, k + 1)
                return None
            x2 = min(near, key=lambda q: abs(q.x / fr.W - x_pred)).x / fr.W
            if abs(x - x2) > 0.01 and (x - x2) * (x - 0.5) > 0:
                g = 0.5 * g + 0.5 * abs(pts) / abs(x - x2)   # learn how far a point turns
                self.sched.learned["turn_pts_per_x"] = round(max(300.0, min(8000.0, g)), 1)
                learned = g
            x = x2
        return total if abs(x - 0.5) <= 2 * L.CENTER_TOL else None

    def _walk_until_prompt(self, max_s: float) -> tuple[float, Frame, V.Prompt | None]:
        """Hold W until a prompt's E icon shows, then a moment longer (well inside its
        range). Returns (seconds walked, frame, prompt or None)."""
        t0 = time.time()
        seen = False
        fr = None
        with self.inp.keys_down(["w"]):
            while time.time() - t0 < max_s:
                self.ctl.check()
                fr = self.snap()
                if not fr.roblox:
                    raise NotFocused("Roblox left the front while walking")
                k = V.find_e_key(fr)
                if k is None or abs(k[1] / fr.W - 0.5) > 0.3:
                    continue
                p = V.find_prompt(fr)
                if p is None or not (p.action == "Insert" or _is_finish(p)):
                    continue            # another prompt (the plate's 'Sandwich Info'): keep going
                if p.action == "Insert" and not V.glow_at(fr, self.cfg, p.x, p.y):
                    continue            # an empty machine of another kind: not the one
                if not self.ahead_is_nearest(fr):
                    continue            # a neighbour nearer the path: keep walking to the one ahead
                seen = True
                end = time.time() + L.WALK_EXTRA_S
                while time.time() < end:
                    self.ctl.check()
                    time.sleep(0.01)
                break
        walked = time.time() - t0
        self.last_input_time = time.time()
        self.sleep(0.15)
        fr = self.guard()
        return walked, fr, (V.find_prompt(fr) if seen else None)

    @staticmethod
    def ahead_is_nearest(fr: Frame) -> bool:
        """Is the nearest machine (the biggest screen in view, whose prompt shows) the
        one straight ahead? Walking at a machine can pass close to its neighbour, whose
        prompt then shows first (measured live: the walk to pan 3 stopped at pan 4)."""
        signs = V.machine_signs(fr, (0.0, 0.11, 0.885, 0.85), min_h=0.015)
        if not signs:
            return True                         # nothing readable: the prompt decides
        big = max(signs, key=lambda q: q.h)
        return abs(big.x / fr.W - 0.5) <= 0.2

    def read_machine_here(self, fr: Frame, food: Food) -> V.MSign | None:
        """The screen of the machine straight ahead (largest one near the middle)."""
        signs = [q for q in V.machine_signs(fr, (0.2, 0.11, 0.8, 0.75), min_h=0.015)]
        return max(signs, key=lambda q: q.h) if signs else None

    def deliver_row(self, food: Food) -> float:
        """Carry the held food to a known-free machine of its row along its route,
        insert and start it. Machines found running on the way are recorded and the
        next free one is tried. Raises NoFreeMachine when none is left."""
        m = food.machine
        self.home()
        if not self.yaw_precise():
            # the camera could not be squared (held food hides the plate after a
            # restart): find a free machine by sight, read the row once delivered
            free = self.sched.free_machines(m)
            k = free[0] if free else 0
            return self._route_failed(food, k, "camera not squared precisely", forget=False)
        tried: set[int] = set()
        routes = self._routes(m)
        for _ in range(self.sched.n):
            free = [k for k in self.sched.free_machines(m) if k not in tried and k not in self.pending[m]]
            if not free:
                if self.sched.unknown_machines(m) and m not in self.scanned_now():
                    self.scan_row(m)              # read the row instead of guessing
                    continue
                raise NoFreeMachine(m)
            # a machine whose way is known first (one straight walk), else the longest free
            free.sort(key=lambda j: 0 if (routes.get(str(j)) or {}).get("walk") else 1)
            k = free[0]
            tried.add(k)
            try:
                return self.deliver_to(food, k)
            except MachineBusy:
                continue
        raise NoFreeMachine(m)

    def scanned_now(self) -> set[str]:
        """Rows read within the last minute."""
        now = time.time()
        return {m for m, t in self.scanned_at.items() if now - t < 60}

    def deliver_to(self, food: Food, k: int) -> float:
        """Machine k of the held food's row: walk there, insert, start. Returns
        ready_at. MachineBusy if it is running; falls back to finding a free
        machine by sight when the route does not end at its Insert prompt."""
        m = food.machine
        status.activity(f"Taking {food.name} to {machine_label(m, k)}", target=(m, k))
        if not (self._routes(m).get(str(k)) or {}).get("walk"):
            # no way there learned yet (routes are learned empty-handed, while idle):
            # from beside the row, find a free one by sight; the row is read again
            # afterwards. Not the machine's fault: its route can still be learned
            self.to_hub(m)
            return self._route_failed(food, k, "no route learned yet", forget=False)
        fr, p = self.go_to_machine(m, k)
        if p is not None and _is_finish(p):
            # running after all: read its timer (right ahead, close up) and move on
            sg = self.read_machine_here(fr, food)
            ready = fr.ts + sg.seconds if sg is not None and sg.kind == "timer" else None
            self.sched.set_machine(m, k, ready if ready is not None else time.time() + 600)
            log.info("%s %d is running (%s); trying another", m, k + 1, _sign_txt(sg) if sg else "timer unread")
            raise MachineBusy(m)
        why = None
        if not (p and p.action == "Insert"):
            why = f"no Insert prompt there ({p})"
        elif not V.glow_at(fr, self.cfg, p.x, p.y):
            why = "the machine there does not take this food (no glow)"
        elif not self.ahead_is_nearest(fr):
            why = "the route ends nearer a neighbour"
        elif not self.press_e("Insert", frame=None):
            why = "the Insert prompt changed"
        else:
            self.sleep(0.6)
            fr = self.snap()
            if V.holding_food(fr):
                why = "Insert did not take the food"
        if why is not None:
            return self._route_failed(food, k, why)
        r = self._routes(m).get(str(k))
        if r is not None and r.get("fail"):
            r["fail"] = 0
        # the machine that took it now says CLICK ...: straight ahead if it was k
        sign = self._find_sign(fr, food.start_sign)
        if sign is not None and abs(sign.cx / fr.W - 0.5) > 0.25:
            log.info("%s %d: the loaded machine is off to the side (x=%.2f): a neighbour took it; "
                     "its route is dropped and the row gets read again", m, k + 1, sign.cx / fr.W)
            self.rescan.add(m)
            self._routes(m).pop(str(k), None)
            fails = self.sched.learned.setdefault("route_fails", {})
            fails[f"{m}{k}"] = fails.get(f"{m}{k}", 0) + 1
            self.sched.save()
        ready_at = self.activate(food)
        self.sched.set_machine(m, k, ready_at)
        self.pending[m].discard(k)
        self.sched.count("delivered", food=food.key)
        status.event("delivered", food=food.key, machine=m, k=k, ready_at=ready_at)
        log.info("started %s in %s %d -> ready in %d min | %s", food.name, m, k + 1,
                 int((ready_at - time.time()) / 60), self.sched.summary())
        return ready_at

    def _route_failed(self, food: Food, k: int, why: str, forget: bool = True) -> float:
        """The way to machine k did not end at it: forget the route (a wrong one is
        never replayed twice), deliver by sight from here, and read the row again
        later (which machine got the food is then not certain)."""
        m = food.machine
        if forget and self._routes(m).pop(str(k), None) is not None:
            # only a route that existed can fail (two failures: not learned again)
            fails = self.sched.learned.setdefault("route_fails", {})
            fails[f"{m}{k}"] = fails.get(f"{m}{k}", 0) + 1
            self.sched.save()
        log.info("%s %d: %s; finding a free one by sight", m, k + 1, why)
        status.activity(f"Taking {food.name} to a free {machine_label(m).lower()}", detail=why)
        self.rescan.add(m)
        ready_at = self._deliver_by_sight(food)
        self.sched.set_machine(m, k, ready_at)
        self.sched.count("delivered", food=food.key)
        status.event("delivered", food=food.key, machine=m, k=k, ready_at=ready_at)
        log.info("started %s -> ready in %d min | %s", food.name, int((ready_at - time.time()) / 60),
                 self.sched.summary())
        return ready_at

    def learn_a_route(self, now: float | None = None) -> bool:
        """Empty-handed and idle: learn the route to one running machine of a mapped row
        that has none yet. Its 'Finish Food' prompt (never pressed) shows at the same
        distance as 'Insert' does when it is empty. True if one was tried."""
        now = now or time.time()
        fails = self.sched.learned.get("route_fails", {})
        for m in ("toaster", "pan"):
            if self.row_expected(m) is None:
                continue
            routes = self._routes(m)
            for k, r in enumerate(self.sched.slots[m]):
                if str(k) in routes or fails.get(f"{m}{k}", 0) >= 2 or k in self.pending[m]:
                    continue
                if r is None or r - now < 120:
                    continue                    # free (no prompt without food) or about to be
                if now < self._learn_later.get(f"{m}{k}", 0):
                    continue
                log.info("idle: learning the route to %s %d (running, %d min left)", m, k + 1, (r - now) // 60)
                status.activity(f"Learning the way to {machine_label(m, k)}", target=(m, k))
                self.home()
                if not self.yaw_precise():
                    # not the route's fault (and live, counting it switched learning off
                    # for every machine within seconds): try again at the next idle moment
                    log.info("idle: camera not squared precisely; routes are learned later")
                    return False
                self._learn_walked = False
                fr, p = self.go_to_machine(m, k)
                if str(k) not in routes and not self._learn_walked:
                    # never walked: its screen was not read from the hub (a moment's
                    # misread; live, the next try worked). Not the route's fault, so not
                    # counted -- but not tried again at once either (never a loop)
                    self._learn_later[f"{m}{k}"] = time.time() + 600
                    log.info("idle: %s %d not faced from the hub; trying again in 10 min", m, k + 1)
                elif str(k) not in routes:
                    fails[f"{m}{k}"] = fails.get(f"{m}{k}", 0) + 1
                    self.sched.learned["route_fails"] = fails
                    self.sched.save()
                    log.info("idle: no route to %s %d (%s)", m, k + 1, p)
                return True
        return False

    def start_pending_row(self, machine: str) -> None:
        """Start every machine of the row that is loaded but was never started."""
        food = FOOD_BY_MACHINE[machine]
        for k in sorted(self.pending[machine]):
            tries = self._pending_tries.get((machine, k), 0)
            if tries >= 3:
                # keep it out of the way (counted busy) and say so once
                self.pending[machine].discard(k)
                notify(f"The {machine} {k + 1} is loaded but the bot could not start it: please click its "
                       f"{food.start_sign.split()[-1].lower()}.")
                continue
            self._pending_tries[(machine, k)] = tries + 1
            r = self._routes(machine).get(str(k))
            log.warning("%s %d is loaded but was never started; starting it", machine, k + 1)
            status.activity(f"Starting {machine_label(machine, k)} (it was loaded)", target=(machine, k))
            if r and r.get("walk"):
                self.go_to_machine(machine, k)
            else:
                # no route yet (a loaded machine shows no prompt to stop at): face
                # it from the hub and let the sight-based approach walk up to it
                if not self.to_hub(machine) or self._face_row_machine(machine, k) is None:
                    continue
                ready_at = self.finish_pending(self.snap(), floor=food.floor, record=False)
                if ready_at is not None:
                    self.sched.set_machine(machine, k, ready_at)
                    self.pending[machine].discard(k)
                continue
            try:
                ready_at = self.activate(food)
            except NeedRecovery as e:
                log.warning("could not start %s %d: %s", machine, k + 1, e)
                continue
            self.sched.set_machine(machine, k, ready_at)
            self.pending[machine].discard(k)
            self._pending_tries.pop((machine, k), None)
            status.event("started", machine=machine, k=k, ready_at=ready_at)
            log.info("started pending %s %d -> ready in %d min", machine, k + 1,
                     int((ready_at - time.time()) / 60))

    # ----------------------------------------------------------- scanning
    def scan(self, machine: str) -> None:
        """Read the timers of one machine type: its row from the hub when the row is
        mapped, else the older views from the lever (ground) or the turn round
        upstairs (boards)."""
        if self.row_expected(machine) is not None:
            self.scan_row(machine)
        elif machine == "board":
            self.scan_top()
        else:
            self.scan_ground()

    def scan_ground(self) -> None:
        """Toasters and pans: each mapped row is read from its hub; the others from
        the lever's view (below)."""
        mapped = [m for m in ("toaster", "pan") if self.row_expected(m) is not None]
        for m in mapped:
            self.scan_row(m)
        if len(mapped) < 2:
            self._scan_ground_from_lever(skip=set(mapped))

    def _scan_ground_from_lever(self, skip: set[str] = frozenset()) -> None:
        """Read toaster + pan timers from the Home view. Straight on, the sandwich
        tower hides one toaster's sign and the flag one pan's, and the paid buttons
        cover the last pan: look a little to each side too and merge the views."""
        status.activity("Checking the toasters and pans")
        fr = self.home()
        self.save_debug(fr, "scan_ground", stamp=False)
        views = [fr]
        for key, dur in (("left", 0.15), ("right", 0.30)):
            self.inp.hold([key], dur)
            self.sleep(0.25)
            views.append(self.snap())
        self.inp.hold(["left"], 0.15)            # roughly back; home() aligns exactly next time
        band = tuple(self.S["ground_timer_band"])
        c0 = V.find_collect(fr)
        reads, frees = _merge_ground([V.read_signs(v, band) for v in views], [v.ts for v in views],
                                     c0.x if c0 else fr.W * 0.5, fr.W)
        now = time.time()
        for machine in ("toaster", "pan"):
            if machine in skip:
                continue
            ready = _distinct(reads[machine], self.sched.n, now)
            self.sched.observe(machine, [int(r - now) for r in ready if r > now], frees[machine], complete=True)
        self.scanned_at["ground"] = time.time()
        log.info("ground scan: %s", self.sched.summary())

    def scan_top(self) -> None:
        """Go up, turn the camera a full circle, collect distinct board timers."""
        status.activity("Checking the cutting boards upstairs")
        self.go_up()
        seen: list[tuple[float, int]] = []   # (time read, seconds) -> ready_at
        frees = 0   # most 'PLACE FOOD' signs visible in any single view (a safe lower bound)
        reads = []
        for i in range(7):                       # 7 x 500 ms of turning (~55 deg each): a full circle
            fr = self.snap()
            self.save_debug(fr, f"scan_top_{i}", stamp=False)
            in_view = 0
            for s in V.read_signs(fr, (0, 0.12, 0.885, 0.85)):
                if s.h < 0.010 * fr.H:
                    continue                     # tiny text: a far screen (e.g. the ground floor below)
                if s.seconds is not None and not 0.06 * fr.W < s.x < 0.825 * fr.W:
                    continue                     # cut off at the edge ('9:43' of '1:39:43'); a turn shows it whole
                if s.seconds is None:
                    in_view += 1
                elif s.seconds <= FOODS["kiwi"].cook_s + 5:     # '137:38' is a misread '1:37:38'
                    seen.append((fr.ts, s.seconds))
                    reads.append(f"{s.text}@{s.x / fr.W:.2f},{s.y / fr.H:.2f}")
            frees = max(frees, in_view)
            self.rotate(1, ms=500)
        log.info("top scan read %d free sign(s) at most per view; timers: %s", frees, " ".join(reads))
        now = time.time()
        timers = [int(r - now) for r in _distinct([t + s for t, s in seen], self.sched.n, now) if r > now]
        # boards never seen stay 'unknown' (None) -- never assumed free
        self.sched.observe("board", timers, frees, complete=True)
        self.scanned_at["top"] = time.time()
        log.info("top scan: %s", self.sched.summary())
        self.home()

    # ------------------------------------------------------------- recovery
    def wait_in_game(self, timeout: float) -> bool:
        end = time.time() + timeout
        refocused = 0.0
        while time.time() < end:
            self.ctl.check()
            fr = self.snap()
            if not fr.roblox:
                # Roblox still opening (or another app in front): nothing on this
                # screen is Roblox's -- bring it forward now and then, never act on it
                if time.time() - refocused > 10 and roblox.is_running():
                    roblox.focus(wait_visible=3)
                    refocused = time.time()
                time.sleep(2)
                continue
            if V.hud_present(fr) and not V.in_game(fr) and V.purchase_window(fr):
                self.guard(fr)
            if V.in_game(fr):
                return True
            time.sleep(2)
        return False

    def recover(self, why: str) -> None:
        """Get back to a known state: in game, at the lever."""
        # a dialog over the screen hides the game (a Reconnect button too): never
        # recover -- or worse, rejoin -- around it; the bot waits for it instead
        self._blocked_checked = 0.0
        self.check_blocked()
        log.warning("recovering: %s", why)
        status.activity("Getting back into the game", detail=why)
        fr = self.snap()
        if not fr.roblox and roblox.is_running():
            roblox.focus()
            fr = self.snap()
        pw = V.purchase_window(fr) if self.is_roblox(fr) and not V.in_game(fr) else None
        if pw:
            self.close_purchase(fr, pw)
            fr = self.snap()
        dc = V.disconnected(fr) if fr.roblox else None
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
            if V.in_game(fr) or V.home_visible(fr) or self.wait_in_game(15):   # off our plot: Home brings us back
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
        self._blocked_checked = 0.0
        self.check_blocked()                       # never quit Roblox under a dialog
        # a rejoin quits Roblox: never over and over (at most 4 an hour)
        now = time.time()
        self._rejoins = [t for t in self._rejoins if now - t < 3600]
        if len(self._rejoins) >= 4:
            raise NeedRecovery("rejoined 4 times within the hour; not again for now")
        self._rejoins.append(now)
        link = self.env.get("ROBLOX_SERVER_LINK", "")
        private = roblox.deep_link_private(link) if link else None
        use_public = private is None or self.private_failures >= 3
        url = roblox.deep_link_public(self.cfg["roblox"]["place_id"]) if use_public else private
        log.warning("rejoining (%s)", "PUBLIC server" if use_public else "private server")
        status.activity("Rejoining " + ("a public server" if use_public else "your private server"))
        status.event("rejoin", public=use_public)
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
