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
.venv/bin/python -m pytest -q                                   # all tests (~30 s; tests/test_soak.py checks memory stays flat)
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
  - Startup: camera reset, then each row read from its hub (toasters, pans, boards).
  - Starts loaded-but-unstarted machines, then re-reads uncertain rows.
  - Holding food: wait for its machine. Trash it only when another machine frees within `trash_lookahead_s` and its own over `switch_margin_s` later. Failed looks alone never trash (live, that trashed food a minute before its machine freed, then bought it again).
    - After a failed look (`NoFreeMachine` → `_no_free_machine`) nothing is tried before `held_retry_at`: 1, 5, 10, then 15 min.
    - Food trashed after failed looks is not fetched again for 10 min (20, 40, 60 in a row: `not_before`).
  - Otherwise `trip()`: roll → buy → deliver.
  - When every machine is busy: learn a missing route, then pre-fetch the food whose machine frees first.
  - `_confirm` reads a row again before acting on its timers (at most once per 2 min per row): before that pre-fetch (unless read within `confirm_fresh_s`), and before trashing food for that row (unless read within 60 s).
  - Recovery escalates: Reconnect → rejoin the private server (falls back to a public one) → optional Claude vision rescue (`rescue.py`, $1/day cap, off unless switched on in the app).
  - `--app`: run by the app. Its settings apply, the status pipe is on, hotkeys belong to the app, and stdin takes `p` / `r` / `q` / `s`.
  - **Never a runaway loop.** These guards exist because each was seen live:
    - `RunawayGuard`: 20 steps within a minute is a loop. Slow down 15/30/45/60 s, then stop.
    - 15 failed recoveries in a row: stop.
    - Roblox not coming to the front 10 times in a row: one recovery.
    - A roll with no readable label for 20 pulls: one camera reset, then `NeedRecovery`.
    - The lever label-confirm wait is capped at 8 s. Rejoins are capped at 4 an hour.
    - `_watch_memory`: stop above `memory_limit_mb` (1500).
    - A system dialog over the game (`roblox.blocking_dialog`, e.g. macOS re-confirming screen recording) raises `ScreenBlocked`. The bot waits; it never answers the dialog, recovers or rejoins under it.
      While it waits, `InputMonitor.waiting_on_dialog` has the dialog's frame: pointer moves and clicks on the dialog do not auto-pause (the notification promises it carries on by itself; live, the click on Allow paused it). Keys and clicks elsewhere still pause. After a wait (or an unlock) Roblox is brought forward only if not paused.
  - **Exit codes:** 0 done/stopped, 2 setup (permissions), 3 memory, 4 stuck (`_stop_stuck`, with a notification).
  - Every step runs in an `objc.autorelease_pool()`.
- **`game.py` (`Game`) – every in-game action.** Each action re-reads the screen.
  - Home and the standard camera.
  - Roll, buy, collect, trash.
  - Rows and routes.
  - Delivery: along a route, or by sight with the `servo` that steers on glowing machines. Before the servo gives up it takes one look at rest (`_servo_last_look`): a prompt shows only a moment after the character stops, and live it gave up beside an empty board whose Insert prompt showed in the next frame.
  - `deliver()` logs a `delivery timing` line: the seconds each phase took (home, hub or up, turn, walk, look, insert, sign, face, part, click, confirm).
  - Home is skipped when nothing moved the character since the last one (`_still_home`: no movement key or click since) and the tracked yaw is exact. With the plate hidden (food on the pedestal), Home squares the camera on the lever prompt's x instead (`_plate_from_prompt`, `learned["prompt_x_square"]`).
  - `activate`: clicking the pulsing start part.
  - Scans and recovery.
  - It reports activity and events through `status`.
- **`scheduler.py` – one slot per machine** holding `ready_at` (None = unknown), persisted to `state.json`.
  - Slots are positional: slot k is the k-th machine left to right as seen from its hub (toasters and pans from beside the sandwich, boards from where the upstairs floor button lands). They are updated with `set_machine`.
  - With `board_routes` off (config), board slots are anonymous instead (`observe`/`started`). Either way `own` holds the ready times of boards started here, which board reads take as priors (the knife, below). Switching boards to positional clears their slots once (`learned["boards_positional"]`).
  - `learned` stores routes, drag gains, `cam_dir` and the food being held.
  - `on_save` sends a status snapshot.
