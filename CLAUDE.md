# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

**Sandwicher**: a macOS app plus bot for the Roblox game *My Giant Sandwich*. It keeps 15 machines cooking:
- 5 toasters take Toaster Strudel and 5 pans take Raspberry, all on the ground floor.
- 5 cutting boards take Kiwi, upstairs.

The bot only reads the screen (full-screen captures, Apple Vision OCR, colour/template matching). It acts by posting tagged keyboard and mouse CGEvents.

The app (`sandwich_bot/app/`) is a native window and an in-game overlay, both WKWebView pages. It runs the bot as a child process.

Python 3.11 with pyobjc, in `.venv/`. The release is the PyInstaller-built `Sandwicher.app` in a DMG on GitHub Releases.

## Commands

```zsh
.venv/bin/python -m pytest -q                                   # all tests (~16 s)
.venv/bin/python -m pytest -q tests/test_rows.py -k glows       # one file / one test
.venv/bin/python -m pyflakes sandwich_bot tools tests packaging # lint (keep it clean)
.venv/bin/python -m sandwich_bot.app [--dev]                    # the app from source (= "Sandwich Bot.command")
./run.sh [--dry-run [--pulls N]] [--once] [--skip-scan] [--no-rescue] [--no-auto-pause] [-v]   # bot alone
.venv/bin/python -m sandwich_bot.calibrate {test,input,home,camera,lever,align}
packaging/build.sh                                              # build/dist/Sandwicher.app + build/Sandwicher-<v>.dmg
```

- **Version:** `VERSION` in `sandwich_bot/app/controller.py`; the spec and build script read it.
- **Build tools:** `requirements-build.txt` (PyInstaller, dmgbuild). The bundle is arm64 only. The opencv wheel targets macOS 15, hence `LSMinimumSystemVersion` 15.0.
- **Test fixtures:** `tests/fixtures/` and `data/` are git-ignored.
  - `tools/extract_fixtures.py` cuts the frames from the recordings in `data/*.mov`.
  - Some fixtures (`hub_*`, `home_view_*`, `rasp_at_toaster_insert`) were saved from live debug frames and exist only locally.
  - Tests whose fixture is missing skip; they do not fail.
- **Settings:**
  - Any key of `config.DEFAULTS` can be overridden in `config.json` in the data folder.
  - The app's own settings (hotkeys, overlay, server link, API key, ...) are in `settings.json` there; see `sandwich_bot/settings.py`.
  - `.env` (`ANTHROPIC_API_KEY`, `ROBLOX_SERVER_LINK`) still works for the CLI.

## Data folder

`config.DATA` holds `state.json`, `settings.json`, `logs/` and `debug/`:
- `$SANDWICHER_HOME` if set;
- otherwise `~/Library/Application Support/Sandwicher` in the packaged app;
- otherwise the repo root (running from source).

`config.ROOT` is only for code and assets.

## Running anything live

- **Permissions:**
  - The Claude Code host (VS Code) has Screen Recording, Accessibility and Input Monitoring (verified 2026-12-10), so live code can run directly from Bash.
  - `tools/runner.py` (job files in `debug/jobs/`: `bot ...`, `check <name>`, `probe <tool> [args]`, `stop`) still works inside a Terminal window.
  - The packaged app has its own permissions, keyed to its ad-hoc signature, so every rebuild needs them granted again.
  - Running `build/dist/Sandwicher.app/Contents/MacOS/Sandwicher` directly from a shell uses the shell's permissions instead.
- **Driving the app (`--dev`, or `SANDWICHER_DEV=1`):** it reads one-line commands from `<data>/debug/jobs/app*.job`:
  - `start [normal|once|dry]`, `toggle`, `pause`, `resume`, `stop`
  - `page <name>`, `overlay show|hide`
  - `snapshot main|overlay`: a PNG of the app's own web view in `<data>/debug/snap_*.png`, never a screen capture
  - `js [@overlay ]<code>`, `quit`

  Use a scratch `SANDWICHER_HOME` for UI tests.
