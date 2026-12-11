#!/bin/zsh
# Build Sandwicher.app and its installer disk image:
#   packaging/build.sh            -> build/dist/Sandwicher.app, build/Sandwicher-<version>.dmg
# Ad-hoc signed only (no Apple developer certificate): macOS asks users to
# "Open Anyway" the first time.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=./.venv/bin/python
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' sandwich_bot/app/controller.py)
echo "== Sandwicher $VERSION"
# the icon and installer art: rendered again only when the logo or the renderer changed
if [[ ! -f build/Sandwicher.icns || ! -f packaging/icon.png || ! -f packaging/dmg_background.png \
      || packaging/make_art.py -nt build/Sandwicher.icns || sandwich_bot/app/web/common.js -nt build/Sandwicher.icns ]]; then
  $PY packaging/make_art.py
else
  echo "art up to date"
fi
rm -rf build/dist build/work
$PY -m PyInstaller --noconfirm --clean --log-level WARN --distpath build/dist --workpath build/work packaging/sandwicher.spec
APP=build/dist/Sandwicher.app
xattr -cr "$APP"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"
"$APP/Contents/MacOS/Sandwicher" --selftest
DMG="build/Sandwicher-$VERSION.dmg"
rm -f "$DMG"
$PY -m dmgbuild -s packaging/dmg_settings.py -D app="$APP" -D here="$PWD/packaging" -D icon="$PWD/build/Sandwicher.icns" "Sandwicher" "$DMG"
echo "== built $APP and $DMG ($(du -h "$DMG" | cut -f1))"