- **`status.py` – live status for the app.** JSON lines on the pipe named by `SANDWICHER_STATUS_FD`:
  - snapshots: state, activity, target, `wait_until`, slots, pending, routes, stats, holding, balance;
  - events: `delivered`, `rolled`, `started`, `collected`, `trashed`, `recover`, `rejoin`, `notify`, `error`.

  Without the variable it is a no-op. `notify()` goes through it when the app runs the bot.
- **`sysmon.py` – memory readings by direct calls only:** `proc_pid_rusage` for one pid, `sysctl` for the Mac. Never the process table.
- **`settings.py` / `keys.py` – pure Python, shared by the app and the bot.**
  - `settings.json` is always validated (`clean`).
  - `keys.py` covers hotkey combos, key names and browser `KeyboardEvent.code` → macOS key code.
- **`layout.py` – all live-measured geometry** for the standard camera view: hub routes, row-view drags, the upstairs board views (`BOARD_VIEWS`), expected screen x positions and heights, tolerances.
- **Perception:**
  - `vision.py`: prompts (E-key template), lever labels, machine screens (`classify_sign`/`machine_signs`/`assign_row`), board progress bars (`board_fill`), glow, pulsing parts, dialogs.
  - `ocr.py`: Apple Vision.
  - `textmatch.py`: pure parsing (labels, timers, money, prompt classification).
  - `capture.py`: full-screen `Frame` with cached OCR.
- **Input:**
  - `inputs.py` sends tagged events and enforces safety. Every wait is `precise_sleep` (see "Timer coalescing" below).
  - `InputMonitor` pauses on any untagged (real) input. In CLI runs it also handles ⌃⌥P / ⌃⌥Q; under the app it ignores the app's hotkey combos.
- **`roblox.py`:**
  - Focus: `open -b`, so no Apple Events and no "control Roblox" permission.
  - Full screen through Accessibility (`ensure_fullscreen` sets `AXFullScreen`).
  - Also: leave, rejoin, quit (SIGTERM), `screen_locked`.
  - Use `frontmost_is_roblox()`. `NSWorkspace.frontmostApplication` goes stale in long-running processes.
