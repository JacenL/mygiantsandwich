"""Render Sandwicher's app icon and the installer (DMG) background from the app's
own logo (sandwich_bot/app/web/common.js), using an offscreen web view.

    .venv/bin/python packaging/make_art.py

Writes packaging/icon.png (1024 px), packaging/dmg_background.png (+ @2x) and
build/Sandwicher.icns.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time

from AppKit import NSApplication, NSBackingStoreBuffered, NSBitmapImageRep, NSWindow
from Foundation import NSURL, NSDate, NSMakeRect, NSRunLoop
from WebKit import WKSnapshotConfiguration, WKWebView, WKWebViewConfiguration

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")


def logo_svg() -> str:
    src = open(os.path.join(ROOT, "sandwich_bot", "app", "web", "common.js")).read()
    m = re.search(r"SW\.LOGO = `(.*?)`;", src, re.S)
    return m.group(1)


ICON_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:transparent;width:512px;height:512px;overflow:hidden}
.plate{position:absolute;left:50px;top:50px;width:412px;height:412px;border-radius:92px;
  background:radial-gradient(130% 100% at 28% 12%,#6a4a86 0%,#33233f 42%,#170f20 100%);
  box-shadow:0 12px 22px rgba(0,0,0,.32),inset 0 2px 0 rgba(255,255,255,.16),inset 0 -14px 34px rgba(0,0,0,.4)}
.glow{position:absolute;left:96px;top:170px;width:320px;height:240px;border-radius:50%;
  background:radial-gradient(closest-side,rgba(255,176,72,.42),rgba(255,176,72,0))}
.logo{position:absolute;left:96px;top:92px;width:320px;height:320px;filter:drop-shadow(0 14px 16px rgba(0,0,0,.45))}
.logo svg{width:320px;height:320px}
.shine{position:absolute;left:50px;top:50px;width:412px;height:206px;border-radius:92px 92px 0 0;
  background:linear-gradient(180deg,rgba(255,255,255,.10),rgba(255,255,255,0))}
</style></head><body><div class="plate"></div><div class="glow"></div><div class="shine"></div>
<div class="logo">LOGO</div></body></html>"""

DMG_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;width:600px;height:400px;overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,sans-serif}
body{background:radial-gradient(120% 90% at 50% 0%,#fffaf2 0%,#fdebd5 60%,#f8dcc0 100%)}
.top{position:absolute;top:26px;left:0;right:0;display:flex;align-items:center;justify-content:center;gap:10px}
.top svg{width:34px;height:34px}
.top b{font-size:22px;letter-spacing:-.02em;color:#2b1d14}
.arrow{position:absolute;left:236px;top:168px;width:128px;height:44px}
.hint{position:absolute;top:286px;left:0;right:0;text-align:center;font-size:14px;font-weight:600;color:#5a3c28}
.note{position:absolute;bottom:20px;left:40px;right:40px;text-align:center;font-size:11px;line-height:1.45;color:#8a6a55}
</style></head><body>
<div class="top">LOGO<b>Sandwicher</b></div>
<svg class="arrow" viewBox="0 0 128 44">
<path d="M6 22h100" stroke="#ff9a45" stroke-width="6" stroke-linecap="round" stroke-dasharray="0.1 13"/>
<path d="M98 8l18 14-18 14" fill="none" stroke="#ff6a45" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></svg>
<div class="hint">Drag Sandwicher into Applications</div>
<div class="note">First time you open it: if macOS says it can't verify the app, go to<br>
System Settings → Privacy &amp; Security and click <b>Open Anyway</b>.</div>
</body></html>"""


def render(html: str, w: int, h: int, out: str, scale_px: int):
    """Render ``html`` at w x h points; save a PNG ``scale_px`` pixels wide."""
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(-4000, -4000, w, h), 0,
                                                                         NSBackingStoreBuffered, False)
    web = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, w, h), WKWebViewConfiguration.alloc().init())
    web.setValue_forKey_(False, "drawsBackground")
    win.contentView().addSubview_(web)
    win.orderFrontRegardless()
    web.loadHTMLString_baseURL_(html, NSURL.fileURLWithPath_(HERE))
    end = time.time() + 2.5
    while time.time() < end:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
    done = {}
    cfg = WKSnapshotConfiguration.alloc().init()
    cfg.setSnapshotWidth_(scale_px / (win.backingScaleFactor() or 2.0))

    def got(image, error):
        done["img"], done["err"] = image, error
    web.takeSnapshotWithConfiguration_completionHandler_(cfg, got)
    end = time.time() + 10
    while "img" not in done and time.time() < end:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
    if done.get("img") is None:
        sys.exit(f"snapshot failed: {done.get('err')}")
    rep = NSBitmapImageRep.imageRepWithData_(done["img"].TIFFRepresentation())
    rep.representationUsingType_properties_(4, {}).writeToFile_atomically_(out, True)
    win.orderOut_(None)
    print("wrote", out, rep.pixelsWide(), "x", rep.pixelsHigh())


def icns(png: str, out: str):
    iconset = os.path.join(BUILD, "Sandwicher.iconset")
    shutil.rmtree(iconset, ignore_errors=True)
    os.makedirs(iconset)
    for size in (16, 32, 128, 256, 512):
        for mult in (1, 2):
            px = size * mult
            name = f"icon_{size}x{size}{'@2x' if mult == 2 else ''}.png"
            subprocess.run(["sips", "-z", str(px), str(px), png, "--out", os.path.join(iconset, name)],
                           check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", out], check=True)
    print("wrote", out)


def main():
    os.makedirs(BUILD, exist_ok=True)
    NSApplication.sharedApplication().setActivationPolicy_(2)      # no Dock icon while rendering
    logo = logo_svg()
    icon = os.path.join(HERE, "icon.png")
    render(ICON_HTML.replace("LOGO", logo), 512, 512, icon, 1024)
    render(DMG_HTML.replace("LOGO", logo), 600, 400, os.path.join(HERE, "dmg_background.png"), 600)
    render(DMG_HTML.replace("LOGO", logo), 600, 400, os.path.join(HERE, "dmg_background@2x.png"), 1200)
    icns(icon, os.path.join(BUILD, "Sandwicher.icns"))


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)          # done: skip tearing down the web views (never wait on them)