- **Snapshots while the screen is off:** WebKit pauses animations whenever the screen is locked or the window is hidden, so fade-ins stay at opacity 0. Add the `no-motion` class first: `js document.documentElement.classList.add("no-motion")`.
- **Ask the user before any live run** while they are at the computer. The bot takes over the keyboard and mouse, and any real input auto-pauses it.
  - Never ask the user to type commands.
  - Never start the full automation unless they say so.
- **Screen locked or display asleep:**
  - Roblox cannot be brought to the front, so live tests must wait.
  - The bot itself waits for the unlock (`Bot._wait_unlocked`) and never "recovers", which would quit and rejoin Roblox.
  - Check with `roblox.screen_locked()`.
- **Writing probe scripts:**
  - Call `roblox.focus()` before capturing and `roblox.leave()` at the end.
  - Capture through `Game.snap()`, which flags whether Roblox was in front.
- **Ending a bot:** a stuck orphan bot (PPID 1) must be killed with `kill -9`. A normal stop saves `state.json` and would overwrite newer state with stale data.

## Privacy and repo rules

- **No desktop screenshots, ever.** They can capture private content from other apps.
  - Save only frames that pass `Game.is_roblox(frame)` (Roblox in front and its top bar on screen), as `Game.save_debug` does.
  - Debug images are pruned to the newest 40; keep screenshots temporary.
- **The GitHub repo is public.**
  - Commit only with the GitHub no-reply address that is set as the repo-local `user.email`.
  - Keep personal names out of code and tests, including the player name shown on the sandwich flag.
  - Commit or push only when asked.
- **Never sign a release with the keychain's "Apple Development" identity:** its name contains the user's private email. Releases are ad-hoc signed (`codesign -s -`).
- **Git-ignored runtime files:**
  - `debug/`, `logs/`, `state.json` (machine timers, stats and learned values);
  - `settings.json` (may hold an API key; written with mode 600);
  - `build/`.

## Architecture

- **`bot.py` – the main loop.** `Bot.step` decides what to do next:
  - Startup: camera reset, row scans, top scan.
  - Starts loaded-but-unstarted machines, then re-reads uncertain rows.
  - Holding food: wait for its machine (trash it only if another machine frees much sooner).
  - Otherwise `trip()`: roll → buy → deliver.
  - When every machine is busy: learn a missing route, then pre-fetch the food whose machine frees first.
  - Recovery escalates: Reconnect → rejoin the private server (falls back to a public one) → optional Claude vision rescue (`rescue.py`, $1/day cap, off unless switched on in the app).
  - `--app`: run by the app. Its settings apply, the status pipe is on, hotkeys belong to the app, and stdin takes `p` / `r` / `q` / `s`.
- **`game.py` (`Game`) – every in-game action.** Each action re-reads the screen.
  - Home and the standard camera.
  - Roll, buy, collect, trash.
  - Rows and routes.
  - Delivery: along a route, or by sight with the `servo` that steers on glowing machines.
  - `activate`: clicking the pulsing start part.
  - Scans and recovery.
  - It reports activity and events through `status`.
- **`scheduler.py` – one slot per machine** holding `ready_at` (None = unknown), persisted to `state.json`.
  - Toaster and pan slots are positional: slot k is the k-th machine left to right as seen from its hub. They are updated with `set_machine`.
  - Board slots are anonymous (`observe`/`started`/`own`).
  - `learned` stores routes, drag gains, `cam_dir` and the food being held.
  - `on_save` sends a status snapshot.
- **`status.py` – live status for the app.** JSON lines on the pipe named by `SANDWICHER_STATUS_FD`:
  - snapshots: state, activity, target, `wait_until`, slots, pending, routes, stats, holding, balance;
  - events: `delivered`, `rolled`, `started`, `collected`, `trashed`, `recover`, `rejoin`, `notify`, `error`.

  Without the variable it is a no-op. `notify()` goes through it when the app runs the bot.
