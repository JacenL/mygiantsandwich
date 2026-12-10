"""The three macOS permissions the bot needs, for this app.

* Screen Recording -- to see the game (screenshots stay in memory)
* Accessibility    -- to press keys and click in Roblox
* Input Monitoring -- to notice your own keyboard/trackpad (auto-pause) and hotkeys
"""
from __future__ import annotations

import subprocess

import Quartz

PANES = {
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "input": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
}


def _ax_trusted(prompt: bool = False) -> bool:
    try:
        import ApplicationServices as AS
        if prompt:
            return bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
        return bool(AS.AXIsProcessTrusted())
    except Exception:  # noqa: BLE001
        return bool(Quartz.CGPreflightPostEventAccess())


def status() -> dict[str, bool]:
    return {
        "screen": bool(Quartz.CGPreflightScreenCaptureAccess()),
        "accessibility": _ax_trusted() or bool(Quartz.CGPreflightPostEventAccess()),
        "input": bool(Quartz.CGPreflightListenEventAccess()),
    }


def request(which: str) -> None:
    """Ask macOS (adds the app to the list in System Settings, shows its prompt),
    then open the matching settings page."""
    if which == "screen":
        Quartz.CGRequestScreenCaptureAccess()
    elif which == "accessibility":
        _ax_trusted(prompt=True)
        Quartz.CGRequestPostEventAccess()
    elif which == "input":
        Quartz.CGRequestListenEventAccess()
    open_pane(which)


def open_pane(which: str) -> None:
    url = PANES.get(which)
    if url:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
