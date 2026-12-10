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
    subprocess.run(["osascript", "-e", 'tell application "Roblox" to activate'],
                   capture_output=True, timeout=10)
    from . import vision
    from .capture import snap
    end = time.time() + wait_visible
    time.sleep(0.4)
    while time.time() < end:
        if frontmost_is_roblox():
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
    subprocess.run(["osascript", "-e", 'tell application "Roblox" to quit'], capture_output=True, timeout=10)
    time.sleep(3)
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