- **`settings.py` / `keys.py` – pure Python, shared by the app and the bot.**
  - `settings.json` is always validated (`clean`).
  - `keys.py` covers hotkey combos, key names and browser `KeyboardEvent.code` → macOS key code.
- **`layout.py` – all live-measured geometry** for the standard camera view: hub routes, row-view drags, expected screen x positions and heights, tolerances.
- **Perception:**
  - `vision.py`: prompts (E-key template), lever labels, machine screens (`classify_sign`/`machine_signs`/`assign_row`), glow, pulsing parts, dialogs.
  - `ocr.py`: Apple Vision.
  - `textmatch.py`: pure parsing (labels, timers, money, prompt classification).
  - `capture.py`: full-screen `Frame` with cached OCR.
- **Input:**
  - `inputs.py` sends tagged events and enforces safety.
  - `InputMonitor` pauses on any untagged (real) input. In CLI runs it also handles ⌃⌥P / ⌃⌥Q; under the app it ignores the app's hotkey combos.
- **`roblox.py`:**
  - Focus: `open -b`, so no Apple Events and no "control Roblox" permission.
  - Full screen through Accessibility (`ensure_fullscreen` sets `AXFullScreen`).
  - Also: leave, rejoin, quit (SIGTERM), `screen_locked`.
  - Use `frontmost_is_roblox()`. `NSWorkspace.frontmostApplication` goes stale in long-running processes.
- **`app/` – the Sandwicher app:**
  - `main.py`: AppKit glue. Windows, menus, the WKWebView bridge (`window.webkit.messageHandlers.sw`, JSON strings), the overlay panel, a 10 Hz tick, `--dev` job files.
  - `controller.py`: all logic, no windows, unit-tested. Phases `idle` / `countdown` / `starting` / `running` / `paused` / `stopping`; restarts after a crash; settings; hotkeys.
  - `botproc.py`: the child process.
  - `hotkeys.py`: a listen-only event tap for hotkeys and the user's real pointer.
  - `perms.py`: the three permissions.
  - `web/`: the pages (`index.html` with the user guide and setup flow, `overlay.html`, shared `common.js`).
- **Packaging (`packaging/`):**
  - `sandwicher.py`: entry point; `--bot` runs the bot, `--selftest` checks the bundle.
  - `sandwicher.spec`: PyInstaller.
  - `make_art.py`: renders `icon.png`, the `.icns` and the DMG background from the logo in `common.js`.
  - `dmg_settings.py` (dmgbuild) and `build.sh`.
- **Developer tools:** `tools/runner.py` + `jobs.py` (job files); the `tools/probe_*.py` scripts.

### Standard camera, rows and routes

Everything position-based assumes Roblox in full screen and the *standard view*, restored by `Game.normalize_camera` (at startup, after a pause, and when `view_off` notices a change):

1. **Zoom:** hold I; the game stops at a fixed distance.
2. **Tilt:** right-drag until the Collect label sits at `layout.COLLECT_Y` at Home.
3. **Yaw:** square on the plate. Arrow keys get it coarse (one tap is 2–4°); small horizontal right-drags then get it under a degree (`fine_yaw`; the gain is learned as `yaw_pts_per_x`).

Yaw tracking (`Game._yaw_drag`):
- It holds the drag points turned since the camera was last squared precisely.
- Home undoes them, since drags add up exactly.
- Any arrow-key turn sets it to None, which forces a full re-square.
- Held food floats over the character and hides the plate and the middle of the view. With food in hand the tracked yaw is trusted; with no precise yaw, rows are not read and delivery is by sight.

Rows:
- `to_hub` walks from the lever to a fixed spot beside the sandwich (`layout.HUB_ROUTE`).
- `read_row` matches the screens it sees to machines by expected x (max shift 0.04) and text height. On the toaster row it drops pan 1's screen using the grey-toaster-body test.