- **`app/` – the Sandwicher app:**
  - `main.py`: AppKit glue. Windows, menus, the WKWebView bridge (`window.webkit.messageHandlers.sw`, JSON strings), the overlay panel, a 10 Hz tick, `--dev` job files.
  - `controller.py`: all logic, no windows, unit-tested. Phases `idle` / `countdown` / `starting` / `running` / `paused` / `stopping`; settings; hotkeys.
    - Restart policy, never a loop:
      - none after a user stop, code 0, 2 (setup) or 4 (stuck);
      - memory (3, or ended by the app's 2.5 GB cap): once an hour;
      - crashes: after 10 s, 60 s, 300 s (3 per 30 min), and never after two crashes within 90 s of starting;
      - never while the Mac is short of memory (`sysmon.mac_is_short_of_memory`).
    - A 5 s health look runs off the main thread: Roblox state, the bot's footprint, the Mac's free memory and swap.
    - After an unexpected exit the app posts key-ups (`ui.release_keys`), because a killed bot cannot let go of keys.
    - At most 400 inbox messages per tick, so a log flood cannot freeze the window.
  - `botproc.py`: the child process.
  - `hotkeys.py`: a listen-only event tap for hotkeys and the user's real pointer.
  - `perms.py`: the three permissions.
  - `web/`: the pages (`index.html` with the user guide and setup flow, `overlay.html`, shared `common.js`).
    - `SW.now` is the Mac's clock, uncorrected. A skew taken from each message made every countdown run behind the game when a hidden window delivered messages late.
- **Packaging (`packaging/`):**
  - `sandwicher.py`: entry point; `--bot` runs the bot, `--selftest` checks the bundle.
  - `sandwicher.spec`: PyInstaller.
  - `make_art.py`: renders `icon.png`, the `.icns` and the DMG background from the logo in `common.js`.
  - `dmg_settings.py` (dmgbuild) and `build.sh`.
- **Developer tools:** `tools/runner.py` + `jobs.py` (job files); the `tools/probe_*.py` scripts.

### Standard camera, rows and routes

Everything position-based assumes Roblox in full screen and the *standard view*, restored by `Game.normalize_camera` (at startup, after a pause, and when `view_off` notices a change):

1. **Zoom:** hold I; the game stops at a fixed distance.
2. **Tilt:** `_set_tilt` sets it the same way from any tilt:
   - drag far up (`TILT_TOP_PTS`); the game clamps the pitch, so this is always the same angle;
   - drag down by `learned["tilt_from_top_pts"]` (default 1282, measured);
   - fine-tune on the Collect label (`COLLECT_Y`). When food on the pedestal hides it, use the "Pull Lever" prompt (`PROMPT_Y` 0.540) instead.

   If Home sees no lever prompt (camera looking up), it resets the tilt before giving up. `view_off` also checks the prompt when the label is hidden.
3. **Yaw:** square on the plate. Arrow keys get it coarse (one tap is 2–4°); small horizontal right-drags then get it under a degree (`fine_yaw`; the gain is learned as `yaw_pts_per_x`).

Yaw tracking (`Game._yaw_drag`):
- It holds the drag points turned since the camera was last squared precisely.
- Home undoes them, since drags add up exactly.
- Any arrow-key turn sets it to None, which forces a full re-square.
- Held food floats over the character and hides the plate and the middle of the view. With food in hand the tracked yaw is trusted; with no precise yaw, rows are not read and delivery is by sight.

Rows:
- `to_hub` walks from the lever to a fixed spot beside the sandwich (`layout.HUB_ROUTE`).
- `read_row` matches the screens it sees to machines by expected x (max shift 0.04) and text height. On the toaster row it drops pan 1's screen using the grey-toaster-body test.
- `apply_row` keeps a running machine's known timer when a much sooner reading is just a lost digit of it (`tm.misread_of`: "2:32" for 21:32, "6:25" for 1:06:25). "Free" is always taken.
- Boards: `to_hub("board")` is `go_up`; the floor button lands at the same spot facing the same way every trip. Three views from there (`BOARD_VIEWS`: ahead 0, left −700, right +700 drag points) show board 3, boards 1–2 and boards 4–5. Because of the knife (see "Boards" in the facts below), `_read_view` takes up to `BOARD_LOOKS` (6) looks per view:
  - a look whose timer its progress bar rules out (`V.board_fill`; off by more than `BAR_TOL`, 4 % of the cook time) is dropped;
  - with the bar read, or for a sign (no digits to change), two agreeing looks settle a board; otherwise `BOARD_READS` (3) looks at least 0.8 s apart;
  - with the bar read, a single look that ends when the board is expected to free (below) is enough. Live (2026-12-12), just after a start, only one look in six got past the knife ("14:51" / "4:50" / "4:52" and one "1:44:52"), and the board stayed unsettled;
  - looks that disagree settle on the one that ends when the board is expected to free (`_board_priors`: its slot, boards started here, reads a minute or more old; ±10 s), else on the one nearest the bar; else the board keeps what was known. Live, a board read "34:42" and "4:41" for six looks running at 1:34:4x, and stayed as known;
  - `apply_row` also keeps the timer of a board started here when a read differs from it only before the seconds.

Routes:
- `learn_a_route` runs when idle, empty-handed, at a running toaster, pan or board whose timer no neighbour shares (within 45 s; their screens could not be told apart).
  - From the hub it centres that machine's screen with drags (`_face_row_machine`; the hub look is kept as a row read via `_take_row`). A machine not running there is not walked to (no prompt shows empty-handed). If the screen it turned to shows another machine's known timer, the turn followed a neighbour: no walk.
  - `_learn_walk` holds W until a machine prompt first shows, then steps on (`LEARN_STEP_S`), looking at rest after each step, until another machine's prompt takes over from k's. `_prompt_is` classes each look:
    - `own`: the prompt's screen shows k's timer as just read from the hub;
    - `other`: that screen says free or shows another machine's known timer, or k's screen is elsewhere in view;
    - `hidden`: a prompt in the middle whose screen is hidden behind the character or unreadable (live, toaster 3's half-hidden screen read "2:06" and "315"), with k's screen nowhere else in view;
    - `none`: no running machine's prompt.
  - k's stretch runs from its first `own` look to its last (`learn_zone`): `hidden` looks before or after them may be a neighbour's prompt (live, toaster 5: toaster 4's prompt, then 0.4 s of hidden screens, then its own).
  - The route's walk is 40 % into that stretch (`LEARN_AIM`): its start was seen walking in one go, its end only in steps, and a walk in one go carries further.
  - Kept only if replays from the hub (home → hub → turn → walk) end at k's own (or hidden) prompt: the walk itself and one `LEARN_MARGIN_S` longer. If the longer one ends elsewhere, a walk half that margin shorter must end there instead, and is kept. A route stored only so it can be replayed is removed if the bot stops mid-check (live, a stop saved one unchecked).
  - Live (2026-12-11): a machine's prompt shows only close up, and a toaster approached at a slant slides the character along its face to the next one. Toaster 3's prompt showed from ~1.15 to 1.73 s of walking, then toaster 4's; walks to pan 3 pass pans 4–5's prompts first. The old walk stopped at the first prompt (pans 2 and 3 at pan 4's), and then at the biggest screen in view, which was a neighbour beside the camera.
  - Replays spread: the hub spot varies by about a stud between trips. Toaster 2's prompt showed from 0.96 to 1.25 s in steps; replays in one go ended at toaster 2 at 1.02 s (2 of 2), at 1.10 s one time in two, and at toaster 3 at 1.18 s (2 of 2).
- Whose prompt is it (`prompt_owner`): seen from where the bot walks up, a machine's screen is the first one right of its prompt's E key (toasters +0.05..0.10 of the width; pans +0.04..0.19, their screens stand on the counter behind them; a neighbour's +0.35 or more).
  - A board's is the nearest screen up from the prompt on either side (`BOARD_SCREEN_DX`, `BOARD_SCREEN_DY`). Walking up from the upstairs hub, boards 4–5 have theirs 0.10–0.23 of the width to the left and up to half the height above. Taken by the toaster rule, both their learning walks failed (2026-12-11).
- Stored as `{turn_pts, walk}` (plus `fail`, the misses in a row). `ROUTES_VERSION` (game.py) drops routes learned before a check was added, with their strikes.
- `deliver_row` prefers free machines with a learned route.
- `deliver_to` replays a route, then checks for an "Insert" prompt at a machine that takes the food (`_takes_food`: the glow, or for a board its PLACE FOOD screen; see Safety). If either fails, `_route_failed` counts a miss (`_route_miss`), delivers by sight, and queues a row re-read. A neighbour that is empty too may get the food: the row read after it rebooks it.
- A route that misses once is kept (the walk's spread); a second miss in a row drops it and counts a strike. A delivery that the row read confirms clears its misses.
- After the insert, the machine's CLICK sign shows the start part's place. With no sign in view, `activate` first clicks a part already pulsing in view (`_start_part(pulsing_only=True)`), and turns the camera only when none pulses:
  - Toaster 5's route ends with the character right in front of its screen, the camera facing it: the sign reads only in pieces ("INS" / "OOD" on either side of the character), at 2 of 6 deliveries (2026-12-12) and 2 of 3 replays (probe, 2026-12-14). The lever on top stays in view above the character. Live (2026-12-14), toaster 2's sign was hidden the same way: the lever was clicked without a turn (17.6 s; before, 35–58 s).
  - Pieces of the sign near the middle (`_sign_hidden`: three letters or more) end the wait for it at once. With no sign, the clicked part that stops pulsing confirms the start first (`_still_pulsing`, ~1.6 s). Reading for a fresh timer first cost 7.0 s live, and the character hides that timer too.
  - Turning does not help there. Drags do turn the camera at that spot (every 200-point step changed the view), but looks round the circle missed the sign. Once, 26 arrow-key turns never read it, and the lever was then clicked without it.
  - When nothing pulses in view, `_look_round_for_sign` turns by tracked drags round the whole circle, the right side first (`SIGN_LOOK_PTS`, 600 points apart), then the arrow-key sweep runs (arrow keys leave the camera needing to be squared again). The turn that centred the sign is kept with the route (`face`) and made straight after the next insert.
- A "Finish Food" prompt at a route's end goes to `_at_running_machine`, which reads the prompt's own screen:
  - "free", or a neighbour's known timer (`_timer_owner`): the route missed, and the food goes in by sight;
  - k's timer: `MachineBusy`, unless an empty machine glows in view (then by sight, booked to another free slot until the row is read);
  - hidden (behind the character and the food) or k's timer: k is taken as running, but if the row read that follows shows k free, the route missed (`_check_busy`).
  - Live, taking every such stop as "k is running" left toaster 3 and pans 2–3 empty for hours while about 30 foods were trashed.
- A row delivery is checked by the next read of its row (`_unchecked`: idle, or before the next fetch for it); it is re-read at once (`rescan`) only when the route missed or has a miss on record. Re-reading after every delivery made each one 6–13 s longer. `_check_delivery` compares the read with the delivery: food that went to a neighbour is a miss of the route, unless `deliver_to` already counted it (the loaded machine's CLICK sign off to the side). k's screen read with a digit lost ("29:47" for 1:29:47) confirms the delivery.
- A machine with no route yet is delivered by sight from beside its row, and that is not counted as a failure. Only a dropped route is a strike (`route_fails`); after two, the route is never learned again.
- A failed learning try (it walked, and k's own prompt never showed or the replays did not end there) is no strike: often it is the walk's spread (live, toasters 2 and 3 worked at the next try). That machine waits 10, 20, then 40 min (`learn_fails`, `_learn_later`); after `LEARN_TRIES` (4) failures it is left to sight.
- If the machine's screen was not read from the hub (a passing misread) or the turn ended at a neighbour's screen, nothing was walked: that machine waits 10 minutes, uncounted.

Boards have positional slots and routes like the rows since 2026-12-11 (`board_routes` in config, default on). All five routes were learned live at the first or second try: turns −1101, −647, 0, +637 and +1095 drag points, walks 0.44–1.22 s. Before, boards were the slowest and least reliable deliveries (21 failed tries and 10 give-ups for 38 kiwis started; each give-up went back downstairs for 1–15 min).

The older approach remains for `board_routes` off and for a board with no route: a 360° `scan_top` plus sight delivery.
- With no glow in view upstairs, the servo heads for the board under a free PLACE FOOD sign (`V.free_signs`, `BOARD_BELOW_SIGN`): the held kiwi can hide a board's glow until the character is near it.
- `scan_top` passes on every distinct reading, the surest first (`_surest_first`), never cut to five beforehand (live, such a cut kept a stray "25:10" and dropped both reads of a board due in 66 min).
- With more readings than boards, `Scheduler._whole_view` keeps, in order: readings of boards started here (one each), free signs, other readings, then unread boards started here. A remembered timer never displaces what a screen shows.
- One board seen from two sides can read a few seconds apart ("29:47" / "29:40"); readings within 20 s of one matched to a board started here are that board.

## Safety invariants (enforced in code, tested in `tests/test_safety.py`, `tests/test_rows.py`, `tests/test_app.py`)

- **The E key:**
  - Pressed only on exactly "Pull Lever", "Buy Food" (the correct food, and only when not holding food) or "Insert".
  - "Insert" only at a machine that takes the held food: Roblox shows "Insert" at every empty machine while you hold any food. That is where the machine glows, or, holding a kiwi (which can hide a board's glow), where the prompt's own screen (`prompt_owner`) is a free PLACE FOOD sign, which only boards show (`_takes_food`).
  - Never on "Finish Food" (opens a Robux purchase) or "Sandwich Info".
- **Keys:** never Enter, Return, Space or Escape, and never any modifier.
- **Clicks:**
  - Never inside `screen.no_click` (paid buttons, the Roblox menu, Trash outside `trash()`).
  - Never on a prompt panel (`Game.click_world`); Roblox prompt panels are clickable.
  - A purchase window is closed only via its image-matched X; if that fails, all input stops.
- **Frames:** a capture taken while another app or a system alert was in front (`frame.roblox` False), or without Roblox's top bar, is never acted on or saved.
- **Drags:** right-drags start in open 3D view. Over the chat window (top left) or a prompt panel, Roblox ignores them.
- **System dialogs are the user's.** Never click, press keys at, or "recover" around a macOS dialog over the game. Wait for it (`ScreenBlocked`).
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
- **Start parts:** a loaded machine's start part pulses green about every 1.2 s (toaster: bar on top; pan: knob in front; board: knife). Only a click starts a machine; no key does.
- **Pans:** low enough to walk onto. A walk can overshoot one, so `activate` steps back when the part is not in view.
- **Timers do not drift:** over the 10-hour run of 2026-12-11, predicted and read toaster/pan timers agreed within seconds across gaps of up to 200 min. A machine timer that looks off is a wrong belief (food booked to the wrong machine, or a misread).
- **Held food and rows:** with food in hand, the toaster row view shows only toasters 1–2 (the food hides 3–5).
- **Moving is relative to the camera:** W walks where the camera looks, so a key route works only from the yaw it was learned at. The same keys end within about a stud of the same spot, not exactly (see Routes), so a route needs one look at its end before E.
- **Timer coalescing:** with Roblox in front, macOS stretches the bot's short sleeps: `time.sleep(0.015)` took 58–115 ms. A user-interactive QoS, a latency-critical activity assertion and `taskpolicy` did not help. `inputs.precise_sleep` sleeps coarsely and spins the last 0.13 s (`SPIN_S`), so key holds and drag steps are exact. The old holds ran up to 0.1 s long (about 0.05 s on average, part of the routes' spread): stored walks were lengthened by `HOLD_OVERRUN_S` once (`learned["hold_timing"]`), and `HUB_ROUTE`'s holds by 0.05 s.
- **Camera drags:** exact at any step size (600 points in steps of 10 to 600 all came back within 0.0007 of the width). `right_drag` steps 60 points: a 600-point turn takes 0.21 s (about 5 s before). A full turn is about 4600 drag points.
- **Upstairs:** with the camera squared at Home first, the floor button lands at the same spot facing the same way every trip. From there the boards lie at about −1100, −640, 0, +635 and +1100 drag points, left to right; the sandwich is behind.
- **Boards:**
  - The prompt floats over the food on the board, and the character walks onto the board. The timer screen stands behind the board, on either side of the E key as seen walking up (see `prompt_owner`).
  - A running board's knife sweeps over its screen and hides or changes the timer's leading digits for seconds at a time. From the hub: "3:18" in 11 of 15 looks over 4 s, the true "8:18" in the other 4; "0:40" for 10:40; "7:43" for 0:43; "34:42" and "4:41" for 1:34:4x over six looks. The seconds stay right, and agreeing looks prove nothing.
  - The screen is also a progress bar: dark green fills it from the left, then black. Fill = elapsed / 105 min, within 2.5 % on every screen measured in two bands (`V.board_fill`), so it rules out every knife read above but the 1-minute ones. The knife across the bar makes it unmeasurable instead (about a third of looks).
- **Where delivery time goes (2026-12-11, learned routes):**
  - Now, from buying to the machine started: 7–10 s by route (home 2.1–2.2 s after a buy, hub 1.9–2.3 or up 2.3, turn 0.4, walk 0.7–1.3, look 0.2, insert 0.5–0.7, sign 0.2, part 0.9–1.4, click 0.3–0.5, confirm 0.6–1.7). A kiwi by sight took 9–17 s (the servo 3–9 s of it).
  - Before (the morning's run): 15–21 s (median 19 s), plus a row re-read of 6–13 s after each delivery. Walking and turning were only about 4 s of it.
  - Rolling takes about as long again: 1.3–1.5 s a pull, paced by the game's label reveal (median 21–28 pulls, up to about 4 min; once 112).
  - Looking is cheap. Offline, on 3024×1964 frames: full-screen OCR at half scale ~60 ms, machine screens ~56 ms, a prompt ~22 ms, a sign-sized OCR ~20 ms, the pulse over 4 frames ~11 ms. A capture plus a label read is ~0.1 s.
  - Home after a buy costs 2 s because `buy()` steps onto the pedestal: a move, so the next Home teleports and settles.
- **Idle kick:** after 20 minutes idle (error 278) the bot clicks Reconnect.
- **Rejoin:** the private-server deep link moves the running client to that server.
- **Full screen on this Mac:** the window is 1512×949 at y 33, below the notch. Captures are still the full 1512×982 screen.
  - Accessibility can read and set `AXFullScreen` only while Roblox's Space is the current one. Roblox reports no `AXWindows`; use `AXMainWindow` / `AXFocusedWindow`.
- **Overlay over full-screen apps:** a nonactivating `NSPanel` (status level, join-all-spaces + full-screen-auxiliary) shows above full-screen Roblox, even from a regular (Dock) app. With `sharingType` none it is absent from `CGWindowListCreateImage`.
  - `setFloatingPanel_` resets the level to floating (3), so set the level after it.
  - Verified live 2026-12-10 with the packaged app:
    - the overlay shows above the game, and an untagged click on its Stop button works;
    - Roblox stays the frontmost app throughout;
    - the ⌃⌥P hotkey pauses and resumes without the bot taking it for user input;
    - `open -b` brings full-screen Roblox forward.
- **Hotkeys:** Carbon `RegisterEventHotKey` did not fire for synthetic keys in tests, so the app uses a listen-only CGEventTap. The hotkey keystroke also reaches Roblox (harmless).
- **Camera pitch** (`tools/probe_tilt_sweep.py`):
  - The whole range is about 2100 drag points.
  - The lever prompt is visible from about 600 points below the top and moves 0.000214 screen heights per point.
  - Food on the pedestal hides the Collect label in the standard view.
  - A blind ±400-point search for the label once left the camera looking at the floor, with every label unreadable for 20 minutes. Never search blind.
- **A stuck process can hang `ps`, `pgrep` and `kill`:** after Roblox quit on 2026-12-10, every process-table call blocked uninterruptibly (even under `perl -e 'alarm N'`).
  - The bot finds Roblox through LaunchServices (`roblox._pid`), never `pgrep`.
  - Accessibility calls to Roblox have a 0.5 s messaging timeout.
  - The app checks Roblox off its main thread.
  - Check windows with `CGWindowListCopyWindowInfo`; it still works then.
- **OCR memory:** building the CGImage with a bytes-backed `CGDataProviderCreateWithData` and no release callback leaked every image: about 6 MB per full-screen read, and macOS killed the app's bot after about 20 minutes. `ocr._to_cgimage` uses an `NSData` provider instead (flat about 250 MB). Measure RSS over 100+ calls when touching this code.
  - The `NSData` must be created with `alloc().initWithBytes_length_`. `dataWithBytes_length_` is autoreleased, so outside a pool it piles up just the same (900 MB over 40 full screens).
  - `frontmost_is_roblox` leaked about 0.3 MB per 1000 calls without a pool.
- **Notification banners:** while one shows (or slides away), Notification Center has a transparent window over the whole screen (layer 21, 1512×982). It is not a dialog: taken for one, every "a dialog covers Roblox" notification set off the next wait (2026-12-11). That notification is now sent at most once per 10 minutes.
- **Screen-recording re-confirmation:** macOS periodically shows a UserNotificationCenter dialog (layer 8, centred) asking to let the capturing app "bypass the system private window picker".
  - It names the responsible app (VS Code when run from the editor).
  - It covers the lever prompt and does not take focus.
  - Only the user may answer it.

## User preferences

- **Priorities:** robustness first, then efficiency: fill machines fast, move at full speed, and avoid needless screenshots or processing.
- **Deliveries (the user's notes, 2026-12-11):** fast and smooth, in effect a fixed key sequence per machine (there are only 15). Look at the screen only where it is needed: the prompt before E, the part before a click, and timers. Measured costs: "Where delivery time goes" above.
- **All machines busy:** fetch the food whose machine frees first.
- **Trashing** wrong or stranded food is fine.
- **Collecting money:** only when the balance is below 1 Qa (the app's default).
