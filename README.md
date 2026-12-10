# My Giant Sandwich bot (macOS)

Keeps all 15 machines cooking in the Roblox game *My Giant Sandwich*:

- Toaster Strudel goes in the 5 toasters (90 min).
- Raspberry goes in the 5 pans (120 min).
- Kiwi goes in the 5 cutting boards upstairs (105 min).

It only reads the screen (screenshots, Apple's built-in OCR, colour detection) and presses keys / clicks like a person. Nothing is injected into Roblox.

How it works:

- **Starting a machine:** after putting the food in, it turns the camera to face the machine's "CLICK …" sign and clicks the part that pulses green (lever, knob or knife).
- **All machines busy:** it rolls and buys the food whose machine frees up first, then puts it in as soon as that machine frees.
- **Wrong food in hand:** if another machine frees up clearly sooner, or the food has nowhere to go, it trashes the food.
- **Money:** it only walks to the Collect pad when the balance (bottom left) is below 1 Qa.

## Running it

```zsh
./run.sh              # normal run (leave the Mac awake, unlocked, plugged in, Roblox fullscreen)
./run.sh --dry-run    # 100 lever pulls without buying anything; checks food recognition
./run.sh --once       # deliver one of each food, then exit
```

- **Pause, resume or quit:** in the bot's Terminal window, type **`p`**, **`r`** or **`q`** and press Return.
- **Hotkeys:** **⌃ Control + ⌥ Option + P** pauses or resumes; **⌃ Control + ⌥ Option + Q** quits. (fn + F8 doesn't work on this Mac.)
- **Auto-pause:** touching the keyboard or trackpad pauses the bot immediately. Type `r` + Return in its window when you're done.
- **Alerts and logs:** you get a Mac notification when the bot pauses, stops, or needs help. Everything is also written to `logs/bot.log`.
- **One Terminal window (the runner):** `tools/runner.py`, opened once with `debug/runner.command`, runs the bot and live checks on request: it takes a one-line job file in `debug/jobs/` (`bot --no-rescue`, `check <name>`, `probe <script> [args]`, `stop`). Only these run. Typing `r` / `p` / `q` + Return in its window controls the bot.
- **Storage:** screenshots used to see the game stay in memory. Only the newest 40 debug images are kept in `debug/`.

## Safety rules (built in, covered by `tests/test_safety.py`)

- **E key:** the bot only presses E on exactly "Pull Lever", "Buy Food" (correct food, and only when not holding food) or "Insert". It never presses E on "Finish Food" (that opens a Robux purchase) or on "Sandwich Info".
- **Forbidden keys:** Enter, Return, Space and Escape are never sent.
- **Forbidden click areas:** the right-side Robux / 2X Money buttons, the Trash button and the Roblox menu. Clicks there are refused.
- **Trash (the one exception):** only clicked on its own "Trash" label, only while holding food, and only to drop food that has no use.
- **Purchase windows:** if one ever appears, the only thing the bot will click is its **X**, found by image matching and well away from "Buy". If the X can't be found or the window won't close, all input stops and you get a notification.
- **Focus:** keys only go to Roblox. If another app is in front, nothing is sent.

## One-time setup (already done unless noted)

1. **Python packages:** `python3 -m venv .venv && .venv/bin/pip install numpy opencv-python mss pyobjc-framework-Quartz pyobjc-framework-Vision pyobjc-framework-Cocoa anthropic pytest`
2. **`.env` file:** must contain `ANTHROPIC_API_KEY=...` and `ROBLOX_SERVER_LINK=...`. Keep it `chmod 600`; git ignores it.
3. **Terminal permissions:** in System Settings → Privacy & Security, allow **Terminal** under **Accessibility**, **Screen Recording** and **Input Monitoring**, then restart Terminal.
4. **Roblox settings:** Camera Mode **Classic**, chat hidden, graphics quality manual (fixed), fullscreen.
5. **macOS settings:** Do Not Disturb on, automatic update installs off, screen saver / display-off set to **Never**.

## Live checks (do these once, with Roblox open at the lever)

```zsh
.venv/bin/python -m sandwich_bot.calibrate test     # prints what the bot sees, saves debug/calibrate_test.jpg
.venv/bin/python -m sandwich_bot.calibrate input    # synthetic input must NOT pause; your touch MUST pause; typing r + Return resumes
.venv/bin/python -m sandwich_bot.calibrate home     # clicks Home, confirms the Pull Lever prompt
.venv/bin/python -m sandwich_bot.calibrate camera   # do the arrow keys turn the camera? (else set "rotate_method": "drag" in config.json)
.venv/bin/python -m sandwich_bot.calibrate lever    # one lever pull + label reads
./run.sh --dry-run --pulls 30
./run.sh --once
```

Any setting in `sandwich_bot/config.py` can be overridden with a `config.json` in the project folder.

## Recovery

- **Disconnected:** it clicks **Reconnect**.
- **Roblox closed or stuck:** it rejoins the private server via its link. After 3 failed tries it joins a public server instead and notifies you.
- **Still stuck after 3 failures in a row:** it asks Claude (Claude Opus 5.5, low effort) to look at a screenshot and pick one action from a fixed, safe list.
  - Spending is capped at **$1/day** and tracked in `state.json`.
  - Server-side refusal fallbacks are enabled, so a declined request is retried on another model.

## Tests

```zsh
.venv/bin/python tools/extract_fixtures.py   # frames from data/*.mov -> tests/fixtures (git-ignored)
.venv/bin/python -m pytest -q
```
