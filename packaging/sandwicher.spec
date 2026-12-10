# PyInstaller spec for Sandwicher.app -- build with packaging/build.sh
import os
import re

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
VERSION = re.search(r'VERSION = "([^"]+)"', open(os.path.join(ROOT, "sandwich_bot", "app", "controller.py")).read()).group(1)

a = Analysis(
    [os.path.join(SPECPATH, "sandwicher.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "sandwich_bot", "assets"), "sandwich_bot/assets"),
        (os.path.join(ROOT, "sandwich_bot", "app", "web"), "sandwich_bot/app/web"),
    ],
    hiddenimports=[
        "sandwich_bot.bot", "sandwich_bot.app.main", "sandwich_bot.rescue",
        "AppKit", "Foundation", "Quartz", "Vision", "WebKit", "ApplicationServices", "UserNotifications",
        "objc", "PyObjCTools.AppHelper", "anthropic",
    ],
    excludes=["tkinter", "_tkinter", "pytest", "pyflakes", "PyInstaller", "dmgbuild", "mss", "IPython",
              "matplotlib", "scipy", "pandas", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Sandwicher", console=False,
          argv_emulation=False, target_arch="arm64", codesign_identity=None, entitlements_file=None)
coll = COLLECT(exe, a.binaries, a.datas, name="Sandwicher", strip=False, upx=False)
app = BUNDLE(
    coll,
    name="Sandwicher.app",
    icon=os.path.join(ROOT, "build", "Sandwicher.icns"),
    bundle_identifier="app.sandwicher.Sandwicher",
    version=VERSION,
    info_plist={
        "CFBundleName": "Sandwicher",
        "CFBundleDisplayName": "Sandwicher",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "15.0",
        "LSApplicationCategoryType": "public.app-category.games",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "NSHumanReadableCopyright": "A fan-made helper for the Roblox game My Giant Sandwich.",
        "NSAppleEventsUsageDescription": "Sandwicher brings Roblox to the front while it plays.",
    },
)
