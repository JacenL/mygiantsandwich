# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A macOS bot for the Roblox game *My Giant Sandwich*. It keeps 15 machines cooking:
- 5 toasters take Toaster Strudel and 5 pans take Raspberry, all on the ground floor.
- 5 cutting boards take Kiwi, upstairs.

The bot only reads the screen (full-screen captures, Apple Vision OCR, colour/template matching). It acts by posting tagged keyboard and mouse CGEvents. Python 3.11 with pyobjc, in `.venv/`.

## Commands

```zsh
.venv/bin/python -m pytest -q                                   # all tests (~15-40 s)
.venv/bin/python -m pytest -q tests/test_rows.py -k glows       # one file / one test
.venv/bin/python -m pyflakes sandwich_bot tools tests           # lint (keep it clean)
./run.sh [--dry-run [--pulls N]] [--once] [--skip-scan] [--no-rescue] [--no-auto-pause] [-v]
.venv/bin/python -m sandwich_bot.panel                          # control panel (= "Sandwich Bot.command")
.venv/bin/python -m sandwich_bot.calibrate {test,input,home,camera,lever,align}
```

- **Test fixtures:** `tests/fixtures/` and `data/` are git-ignored.
  - `tools/extract_fixtures.py` cuts the frames from the recordings in `data/*.mov`.
  - Some fixtures (`hub_*`, `home_view_*`, `rasp_at_toaster_insert`) were saved from live debug frames and exist only locally.
  - Tests whose fixture is missing skip; they do not fail.
- **Settings:**
  - Any key of `config.DEFAULTS` can be overridden in a `config.json` at the repo root.
  - `.env` (chmod 600, git-ignored) holds `ANTHROPIC_API_KEY` and `ROBLOX_SERVER_LINK`.

## Running anything live

- **Permissions:** macOS Accessibility, Screen Recording and Input Monitoring are granted to Terminal. The Claude Code host process does not have them.
  - Live code therefore runs as a child of the control panel (or `tools/runner.py`), inside one minimised Terminal window.
- **Driving it with job files:** write one line to `debug/jobs/<name>.job`:
  - `bot [flags]`
  - `check <calibrate-cmd>`
  - `probe <tools-script> [args]`. Args must be plain words (`jobs.WORD`); larger inputs go in a file the probe reads.
  - `stop` (acts like Control-C).
- **Results:** output is teed to `debug/out_<bot|name|probe>.txt`, and `debug/done_<…>` is touched at the end.
- **One job at a time.** While a job runs, only `stop` is accepted.
- **Is a runner open?** Check `debug/runner.pid` plus `pgrep -f "sandwich_bot.panel|tools/runner.py"`. If none is open, run `open "Sandwich Bot.command"`.
- **Ask the user before any live run** while they are at the computer. The bot takes over the keyboard and mouse, and any real input auto-pauses it.
  - Never ask the user to type commands.
  - Never start the full automation unless they say so.
- **Writing probe scripts:**
  - Call `roblox.focus()` before capturing and `roblox.leave()` at the end.
  - Never `open -a Terminal`.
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
- **Git-ignored runtime files:** `debug/`, `logs/bot.log`, `state.json` (machine timers, stats and learned values), `panel.json` (the hotkey).

## Architecture

- **`bot.py` – the main loop.** `Bot.step` decides what to do next:
  - Startup: camera reset, row scans, top scan.
  - Starts loaded-but-unstarted machines, then re-reads uncertain rows.
  - Holding food: wait for its machine (trash it only if another machine frees much sooner).
  - Otherwise `trip()`: roll → buy → deliver.
  - When every machine is busy: learn a missing route, then pre-fetch the food whose machine frees first.
  - Recovery escalates: Reconnect → rejoin the private server (falls back to a public one) → optional Claude vision rescue (`rescue.py`, $1/day cap; usually run with `--no-rescue`).
- **`game.py` (`Game`) – every in-game action.** Each action re-reads the screen.
  - Home and the standard camera.
  - Roll, buy, collect, trash.
  - Rows and routes.
  - Delivery: along a route, or by sight with the `servo` that steers on glowing machines.
  - `activate`: clicking the pulsing start part.
  - Scans and recovery.
- **`scheduler.py` – one slot per machine** holding `ready_at` (None = unknown), persisted to `state.json`.
  - Toaster and pan slots are positional: slot k is the k-th machine left to right as seen from its hub. They are updated with `set_machine`.
  - Board slots are still anonymous (`observe`/`started`/`own`).
  - `learned` stores routes, drag gains, `cam_dir` and the food being held.
- **`layout.py` – all live-measured geometry** for the standard camera view: hub routes, row-view drags, expected screen x positions and heights, tolerances.
- **Perception:**
  - `vision.py`: prompts (E-key template), lever labels, machine screens (`classify_sign`/`machine_signs`/`assign_row`), glow, pulsing parts, dialogs.
  - `ocr.py`: Apple Vision.
  - `textmatch.py`: pure parsing (labels, timers, money, prompt classification).
  - `capture.py`: full-screen `Frame` with cached OCR.
- **Input:**
  - `inputs.py` sends tagged events and enforces safety. `InputMonitor` pauses on any untagged (real) input and handles ⌃⌥P (pause/resume) and ⌃⌥Q (quit).
  - `roblox.py` handles focus, leave and rejoin.
  - Use `frontmost_is_roblox()`. `NSWorkspace.frontmostApplication` goes stale in long-running processes.
- **Control:** `panel.py` (Tk window, Start/Pause/Stop, global start/stop hotkey) and `tools/runner.py` share `jobs.py`.

### Standard camera, rows and routes

Everything position-based assumes the *standard view*, restored by `Game.normalize_camera` (at startup, after a pause, and when `view_off` notices a change):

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

## Safety invariants (enforced in code, tested in `tests/test_safety.py` and `tests/test_rows.py`)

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

## Game facts measured live (not obvious from the code)

- **Lever labels:** a new label is readable about 0.6 s after the key is released for common foods, and up to about 3 s for rare/Secret ones.
- **Machine timers:**
  - Cook times: strudel 90 min, raspberry 120, kiwi 105.
  - OCR drops colons ("11733" = 1:17:33); `classify_sign` accepts that form on machine screens only.
- **Start parts:** a loaded machine's start part pulses green about every 1.2 s (toaster: bar on top; pan: knob in front; board: knife).
- **Pans:** low enough to walk onto. A walk can overshoot one, so `activate` steps back when the part is not in view.
- **Idle kick:** after 20 minutes idle (error 278) the bot clicks Reconnect.
- **Rejoin:** the private-server deep link moves the running client to that server.

## User preferences

- **Priorities:** robustness first, then efficiency: fill machines fast, move at full speed, and avoid needless screenshots or processing.
- **All machines busy:** fetch the food whose machine frees first.
- **Trashing** wrong or stranded food is fine.
- **Collecting money:** only when the balance is below 1 Qa.
