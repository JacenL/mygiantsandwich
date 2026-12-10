"""Roblox app control: running/focus checks and (re)joining servers."""
from __future__ import annotations

import logging
import re
import subprocess
import time
from urllib.parse import parse_qs, urlparse

import Quartz
from AppKit import NSRunningApplication

log = logging.getLogger("bot.roblox")


def is_running() -> bool:
    r = subprocess.run(["pgrep", "-x", "RobloxPlayer"], capture_output=True)
    return r.returncode == 0


ROBLOX_BUNDLE = "com.roblox.RobloxPlayer"

# NSWorkspace.frontmostApplication is NOT used: without a Cocoa run loop it keeps
# its first answer forever (measured live: it still said "Terminal" with Roblox
# in front). Fresh per-call queries below were checked both ways.


def frontmost_is_roblox() -> bool:
    """Is Roblox the active app right now?"""
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(ROBLOX_BUNDLE)
    return any(bool(a.isActive()) for a in apps or [])


def screen_locked() -> bool:
    """Is the Mac's screen locked (nothing can be seen or pressed until it is unlocked)?"""
    try:
        d = Quartz.CGSessionCopyCurrentDictionary()
        return bool(d and d.get("CGSSessionScreenIsLocked"))
    except Exception:  # noqa: BLE001
        return False


def activate() -> None:
    """Bring Roblox forward. LaunchServices does this without Apple Events, so
    no 'control Roblox' permission is needed (also from the packaged app)."""
    subprocess.run(["open", "-b", ROBLOX_BUNDLE], capture_output=True, timeout=10)


def _pid() -> int | None:
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(ROBLOX_BUNDLE)
    for a in apps or []:
        if not a.isTerminated():
            return int(a.processIdentifier())
    return None


def _main_window():
    """Roblox's main window as an Accessibility element, or None (Roblox not
    running, or no Accessibility permission)."""
    pid = _pid()
    if pid is None:
        return None
    try:
        import ApplicationServices as AS
    except ImportError:          # pragma: no cover -- part of requirements.txt
        return None
    app = AS.AXUIElementCreateApplication(pid)
    for attr in ("AXMainWindow", "AXFocusedWindow"):
        err, w = AS.AXUIElementCopyAttributeValue(app, attr, None)
        if err == 0 and w is not None:
            return w
    err, wins = AS.AXUIElementCopyAttributeValue(app, "AXWindows", None)
    return wins[0] if err == 0 and wins else None


def is_fullscreen() -> bool | None:
    """Is Roblox in macOS full screen? None when it cannot be told."""
    w = _main_window()
    if w is None:
        return None
    import ApplicationServices as AS
    err, fs = AS.AXUIElementCopyAttributeValue(w, "AXFullScreen", None)
    return bool(fs) if err == 0 else None


def ensure_fullscreen(wait_s: float = 4.0) -> bool:
    """Put Roblox in full screen if it is in a window (every screen position the
    bot uses is measured on the full-screen game). True if it was switched now."""
    w = _main_window()
    if w is None:
        return False
    import ApplicationServices as AS
    err, fs = AS.AXUIElementCopyAttributeValue(w, "AXFullScreen", None)
    if err != 0 or fs:
        return False
    log.warning("Roblox is in a window: switching it to full screen")
    if AS.AXUIElementSetAttributeValue(w, "AXFullScreen", True) != 0:
        log.warning("could not switch Roblox to full screen")
        return False
    end = time.time() + wait_s
    while time.time() < end:
        time.sleep(0.25)
        if is_fullscreen():
            time.sleep(1.0)      # the slide into its own Space
            return True
    return True


def window_info() -> dict:
    """For the app's checklist: is Roblox running, in front, in full screen?"""
    running = _pid() is not None
    return {"running": running, "front": running and frontmost_is_roblox(),
            "fullscreen": is_fullscreen() if running else None}


def front_app():
    """The app owning the top on-screen window, or None."""
    wins = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
    for w in wins or []:
        if w.get("kCGWindowLayer", 1) == 0 and w.get("kCGWindowOwnerPID"):
            return NSRunningApplication.runningApplicationWithProcessIdentifier_(int(w["kCGWindowOwnerPID"]))
    return None


_came_from = None   # the app in front before we first switched to Roblox


def focus(wait_visible: float = 6.0) -> bool:
    """Bring Roblox to the front and wait until its fullscreen space is really
    on screen (macOS slides between spaces; screenshots taken during the slide
    show the old space). Returns True once the game HUD is visible."""
    global _came_from
    if _came_from is None and not frontmost_is_roblox():
        app = front_app()
        if app is not None and str(app.bundleIdentifier() or "") != ROBLOX_BUNDLE:
            _came_from = app
    activate()
    from . import vision
    from .capture import snap
    t0 = time.time()
    end = t0 + wait_visible
    time.sleep(0.4)
    checked_fs = False
    nudged = False
    while time.time() < end:
        if not nudged and time.time() - t0 > 2.0 and not frontmost_is_roblox() and not screen_locked():
            nudged = True
            # the older way (an Apple Event; the packaged app asks once for permission)
            subprocess.run(["osascript", "-e", f'tell application id "{ROBLOX_BUNDLE}" to activate'],
                           capture_output=True, timeout=10)
        if frontmost_is_roblox():
            if not checked_fs:
                checked_fs = True
                if ensure_fullscreen():
                    end = max(end, time.time() + 3)
                    continue
            fr = snap()
            if vision.in_game(fr) or vision.disconnected(fr) or vision.loading_screen(fr):
                time.sleep(0.3)   # let the slide animation fully settle
                return True
        time.sleep(0.25)
    return False


def leave() -> None:
    """After a check: switch back to the app the user was in (no new windows)."""
    app = _came_from
    try:
        url = app.bundleURL() if app is not None and not app.isTerminated() else None
        if url is not None:
            subprocess.run(["open", "-a", str(url.path())], capture_output=True, timeout=10)
    except Exception as e:  # noqa: BLE001 -- a convenience only
        log.info("could not switch back: %s", e)


def quit_app() -> None:
    """Quit Roblox (a polite SIGTERM, then forced). No Apple Events: those would
    need a 'control Roblox' permission."""
    import os
    import signal
    pid = _pid()
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        end = time.time() + 5
        while time.time() < end and is_running():
            time.sleep(0.25)
    if is_running():
        subprocess.run(["pkill", "-x", "RobloxPlayer"], capture_output=True)
        time.sleep(2)


def share_code(link: str) -> str | None:
    """'https://www.roblox.com/share?code=abc&type=Server' -> 'abc'."""
    try:
        q = parse_qs(urlparse(link).query)
        code = (q.get("code") or [None])[0]
        return code if code and re.fullmatch(r"[0-9a-fA-F]{16,64}", code) else None
    except Exception:
        return None


def deep_link_private(link: str) -> str | None:
    code = share_code(link)
    return f"roblox://navigation/share_links?code={code}&type=Server" if code else None


def deep_link_public(place_id: int) -> str:
    return f"roblox://experiences/start?placeId={int(place_id)}"


def open_url(url: str) -> None:
    log.info("opening %s", url.split("code=")[0] + ("code=…" if "code=" in url else ""))
    subprocess.run(["open", url], capture_output=True, timeout=15)