Routes:
- `learn_a_route` runs when idle, empty-handed, at a running machine. From the hub it centres that machine's screen with drags, then walks with W until its prompt shows and its screen is the nearest straight ahead.
- Stored as `{turn_pts, walk}`.
- `deliver_to` replays a route, then checks for an "Insert" prompt, the glow, and that the nearest screen is straight ahead. If any check fails, `_route_failed` drops the route, delivers by sight, and queues a row re-read.

Boards still use the older approach: a 360° `scan_top` plus sight delivery.

## Safety invariants (enforced in code, tested in `tests/test_safety.py`, `tests/test_rows.py`, `tests/test_app.py`)

- **The E key:**
  - Pressed only on exactly "Pull Lever", "Buy Food" (the correct food, and only when not holding food) or "Insert".
  - "Insert" only where the machine glows: Roblox shows "Insert" at every empty machine while you hold any food.
  - Never on "Finish Food" (opens a Robux purchase) or "Sandwich Info".
- **Keys:** never Enter, Return, Space or Escape, and never any modifier.
- **Clicks:**
  - Never inside `screen.no_click` (paid buttons, the Roblox menu, Trash outside `trash()`).
  - Never on a prompt panel (`Game.click_world`); Roblox prompt panels are clickable.
  - A purchase window is closed only via its image-matched X; if that fails, all input stops.
- **Frames:** a capture taken while another app or a system alert was in front (`frame.roblox` False), or without Roblox's top bar, is never acted on or saved.
- **Drags:** right-drags start in open 3D view. Over the chat window (top left) or a prompt panel, Roblox ignores them.
- **The overlay must stay invisible to the bot and out of its way:**
  - `sharingType` none, so captures skip it.
  - It can never become key.
  - It ignores mouse events unless the last pointer move was the user's (untagged) and inside it.
  - Its default spot is over the paid-buttons column, a no-click zone.

## Game and macOS facts measured live (not obvious from the code)

- **Lever labels:** a new label is readable about 0.6 s after the key is released for common foods, and up to about 3 s for rare/Secret ones.
- **Machine timers:**
  - Cook times: strudel 90 min, raspberry 120, kiwi 105.
  - OCR drops colons ("11733" = 1:17:33); `classify_sign` accepts that form on machine screens only.
- **Start parts:** a loaded machine's start part pulses green about every 1.2 s (toaster: bar on top; pan: knob in front; board: knife).
- **Pans:** low enough to walk onto. A walk can overshoot one, so `activate` steps back when the part is not in view.
- **Idle kick:** after 20 minutes idle (error 278) the bot clicks Reconnect.
- **Rejoin:** the private-server deep link moves the running client to that server.
- **Full screen on this Mac:** the window is 1512×949 at y 33, below the notch. Captures are still the full 1512×982 screen.
  - Accessibility can read and set `AXFullScreen` only while Roblox's Space is the current one. Roblox reports no `AXWindows`; use `AXMainWindow` / `AXFocusedWindow`.
- **Overlay over full-screen apps:** a nonactivating `NSPanel` (status level, join-all-spaces + full-screen-auxiliary) shows above full-screen Roblox, even from a regular (Dock) app. With `sharingType` none it is absent from `CGWindowListCreateImage`.
- **Hotkeys:** Carbon `RegisterEventHotKey` did not fire for synthetic keys in tests, so the app uses a listen-only CGEventTap. The hotkey keystroke also reaches Roblox (harmless).

## User preferences

- **Priorities:** robustness first, then efficiency: fill machines fast, move at full speed, and avoid needless screenshots or processing.
- **All machines busy:** fetch the food whose machine frees first.
- **Trashing** wrong or stranded food is fine.
- **Collecting money:** only when the balance is below 1 Qa (the app's default).
