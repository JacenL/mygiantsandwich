"""Sandwicher: the macOS app around the bot.

    .venv/bin/python -m sandwich_bot.app        # from source (add --dev for job-file control)
    Sandwicher.app                              # packaged

Two windows, both web pages (``web/``) in WKWebViews:

* the main window -- dashboard, machines, activity, settings, user guide, setup;
* the in-game overlay -- a small panel at the side of the screen that floats over
  full-screen Roblox while the bot runs. It never takes keyboard focus, macOS
  leaves it out of screenshots (the bot never sees it), and it only takes clicks
  under the user's own pointer, so the bot's clicks always reach Roblox.

All logic lives in ``controller.py``; this file is the AppKit glue.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time
import uuid

import objc
from AppKit import (NSAlert, NSAnimationContext, NSApp, NSAppearance, NSApplication,
                    NSApplicationActivationPolicyRegular, NSBackingStoreBuffered, NSBezierPath,
                    NSBitmapImageRep, NSColor, NSEventModifierFlagCommand, NSEventModifierFlagOption,
                    NSEventModifierFlagShift, NSImage, NSMenu, NSMenuItem, NSPanel, NSPasteboard,
                    NSPasteboardTypeString, NSScreen, NSSound, NSToolbar, NSVisualEffectView,
                    NSWindow, NSWorkspace)
from Foundation import NSURL, NSEdgeInsets, NSMakeRect, NSMakeSize, NSObject, NSRunLoop, NSRunLoopCommonModes, NSTimer
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

from .. import roblox
from ..config import DATA, FROZEN, ROOT
from . import perms
from .controller import VERSION, Controller
from .hotkeys import HotkeyTap

log = logging.getLogger("app")

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
DARK = "NSAppearanceNameDarkAqua"
OVERLAY_W = 236
# borderless | nonactivating; join all Spaces | full-screen auxiliary | stationary | ignores cycle
PANEL_STYLE = 0 | (1 << 7)
PANEL_BEHAVIOR = (1 << 0) | (1 << 8) | (1 << 4) | (1 << 6)
WINDOW_STYLE = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3) | (1 << 15)   # titled closable mini resizable fullSizeContent


def _safe(fn):
    """Never let a Python error escape into AppKit (it would end the app)."""
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except Exception:  # noqa: BLE001
            log.exception("error in %s", fn.__name__)
            return None
    wrapper.__name__ = fn.__name__
    return wrapper


# ================================================================ ObjC classes
class Bridge(NSObject, protocols=[objc.protocolNamed("WKScriptMessageHandler")]):
    """Messages from a page: window.webkit.messageHandlers.sw.postMessage(JSON string)."""

    def initWithHandler_(self, handler):
        self = objc.super(Bridge, self).init()
        if self is None:
            return None
        self.handler = handler
        return self

    def userContentController_didReceiveScriptMessage_(self, ucc, message):
        try:
            body = message.body()
            self.handler(json.loads(body) if isinstance(body, str) else dict(body))
        except Exception:  # noqa: BLE001
            log.exception("bad message from the page")


class OverlayPanel(NSPanel):
    def canBecomeKeyWindow(self):
        return False

    def canBecomeMainWindow(self):
        return False


class FirstMouseWebView(WKWebView):
    def acceptsFirstMouse_(self, event):
        return True


class AppDelegate(NSObject):
    def initWithApp_(self, app):
        self = objc.super(AppDelegate, self).init()
        if self is None:
            return None
        self.app = app
        return self

    def applicationDidFinishLaunching_(self, note):
        _safe(self.app.launched)()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, sender, visible):
        _safe(self.app.show_main)()
        return True

    def applicationShouldTerminate_(self, sender):
        r = _safe(self.app.should_terminate)()
        return 1 if r is None else r

    def applicationWillTerminate_(self, note):
        _safe(self.app.will_terminate)()

    def windowShouldClose_(self, win):
        win.orderOut_(None)          # keep running (and the bot with it); the Dock icon brings it back
        return False

    def tick_(self, timer):
        _safe(self.app.tick)()

    # menu actions
    def showMain_(self, sender):
        _safe(self.app.show_main)()

    def toggleBot_(self, sender):
        _safe(self.app.ctrl.toggle)()

    def stopBot_(self, sender):
        _safe(self.app.ctrl.stop)()

    def testRun_(self, sender):
        _safe(self.app.ctrl.start)("once")

    def leverTest_(self, sender):
        _safe(self.app.ctrl.start)("dry")

    def showPage_(self, sender):
        page = ["dashboard", "machines", "activity", "settings"][max(0, min(3, sender.tag()))]
        _safe(self.app.show_page)(page)

    def showGuide_(self, sender):
        _safe(self.app.show_page)("guide")

    def toggleOverlay_(self, sender):
        c = self.app.ctrl
        _safe(c.update_settings)({"overlay": {"enabled": not c.settings["overlay"]["enabled"]}})

    def showAbout_(self, sender):
        _safe(self.app.show_page)("about")

    def validateMenuItem_(self, item):
        a = item.action()
        c = self.app.ctrl
        if a == "toggleOverlay:":
            item.setState_(1 if c.settings["overlay"]["enabled"] else 0)
        elif a == "toggleBot:":
            item.setTitle_({"idle": "Start", "countdown": "Cancel Countdown", "starting": "Pause",
                            "running": "Pause", "paused": "Resume"}.get(c.phase, "Start"))
            return c.phase != "stopping"
        elif a == "stopBot:":
            return c.phase in ("countdown", "starting", "running", "paused")
        elif a in ("testRun:", "leverTest:"):
            return c.phase == "idle"
        return True


# =================================================================== the app
class SandwicherApp:
    """Implements the ``ui`` the controller talks to, plus windows and menus."""

    def __init__(self, dev: bool = False):
        self.dev = dev
        self.ctrl = Controller(self)
        self.delegate = AppDelegate.alloc().initWithApp_(self)
        self.main_win = None
        self.main_web = None
        self.overlay = None
        self.overlay_web = None
        self.overlay_h = 300.0
        self.overlay_on = False
        self.overlay_interactive = None
        self.loaded = {"main": False, "overlay": False}
        self.tap = None
        self.tap_retry = 0.0
        self._mouse = None               # latest (x, y, by_bot) from the event tap
        self.quitting = False
        self._keep = []
        self._last_url = None
        self._next_jobs = 0.0
        self._notified_auth = False

    # ------------------------------------------------------------ lifecycle
    def launched(self):
        app = NSApp()
        self._menus()
        if not FROZEN:
            icon = os.path.join(ROOT, "packaging", "icon.png")
            if os.path.exists(icon):
                app.setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(icon))
        self._main_window()
        self._overlay_panel()
        self._start_tap()
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.1, self.delegate, "tick:", None, True)
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
        self.timer = timer
        app.activateIgnoringOtherApps_(True)
        log.info("Sandwicher %s started (data: %s)", VERSION, DATA)

    def should_terminate(self):
        if not self.ctrl.proc.running:
            return 1
        NSApp().activateIgnoringOtherApps_(True)
        alert = NSAlert.alloc().init()
        alert.setMessageText_("Stop the bot and quit Sandwicher?")
        alert.setInformativeText_("The bot is still running. It lets go of every key and saves its "
                                  "progress before Sandwicher quits.")
        alert.addButtonWithTitle_("Stop & Quit")
        alert.addButtonWithTitle_("Cancel")
        if alert.runModal() != 1000:
            return 0
        self.quitting = True
        self.ctrl.quit_now()
        return 2                       # NSTerminateLater: replied once the bot has exited

    def will_terminate(self):
        self.ctrl.proc.kill_now()

    def show_main(self):
        if self.main_win is not None:
            self.main_win.makeKeyAndOrderFront_(None)
            NSApp().activateIgnoringOtherApps_(True)

    def show_page(self, page: str):
        self.show_main()
        self.send("show", {"page": page}, overlay=False)

    # ------------------------------------------------------------- windows
    def _web(self, name: str, frame, cls=WKWebView):
        cfg = WKWebViewConfiguration.alloc().init()
        ucc = WKUserContentController.alloc().init()
        bridge = Bridge.alloc().initWithHandler_(lambda msg, n=name: self.on_message(n, msg))
        ucc.addScriptMessageHandler_name_(bridge, "sw")
        cfg.setUserContentController_(ucc)
        if self.dev:
            cfg.preferences().setValue_forKey_(True, "developerExtrasEnabled")
        web = cls.alloc().initWithFrame_configuration_(frame, cfg)
        web.setValue_forKey_(False, "drawsBackground")
        web.setAllowsMagnification_(False)
        web.setAllowsBackForwardNavigationGestures_(False)
        if self.dev and web.respondsToSelector_("setInspectable:"):
            web.setInspectable_(True)
        self._keep.append((bridge, ucc))           # keep the message handler alive
        page = os.path.join(WEB, f"{name if name != 'main' else 'index'}.html")
        web.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(page), NSURL.fileURLWithPath_(WEB))
        return web

    def _main_window(self):
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 1100, 740), WINDOW_STYLE, NSBackingStoreBuffered, False)
        win.setTitle_("Sandwicher")
        win.setTitlebarAppearsTransparent_(True)
        win.setTitleVisibility_(1)                      # hidden
        tb = NSToolbar.alloc().initWithIdentifier_("sandwicher.main")
        win.setToolbar_(tb)
        win.setToolbarStyle_(3)                         # unified: a tall title bar, traffic lights inset
        win.setTitlebarSeparatorStyle_(1)               # none
        win.setMinSize_(NSMakeSize(920, 640))
        win.setAppearance_(NSAppearance.appearanceNamed_(DARK))
        win.setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(0.06, 0.055, 0.075, 1.0))
        win.setReleasedWhenClosed_(False)
        win.setDelegate_(self.delegate)
        fx = NSVisualEffectView.alloc().initWithFrame_(win.contentView().bounds())
        fx.setMaterial_(7)                              # sidebar
        fx.setBlendingMode_(0)                          # behind the window
        fx.setState_(1)                                 # always active
        fx.setAutoresizingMask_(2 | 16)
        win.setContentView_(fx)
        web = self._web("main", fx.bounds())
        web.setAutoresizingMask_(2 | 16)
        fx.addSubview_(web)
        self.main_win, self.main_web = win, web
        if not win.setFrameUsingName_("SandwicherMainWindow"):
            win.center()
        win.setFrameAutosaveName_("SandwicherMainWindow")
        win.makeKeyAndOrderFront_(None)

    def _overlay_panel(self):
        h = self.overlay_h
        panel = OverlayPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, OVERLAY_W, h), PANEL_STYLE, NSBackingStoreBuffered, False)
        panel.setFloatingPanel_(True)                   # (sets the floating level: set ours after it)
        panel.setLevel_(25)                             # status window level: above full-screen apps
        panel.setCollectionBehavior_(PANEL_BEHAVIOR)
        panel.setHidesOnDeactivate_(False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setSharingType_(0)                        # left out of every screenshot: the bot never sees it
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setWorksWhenModal_(True)
        panel.setIgnoresMouseEvents_(True)
        panel.setAppearance_(NSAppearance.appearanceNamed_(DARK))
        panel.setReleasedWhenClosed_(False)
        panel.setAlphaValue_(0.0)
        fx = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, OVERLAY_W, h))
        fx.setMaterial_(13)                             # HUD window
        fx.setBlendingMode_(0)
        fx.setState_(1)
        fx.setMaskImage_(_rounded_mask(16))
        fx.setAutoresizingMask_(2 | 16)
        panel.setContentView_(fx)
        web = self._web("overlay", fx.bounds(), cls=FirstMouseWebView)
        web.setAutoresizingMask_(2 | 16)
        fx.addSubview_(web)
        self.overlay, self.overlay_web = panel, web
        self._place_overlay()

    def _screen(self):
        scr = NSScreen.screens()[0] if NSScreen.screens() else NSScreen.mainScreen()
        return scr.frame()

    def _place_overlay(self, keep_top: float | None = None):
        """Default spot: the right edge, over the game's paid-buttons column (the
        bot never clicks there); or where the user dragged it."""
        fr = self._screen()
        W, H = fr.size.width, fr.size.height
        h = self.overlay_h
        ov = self.ctrl.settings["overlay"]
        if ov.get("x") is not None and ov.get("y") is not None:
            x, top = ov["x"], ov["y"]
        else:
            x = W - OVERLAY_W - 10
            top = 0.15 * H + max(0.0, (0.60 * H - h) / 2)
        if keep_top is not None:
            top = keep_top
        x = max(4.0, min(W - OVERLAY_W - 4, x))
        top = max(4.0, min(H - h - 4, top))
        self.overlay.setFrame_display_(NSMakeRect(x, H - top - h, OVERLAY_W, h), True)
        self.overlay.invalidateShadow()

    def _overlay_top(self) -> float:
        f = self.overlay.frame()
        return self._screen().size.height - f.origin.y - f.size.height

    # ------------------------------------------------- the controller's ui
    def send(self, kind: str, data, overlay: bool = True):
        js = None
        for name, web in (("main", self.main_web), ("overlay", self.overlay_web)):
            if web is None or not self.loaded[name] or (name == "overlay" and not overlay):
                continue
            if js is None:
                js = "window.SW&&SW.recv(%s)" % json.dumps({"kind": kind, "data": data}, default=str)
            web.evaluateJavaScript_completionHandler_(js, None)

    def toast(self, text: str, kind: str = "info"):
        if text:
            self.send("toast", {"text": text, "kind": kind})

    def play(self, name: str):
        if self.ctrl.settings.get("sounds"):
            s = NSSound.soundNamed_(name)
            if s is not None:
                s.setVolume_(0.35)
                s.play()

    def dock_badge(self, text):
        NSApp().dockTile().setBadgeLabel_(text)

    def release_keys(self):
        """After the bot ended: let go of every key (and the right mouse button) it
        may have been holding -- a bot that was killed cannot do it itself, and Roblox
        would keep walking. Tagged like the bot's own events; a key-up nobody
        pressed does nothing."""
        import Quartz

        from ..inputs import KEY, MAGIC
        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        events = [Quartz.CGEventCreateKeyboardEvent(src, code, False) for code in sorted(set(KEY.values()))]
        loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        events.append(Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventRightMouseUp, loc, Quartz.kCGMouseButtonRight))
        for ev in events:
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, MAGIC)
            Quartz.CGEventSetFlags(ev, 0)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    def activate_roblox(self):
        threading.Thread(target=roblox.activate, daemon=True).start()

    def set_overlay(self, visible: bool):
        if self.overlay is None or visible == self.overlay_on:
            return
        self.overlay_on = visible
        panel = self.overlay
        if visible:
            self._place_overlay()
            panel.orderFrontRegardless()

        def change(ctx):
            ctx.setDuration_(0.28)
            panel.animator().setAlphaValue_(1.0 if visible else 0.0)

        def done():
            if not self.overlay_on:
                panel.orderOut_(None)
        NSAnimationContext.runAnimationGroup_completionHandler_(change, done)

    def mac_notify(self, title: str, text: str):
        if not self.ctrl.settings.get("notifications") or not text:
            return
        if NSApp().isActive() and self.main_win is not None and self.main_win.isVisible():
            return                                    # the window shows it already
        if FROZEN and _un_notify(title, text, ask=not self._notified_auth):
            self._notified_auth = True
            return
        msg = text.replace("\\", "/").replace('"', "'")[:240]
        ttl = title.replace('"', "'")
        subprocess.Popen(["osascript", "-e", f'display notification "{msg}" with title "{ttl}"'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ---------------------------------------------------------- messages
    def on_message(self, src: str, m: dict):
        t = m.get("type")
        c = self.ctrl
        if t == "ready":
            self.loaded[src] = True
            payload = c.init_payload()
            payload.update(self._env_info())
            js = "window.SW&&SW.recv(%s)" % json.dumps({"kind": "init", "data": payload}, default=str)
            (self.main_web if src == "main" else self.overlay_web).evaluateJavaScript_completionHandler_(js, None)
        elif t == "start":
            c.start(m.get("mode", "normal"))
        elif t == "toggle":
            c.toggle()
        elif t == "pause":
            c.pause()
        elif t == "resume":
            c.resume()
        elif t == "stop":
            c.stop()
        elif t == "cancel":
            c.cancel_countdown()
        elif t == "settings":
            c.update_settings(m.get("patch") or {})
        elif t == "hotkey":
            err = c.set_hotkey(m.get("slot", ""), m.get("code", ""), m.get("mods") or [])
            self.send("hotkeyResult", {"slot": m.get("slot"), "error": err}, overlay=False)
        elif t == "recording":
            c.recording = bool(m.get("on"))
        elif t == "perm":
            which = m.get("which", "")
            (perms.request if m.get("action") == "request" else perms.open_pane)(which)
        elif t == "relaunch":
            self.relaunch()
        elif t == "roblox":
            self.roblox_action(m.get("action", ""))
        elif t == "open":
            self._last_url = m.get("url")
            self.open_thing(m.get("what", ""))
        elif t == "reset":
            c.reset(m.get("what", ""))
        elif t == "copy":
            pb = NSPasteboard.generalPasteboard()
            pb.clearContents()
            pb.setString_forType_(str(m.get("text", "")), NSPasteboardTypeString)
        elif t == "onboarded":
            c.update_settings({"onboarded": True})
        elif t == "overlaySize":
            self.overlay_size(float(m.get("h") or 0))
        elif t == "overlayDrag":
            f = self.overlay.frame()
            self.overlay.setFrameOrigin_((f.origin.x + float(m.get("dx", 0)), f.origin.y - float(m.get("dy", 0))))
        elif t == "overlayDragEnd":
            f = self.overlay.frame()
            c.update_settings({"overlay": {"x": float(f.origin.x), "y": self._overlay_top()}})
        elif t == "overlayReset":
            c.update_settings({"overlay": {"x": None, "y": None}})
            c.settings["overlay"]["x"] = c.settings["overlay"]["y"] = None
            self._place_overlay()
        elif t == "showMain":
            self.show_page(m.get("page", "dashboard"))
        elif t == "quit":
            NSApp().terminate_(None)
        elif t == "jsError":
            log.warning("page error (%s): %s at %s:%s:%s", src, m.get("msg"), m.get("src"), m.get("line"), m.get("col"))

    def overlay_size(self, h: float):
        h = max(48.0, min(640.0, h))
        if abs(h - self.overlay_h) < 0.5:
            return
        top = self._overlay_top()
        self.overlay_h = h
        self._place_overlay(keep_top=top)

    def roblox_action(self, action: str):
        ws = NSWorkspace.sharedWorkspace()
        installed = ws.URLForApplicationWithBundleIdentifier_(roblox.ROBLOX_BUNDLE) is not None
        if not installed:
            ws.openURL_(NSURL.URLWithString_("https://www.roblox.com/download"))
            return
        if action == "join":
            link = roblox.deep_link_private(self.ctrl.settings.get("server_link", ""))
            url = link or roblox.deep_link_public(self.ctrl_cfg_place())
            roblox.open_url(url)
        elif action == "fullscreen":
            def go():
                roblox.activate()
                time.sleep(1.2)
                roblox.ensure_fullscreen()
            threading.Thread(target=go, daemon=True).start()
        else:
            self.activate_roblox()

    @staticmethod
    def ctrl_cfg_place() -> int:
        from .. import config
        return config.load()["roblox"]["place_id"]

    def open_thing(self, what: str):
        ws = NSWorkspace.sharedWorkspace()
        if what == "data":
            os.makedirs(DATA, exist_ok=True)
            ws.openURL_(NSURL.fileURLWithPath_(DATA))
        elif what == "url":
            url = str(self._last_url or "")
            if url.startswith(("https://", "http://")):
                ws.openURL_(NSURL.URLWithString_(url))
        elif what == "log":
            p = os.path.join(DATA, "logs", "bot.log")
            if os.path.exists(p):
                ws.openURL_(NSURL.fileURLWithPath_(p))
            else:
                self.toast("There is no log yet: it starts with the first run.", "info")

    def relaunch(self):
        if FROZEN:
            bundle = os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", ".."))
            cmd = f'sleep 1.2; open "{bundle}"'
        else:
            argv = " ".join(f'"{a}"' for a in [sys.executable, "-m", "sandwich_bot.app", *sys.argv[1:]])
            cmd = f'sleep 1.2; cd "{ROOT}" && {argv} >/dev/null 2>&1'
        subprocess.Popen(["/bin/sh", "-c", cmd], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        NSApp().terminate_(None)

    def _env_info(self) -> dict:
        fr = self._screen()
        w, h = float(fr.size.width), float(fr.size.height)
        ws = NSWorkspace.sharedWorkspace()
        return {"screen": {"w": w, "h": h, "ok": abs(w / h - 1512 / 982) < 0.03},
                "robloxInstalled": ws.URLForApplicationWithBundleIdentifier_(roblox.ROBLOX_BUNDLE) is not None,
                "tapOk": self.tap is not None and self.tap.ok.is_set(),
                "dev": self.dev, "frozen": FROZEN}

    # --------------------------------------------------------------- tick
    def tick(self):
        self.ctrl.tick()
        if self.quitting and not self.ctrl.proc.running:
            self.quitting = False
            NSApp().replyToApplicationShouldTerminate_(True)
            return
        now = time.time()
        if (self.tap is None or self.tap.failed.is_set()) and now > self.tap_retry:
            self.tap_retry = now + 3.0
            self._start_tap()
        self._overlay_mouse()
        if self.dev and now >= self._next_jobs:
            self._next_jobs = now + 0.5
            self._dev_jobs()

    def _start_tap(self):
        if self.tap is not None and not self.tap.failed.is_set():
            return
        if not perms.status()["input"]:
            return
        tap = HotkeyTap(on_key=lambda code, flags: self.ctrl.inbox.put(("key", code, flags)),
                        on_mouse=self._on_mouse)
        tap.start()
        tap.ok.wait(1.0)
        self.tap = tap
        if tap.ok.is_set():
            self.send("tap", {"ok": True}, overlay=False)

    def _on_mouse(self, x: float, y: float, by_bot: bool):
        self._mouse = (x, y, by_bot)

    def _overlay_mouse(self):
        """Clickable only under the user's own pointer (never the bot's)."""
        if self.overlay is None or not self.overlay_on:
            want = False
        elif self.tap is None or not self.tap.ok.is_set():
            want = True                                  # no way to tell: let the user click it
        else:
            m = self._mouse
            if m is None:
                want = self.overlay_interactive or False
            else:
                x, y, by_bot = m
                f = self.overlay.frame()
                top = self._overlay_top()
                inside = f.origin.x - 2 <= x <= f.origin.x + f.size.width + 2 and top - 2 <= y <= top + f.size.height + 2
                want = inside and not by_bot
        if want != self.overlay_interactive:
            self.overlay_interactive = want
            if self.overlay is not None:
                self.overlay.setIgnoresMouseEvents_(not want)
            self.send("hover", {"on": want})

    # ------------------------------------------------------- dev control
    def _dev_jobs(self):
        """--dev: one-line commands in <data>/debug/jobs/app*.job (for testing):
        start [normal|once|dry] | toggle | pause | resume | stop | page <name> |
        snapshot <main|overlay> | overlay <show|hide> | js <code> | quit"""
        d = os.path.join(DATA, "debug", "jobs")
        try:
            names = sorted(n for n in os.listdir(d) if n.startswith("app") and n.endswith(".job"))
        except OSError:
            return
        for n in names:
            p = os.path.join(d, n)
            try:
                with open(p) as f:
                    line = f.read().strip()
                os.remove(p)
            except OSError:
                continue
            log.info("dev job: %s", line)
            cmd, _, arg = line.partition(" ")
            c = self.ctrl
            if cmd == "start":
                c.start(arg or "normal")
            elif cmd in ("toggle", "pause", "resume", "stop"):
                getattr(c, cmd)()
            elif cmd == "page":
                self.show_page(arg)
            elif cmd == "snapshot":
                self.snapshot(arg or "main")
            elif cmd == "overlay":
                self.overlay_on = not (arg == "show")
                self.set_overlay(arg == "show")
            elif cmd == "js":
                target = self.overlay_web if arg.startswith("@overlay ") else self.main_web
                code = arg[len("@overlay "):] if arg.startswith("@overlay ") else arg
                target.evaluateJavaScript_completionHandler_(code, None)
            elif cmd == "quit":
                NSApp().terminate_(None)

    def snapshot(self, which: str):
        web = self.overlay_web if which == "overlay" else self.main_web
        out = os.path.join(DATA, "debug", f"snap_{which}.png")

        def done(image, error):
            try:
                if image is None:
                    log.warning("snapshot failed: %s", error)
                    return
                rep = NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation())
                data = rep.representationUsingType_properties_(4, {})      # PNG
                data.writeToFile_atomically_(out, True)
                log.info("snapshot saved: %s", out)
            except Exception:  # noqa: BLE001
                log.exception("snapshot")
        web.takeSnapshotWithConfiguration_completionHandler_(None, done)

    # -------------------------------------------------------------- menus
    def _menus(self):
        d = self.delegate
        bar = NSMenu.alloc().init()

        def submenu(title):
            top = NSMenuItem.alloc().init()
            m = NSMenu.alloc().initWithTitle_(title)
            top.setSubmenu_(m)
            bar.addItem_(top)
            return m

        def add(menu, title, action, key="", mods=None, target=d, tag=0):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            if mods is not None:
                it.setKeyEquivalentModifierMask_(mods)
            if target is not None:
                it.setTarget_(target)
            it.setTag_(tag)
            menu.addItem_(it)
            return it
        cmd = NSEventModifierFlagCommand
        app_m = submenu("Sandwicher")
        add(app_m, "About Sandwicher", "showAbout:")
        app_m.addItem_(NSMenuItem.separatorItem())
        add(app_m, "Settings…", "showPage:", ",", tag=3)
        app_m.addItem_(NSMenuItem.separatorItem())
        add(app_m, "Hide Sandwicher", "hide:", "h", target=NSApp())
        add(app_m, "Hide Others", "hideOtherApplications:", "h", cmd | NSEventModifierFlagOption, target=NSApp())
        add(app_m, "Show All", "unhideAllApplications:", target=NSApp())
        app_m.addItem_(NSMenuItem.separatorItem())
        add(app_m, "Quit Sandwicher", "terminate:", "q", target=NSApp())
        edit = submenu("Edit")
        add(edit, "Undo", "undo:", "z", target=None)
        add(edit, "Redo", "redo:", "z", cmd | NSEventModifierFlagShift, target=None)
        edit.addItem_(NSMenuItem.separatorItem())
        add(edit, "Cut", "cut:", "x", target=None)
        add(edit, "Copy", "copy:", "c", target=None)
        add(edit, "Paste", "paste:", "v", target=None)
        add(edit, "Select All", "selectAll:", "a", target=None)
        bot = submenu("Bot")
        add(bot, "Start", "toggleBot:", "r")
        add(bot, "Stop", "stopBot:", ".")
        bot.addItem_(NSMenuItem.separatorItem())
        add(bot, "Test Run (one of each food)", "testRun:")
        add(bot, "Lever Test (buys nothing)", "leverTest:")
        view = submenu("View")
        for i, name in enumerate(("Dashboard", "Machines", "Activity", "Settings")):
            add(view, name, "showPage:", str(i + 1), tag=i)
        view.addItem_(NSMenuItem.separatorItem())
        add(view, "Show In-Game Overlay", "toggleOverlay:")
        win = submenu("Window")
        add(win, "Close Window", "performClose:", "w", target=None)
        add(win, "Minimize", "performMiniaturize:", "m", target=None)
        add(win, "Zoom", "performZoom:", target=None)
        add(win, "Sandwicher", "showMain:", "0")
        win.addItem_(NSMenuItem.separatorItem())
        add(win, "Bring All to Front", "arrangeInFront:", target=NSApp())
        hlp = submenu("Help")
        add(hlp, "Sandwicher User Guide", "showGuide:", "?")
        NSApp().setMainMenu_(bar)
        NSApp().setWindowsMenu_(win)
        NSApp().setHelpMenu_(hlp)


# ================================================================== helpers
def _rounded_mask(radius: float):
    size = NSMakeSize(radius * 2 + 1, radius * 2 + 1)

    def draw(rect):
        NSColor.blackColor().set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, radius, radius).fill()
        return True
    img = NSImage.imageWithSize_flipped_drawingHandler_(size, False, draw)
    img.setCapInsets_(NSEdgeInsets(radius, radius, radius, radius))
    img.setResizingMode_(1)                 # stretch the middle
    return img


def _un_notify(title: str, text: str, ask: bool) -> bool:
    """A notification from the packaged app itself (UserNotifications)."""
    try:
        from UserNotifications import (UNMutableNotificationContent, UNNotificationRequest, UNNotificationSound,
                                       UNUserNotificationCenter)
        center = UNUserNotificationCenter.currentNotificationCenter()
        if ask:
            center.requestAuthorizationWithOptions_completionHandler_(4 | 2, lambda granted, err: None)
        content = UNMutableNotificationContent.alloc().init()
        content.setTitle_(title)
        content.setBody_(text)
        content.setSound_(UNNotificationSound.defaultSound())
        req = UNNotificationRequest.requestWithIdentifier_content_trigger_(str(uuid.uuid4()), content, None)
        center.addNotificationRequest_withCompletionHandler_(req, None)
        return True
    except Exception:  # noqa: BLE001
        log.debug("UserNotifications unavailable", exc_info=True)
        return False


def _setup_logging():
    os.makedirs(os.path.join(DATA, "logs"), exist_ok=True)
    h = logging.handlers.RotatingFileHandler(os.path.join(DATA, "logs", "app.log"), maxBytes=2_000_000, backupCount=2)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    if not FROZEN:
        root.addHandler(logging.StreamHandler(sys.stderr))


def run(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dev = "--dev" in argv or os.environ.get("SANDWICHER_DEV") == "1"
    os.makedirs(DATA, exist_ok=True)
    _setup_logging()
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    sw = SandwicherApp(dev=dev)
    app.setDelegate_(sw.delegate)
    from PyObjCTools import AppHelper
    AppHelper.runEventLoop(installInterrupt=not FROZEN)


if __name__ == "__main__":
    run()
