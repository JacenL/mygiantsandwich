"""Keyboard/mouse output (tagged CGEvents) and real-user-input monitoring.

Safety properties enforced here, independent of any game logic:
  * Enter/Return/Space/Escape and any modifier combos are never sent.
  * Clicks inside the configured no-click rectangles are refused.
  * Every synthetic event carries a magic tag so the monitor can tell the
    user's own keyboard/trackpad input apart and pause the bot instantly.
  * While paused or stopped, every output call raises instead of acting.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager

import Quartz

log = logging.getLogger("bot.input")

MAGIC = 0x5341_4E44  # 'SAND' -- stamped into kCGEventSourceUserData

KEY = {
    "a": 0, "s": 1, "d": 2, "w": 13, "e": 14, "i": 34, "o": 31,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "pageup": 116, "pagedown": 121,
    "period": 47,   # ONLY used to close Roblox's emote wheel, which '.' toggles
}
# keys that walk the character (the Left/Right arrows only turn the camera)
MOVE_KEYS = {KEY["w"], KEY["a"], KEY["s"], KEY["d"], KEY["up"], KEY["down"]}

# While Roblox is in front, macOS stretches the bot's short sleeps (timer coalescing
# for a background process; neither thread QoS nor an NSProcessInfo activity
# changed it). Measured 2026-12-11: sleep(0.015) took 60-115 ms. So the end of a
# timed key hold or drag step is a busy wait of at most this long.
SPIN_S = 0.13


def precise_sleep(s: float, check=None) -> None:
    """Sleep ``s`` seconds to within a millisecond: coarse sleeps, then a busy
    wait for the last ``SPIN_S``. ``check()`` runs every slice (it may raise)."""
    end = time.perf_counter() + s
    while True:
        left = end - time.perf_counter()
        if left <= 0:
            return
        if check is not None:
            check()
        if left > SPIN_S:
            time.sleep(min(0.02, left - SPIN_S))
F8, F9 = 100, 101
KEY_P, KEY_Q = 35, 12   # with Control+Option: pause/resume, quit
# never sent under any circumstances (Enter could confirm a Buy button, Space
# can activate focused GUI buttons, Escape opens menus)
FORBIDDEN_KEYCODES = {36, 76, 52, 49, 53}


class Paused(Exception):
    """Raised by any output call while the bot is paused."""


class NotFocused(Exception):
    """Roblox is not the frontmost app; nothing was sent."""


class Stopped(Exception):
    """Raised by any output call after a hard stop (F9 / safety stop)."""


class Controller:
    """Pause/stop state shared between the monitor thread and the bot."""

    def __init__(self):
        self.paused = threading.Event()
        self.stopped = threading.Event()
        self.reason = ""
        self.on_change = None  # callback(str)

    def pause(self, why: str):
        if not self.paused.is_set():
            self.reason = why
            self.paused.set()
            log.warning("PAUSED: %s", why)
            if self.on_change:
                self.on_change(f"paused: {why}")

    def resume(self):
        if self.paused.is_set():
            self.paused.clear()
            log.warning("RESUMED")
            if self.on_change:
                self.on_change("resumed")

    def stop(self, why: str):
        self.reason = why
        self.stopped.set()
        log.warning("STOPPED: %s", why)
        if self.on_change:
            self.on_change(f"stopped: {why}")

    def check(self):
        if self.stopped.is_set():
            raise Stopped(self.reason)
        if self.paused.is_set():
            raise Paused(self.reason)


class Inputs:
    def __init__(self, controller: Controller, screen_pts: tuple[float, float], no_click: list, dry: bool = False):
        self.ctl = controller
        self.Wp, self.Hp = screen_pts
        self.no_click = no_click
        self.dry = dry                   # dry=True: log only, post nothing (tests)
        self._src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        self._held: set[int] = set()
        self.last_post = 0.0
        # movement-key presses and clicks so far: what can move the character (the
        # Home and floor buttons are clicks); E presses and camera drags cannot
        self.moves = 0
        self.posted: list[tuple] = []    # record of events (used by tests)
        self.focus_check = None          # callable -> bool (is Roblox frontmost?)
        self._focus_ok_until = 0.0

    def _ensure_focus(self):
        """Keys/clicks must only ever reach Roblox (never the Terminal etc.)."""
        if self.focus_check is None or self.dry:
            return
        now = time.time()
        if now < self._focus_ok_until:
            return
        if not self.focus_check():
            self.release_all()
            raise NotFocused("Roblox is not the frontmost app")
        self._focus_ok_until = now + 0.5

    # ------------------------------------------------------------ low level
    def _post(self, ev, desc: tuple):
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, MAGIC)
        Quartz.CGEventSetFlags(ev, 0)    # no modifiers, ever
        self.posted.append(desc)
        if len(self.posted) > 500:
            del self.posted[:250]
        if desc[0] == "down" or (desc[0] == "key" and desc[2] and desc[1] in MOVE_KEYS):
            self.moves += 1
        if not self.dry:
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        self.last_post = time.time()

    def _key(self, code: int, down: bool):
        if code in FORBIDDEN_KEYCODES:
            raise ValueError(f"refusing to send forbidden key code {code}")
        ev = Quartz.CGEventCreateKeyboardEvent(self._src, code, down)
        self._post(ev, ("key", code, down))
        (self._held.add if down else self._held.discard)(code)

    def release_all(self):
        """Lift every key we may be holding (safe to call while paused)."""
        for code in list(self._held):
            try:
                ev = Quartz.CGEventCreateKeyboardEvent(self._src, code, False)
                self._post(ev, ("key", code, False))
            except Exception:  # pragma: no cover
                pass
        self._held.clear()

    # ----------------------------------------------------------- keyboard
    def tap(self, key: str, hold_s: float = 0.06):
        self.ctl.check()
        self._ensure_focus()
        code = KEY[key]
        self._key(code, True)
        try:
            self._sleep(hold_s)
        finally:
            self._key(code, False)

    def hold(self, keys: list[str], seconds: float):
        """Hold several movement keys together (e.g. ['w','d']) for a while."""
        self.ctl.check()
        self._ensure_focus()
        codes = [KEY[k] for k in keys]
        try:
            for c in codes:
                self._key(c, True)
            self._sleep(seconds)
        finally:
            for c in codes:
                self._key(c, False)

    @contextmanager
    def keys_down(self, keys: list[str]):
        """Hold keys while the caller looks at the screen (``with inp.keys_down(['w']):``).
        They are always let go on leaving, also on pause/stop (the caller's
        ``ctl.check()`` raises) or any error."""
        self.ctl.check()
        self._ensure_focus()
        codes = [KEY[k] for k in keys]
        try:
            for c in codes:
                self._key(c, True)
            yield
        finally:
            for c in codes:
                self._key(c, False)

    def _sleep(self, s: float):
        """Sleep in small slices so a pause/stop interrupts held keys quickly, and
        end on time (``precise_sleep``): a key hold's length is a route's walk."""
        precise_sleep(s, self._check_held)

    def _check_held(self):
        if self.ctl.stopped.is_set() or self.ctl.paused.is_set():
            self.release_all()
            self.ctl.check()

    # -------------------------------------------------------------- mouse
    def to_points(self, x_px: float, y_px: float, frame_w: int, frame_h: int) -> tuple[float, float]:
        return x_px * self.Wp / frame_w, y_px * self.Hp / frame_h

    def in_no_click(self, nx: float, ny: float) -> bool:
        return any(r[0] <= nx <= r[2] and r[1] <= ny <= r[3] for r in self.no_click)

    def move(self, xp: float, yp: float):
        self.ctl.check()
        self._ensure_focus()
        ev = Quartz.CGEventCreateMouseEvent(self._src, Quartz.kCGEventMouseMoved, (xp, yp), Quartz.kCGMouseButtonLeft)
        self._post(ev, ("move", round(xp), round(yp)))

    def click(self, xp: float, yp: float, *, allow_masked: bool = False):
        """Left click at a point (in *points*). Refuses the no-click areas."""
        self.ctl.check()
        nx, ny = xp / self.Wp, yp / self.Hp
        if not allow_masked and self.in_no_click(nx, ny):
            raise ValueError(f"refusing click inside a no-click area at ({nx:.3f},{ny:.3f})")
        self.move(xp, yp)
        self._sleep(0.05)
        down = Quartz.CGEventCreateMouseEvent(self._src, Quartz.kCGEventLeftMouseDown, (xp, yp), Quartz.kCGMouseButtonLeft)
        up = Quartz.CGEventCreateMouseEvent(self._src, Quartz.kCGEventLeftMouseUp, (xp, yp), Quartz.kCGMouseButtonLeft)
        self._post(down, ("down", round(xp), round(yp)))
        self._sleep(0.06)
        self._post(up, ("up", round(xp), round(yp)))

    def click_norm(self, nx: float, ny: float, **kw):
        self.click(nx * self.Wp, ny * self.Hp, **kw)

    def right_drag(self, dx_pts: float, dy_pts: float = 0.0, steps: int = 12, at=(0.70, 0.62),
                   step_pts: int = 60):
        """Turn the Roblox camera: hold the right button and move by (dx, dy) points
        (dy > 0 tilts it to look further down). Starts at ``at`` (normalised): open
        3D view -- over the chat window (top left) or a prompt panel Roblox ignores
        the drag (measured live), and the right-side paid buttons are never touched.
        The size of the steps does not matter: live, 600 points in 10-, 40-, 120-,
        300- and 600-point steps all turned the camera exactly as far (2026-12-11)."""
        self.ctl.check()
        self._ensure_focus()
        if self.in_no_click(*at):
            raise ValueError(f"refusing to start a drag inside a no-click area at {at}")
        cx, cy = self.Wp * at[0], self.Hp * at[1]
        steps = max(4, steps, int(max(abs(dx_pts), abs(dy_pts)) // max(1, step_pts)))
        self.move(cx, cy)
        self._sleep(0.03)
        down = Quartz.CGEventCreateMouseEvent(self._src, Quartz.kCGEventRightMouseDown, (cx, cy), Quartz.kCGMouseButtonRight)
        self._post(down, ("rdown", round(cx), round(cy)))
        sent_x = sent_y = 0
        try:
            for i in range(1, steps + 1):
                # whole-point deltas that add up to exactly (dx, dy)
                tx, ty = round(dx_pts * i / steps), round(dy_pts * i / steps)
                ddx, ddy = tx - sent_x, ty - sent_y
                sent_x, sent_y = tx, ty
                ev = Quartz.CGEventCreateMouseEvent(self._src, Quartz.kCGEventRightMouseDragged, (cx, cy), Quartz.kCGMouseButtonRight)
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaX, int(ddx))
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventDeltaY, int(ddy))
                self._post(ev, ("rdrag", int(ddx), int(ddy)))
                self._sleep(0.015)
        finally:
            up = Quartz.CGEventCreateMouseEvent(self._src, Quartz.kCGEventRightMouseUp, (cx, cy), Quartz.kCGMouseButtonRight)
            self._post(up, ("rup", round(cx), round(cy)))

    def scroll(self, lines: int):
        self.ctl.check()
        self._ensure_focus()
        ev = Quartz.CGEventCreateScrollWheelEvent(self._src, Quartz.kCGScrollEventUnitLine, 1, int(lines))
        self._post(ev, ("scroll", int(lines)))


class InputMonitor(threading.Thread):
    """Listen-only event tap: user input pauses the bot, F8 toggles, F9 stops.

    Requires Input Monitoring (or Accessibility) permission for the terminal.
    """

    MASK = (
        Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
        | Quartz.CGEventMaskBit(Quartz.kCGEventMouseMoved)
        | Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDown)
        | Quartz.CGEventMaskBit(Quartz.kCGEventRightMouseDown)
        | Quartz.CGEventMaskBit(Quartz.kCGEventScrollWheel)
        | Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDragged)
    )

    def __init__(self, controller: Controller, inputs: Inputs, auto_pause: bool = True,
                 own_hotkeys: bool = True, ignore=()):
        """``own_hotkeys``: F8/F9 and Control+Option+P/Q work (off when the
        Sandwicher app owns the hotkeys). ``ignore``: (key code, modifier flags)
        presses that never count as the user touching the keyboard -- the app's
        own hotkeys, which it handles itself."""
        super().__init__(daemon=True, name="input-monitor")
        self.ctl = controller
        self.inputs = inputs
        self.auto_pause = auto_pause
        self.own_hotkeys = own_hotkeys
        self.ignore = {(int(c), int(f)) for c, f in ignore}
        self.ok = threading.Event()
        self.failed = threading.Event()
        self.untagged_seen = 0
        self.recent_keys: list[tuple[int, int]] = []   # (keycode, flags) of real key presses
        self._last_toggle = 0.0
        self._tap = None
        self.touch_reason = "you touched the keyboard/trackpad (resume: Control+Option+P, or type r + Return)"
        # a system dialog the bot is waiting on: (x, y, w, h) in screen points, and
        # until when pointer moves still belong to answering it
        self.dialog_rect = None
        self.dialog_grace_until = 0.0

    def answering_dialog(self, etype, where) -> bool:
        """The bot waits for the user to answer a system dialog and says it carries
        on by itself afterwards: moving the pointer to the dialog and clicking it is
        not 'the user took over'. Keys and clicks elsewhere still are. ``where`` is
        the event's (x, y) in screen points."""
        moves = (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDragged)
        rect = self.dialog_rect
        if rect is None:
            return etype in moves and time.time() < self.dialog_grace_until
        if etype in moves:
            return True
        if etype in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventRightMouseDown):
            x, y, w, h = rect
            m = 16                               # its shadow and a slightly-off click
            return x - m <= where[0] <= x + w + m and y - m <= where[1] <= y + h + m
        return False

    def waiting_on_dialog(self, rect):
        """Set while the bot waits on a dialog (its rect), None once it is gone."""
        if rect is None and self.dialog_rect is not None:
            self.dialog_grace_until = time.time() + 3.0   # moving away from it
        self.dialog_rect = rect

    def _cb(self, proxy, etype, event, refcon):
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                Quartz.CGEventTapEnable(self._tap, True)
                return event
            tag = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData)
            if tag == MAGIC:
                return event
            if etype == Quartz.kCGEventKeyDown:
                code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                flags = Quartz.CGEventGetFlags(event)
                self.recent_keys.append((int(code), int(flags)))
                del self.recent_keys[:-20]
                now = time.time()
                mods = flags & (Quartz.kCGEventFlagMaskControl | Quartz.kCGEventFlagMaskAlternate
                                | Quartz.kCGEventFlagMaskShift | Quartz.kCGEventFlagMaskCommand)
                if (int(code), int(mods)) in self.ignore:
                    return event                  # the app's hotkey: it pauses/stops us itself
                ctrl_opt = (flags & Quartz.kCGEventFlagMaskControl) and (flags & Quartz.kCGEventFlagMaskAlternate)
                # quit: F9, or Control+Option+Q
                if self.own_hotkeys and (code == F9 or (ctrl_opt and code == KEY_Q)):
                    self.ctl.stop("quit hotkey pressed")
                    return event
                # pause/resume: F8, or Control+Option+P
                if self.own_hotkeys and (code == F8 or (ctrl_opt and code == KEY_P)) \
                        and now - self._last_toggle > 0.4:
                    self._last_toggle = now
                    if self.ctl.paused.is_set():
                        self.ctl.resume()
                    else:
                        self.ctl.pause("pause hotkey pressed")
                    return event
            # any other real input => pause (user is back at the keyboard)
            self.untagged_seen += 1
            if etype != Quartz.kCGEventKeyDown and (self.dialog_rect is not None
                                                    or time.time() < self.dialog_grace_until):
                p = Quartz.CGEventGetLocation(event)
                if self.answering_dialog(etype, (p.x, p.y)):
                    return event
            if self.auto_pause and not self.ctl.paused.is_set():
                # ignore untagged events within 40 ms of our own posts (OS echoes)
                if time.time() - self.inputs.last_post > 0.04:
                    self.ctl.pause(self.touch_reason)
        except Exception:  # never let the callback throw into the OS
            log.exception("input monitor callback error")
        return event

    def run(self):
        self._tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly, self.MASK, self._cb, None)
        if self._tap is None:
            log.error("could not create event tap -- grant Input Monitoring to your terminal")
            self.failed.set()
            return
        src = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self._tap, True)
        self.ok.set()
        Quartz.CFRunLoopRun()
