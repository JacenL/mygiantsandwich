<p align="center"><img src="packaging/icon.png" width="128" alt="Sandwicher icon"></p>

# Sandwicher

**A macOS app that plays the Roblox game *My Giant Sandwich* for you.** It keeps all 15 machines cooking:

- Toaster Strudel in the 5 toasters (90 min).
- Raspberry in the 5 pans (120 min).
- Kiwi in the 5 cutting boards upstairs (105 min).

It only looks at the screen (screenshots kept in memory, Apple's built-in text recognition, colour detection) and presses keys and clicks like a player. Nothing is injected into Roblox.

## Download and install

1. Download **Sandwicher-1.0.0.dmg** from the [latest release](https://github.com/JacenL/mygiantsandwich/releases/latest).
2. Open it and drag **Sandwicher** into **Applications**.
3. Open Sandwicher. The first time, macOS says it can't verify the app (it is not from the App Store). Go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.
4. Follow the setup window: allow **Screen Recording**, **Accessibility** and **Input Monitoring**, then press **Relaunch**.
5. Open Roblox, join *My Giant Sandwich* (your private server is best), stand on your plot and press **Start**.

**Requirements:** a Mac with Apple silicon, macOS 15 Sequoia or newer, and Roblox. Sandwicher was calibrated on a 14-inch MacBook Pro screen; screens with a similar shape work best.

## Using it

- **Start, pause, stop:**
  - In the app: the big button on the dashboard.
  - Anywhere, even inside full-screen Roblox: the hotkeys **⌃⌥P** (start / pause / resume) and **⌃⌥Q** (stop). You can change them in Settings.
  - A short hands-off countdown runs before the bot starts or resumes.
- **Taking over:** touching the mouse or keyboard pauses the bot at once (you can turn this off in Settings).
- **In-game overlay:** while the bot runs, a small panel sits at the right edge of the game. It shows:
  - the status and running time;
  - what the bot is doing and what it is holding;
  - every machine's state;
  - Pause and Stop buttons.

  Drag it by its title, or shrink it to a slim bar. The bot can never see or click it.
- **Dashboard:** the session's running time, deliveries and lever pulls, the next machine to free up, and a live board of all 15 machines.
- **Machines, Activity, Settings:** every machine in detail; a timeline and the full log; hotkeys, overlay, private server link, money collection, notifications, auto-restart and optional Claude help.
- **User guide:** everything in detail, one click away (**⌘?**).
- **Your data:** timers, settings and logs live in `~/Library/Application Support/Sandwicher`.

## How it works

- **Standard camera:** at startup, after a pause and whenever the view looks different, it resets the camera:
  - zoom all the way in with I (the game stops at a fixed distance);
  - tilt: look all the way up (the game stops the camera there, so it is the same angle every time), then down by a measured amount, fine-tuned on the plate's Collect label (or on the lever's prompt when food on the plate hides the label);
  - square the yaw on the plate to under a degree with small drags.

  Every screen position the bot uses is measured in this view (`sandwich_bot/layout.py`). If Roblox is in a window, the bot switches it to full screen.
- **Each machine tracked:** every machine is numbered 1–5 from left to right: toasters and pans along their row, boards as seen from where the upstairs button lands.
  - The bot reads a whole row in one look from a fixed spot beside the sandwich (left for toasters, right for pans), and the boards in three looks upstairs. It keeps each machine's timer.
  - A board's knife sweeps over its screen and changes the digits it shows, so the bot looks several times and checks each reading against the screen's progress bar.
  - It checks each delivery the next time it reads that row (at once only when the route has missed before). It also looks again before fetching food for the machine it expects to free first, before throwing food away for another row, when something is uncertain, and every 20 minutes while idle.
  - A machine that was loaded but never started ("CLICK …") is started first.
- **Routes:** each machine's route is the fixed spot, a turn, then a timed walk.
  - Routes are learned while idle, walking up to a running machine in small steps. The walk is kept where that machine's own prompt shows: the screen next to the prompt must show the machine's own timer. Two replays from the fixed spot (the walk, and a slightly longer one) must end there too before the route is kept. "Finish Food" is never pressed.
  - Without a route (or if one fails), the bot finds a free machine by its green glow and re-reads the row afterwards.
  - A route that cannot be learned is tried again later (10, 20, then 40 minutes apart); after four failed tries that machine is always found by its glow.
  - A route that ends at another machine (the prompt's screen shows a neighbour's timer, or "free" beside a running machine's prompt) has missed. One miss is allowed, since the fixed spot varies a little between trips; a second miss in a row drops the route, and it is learned again.
- **Starting a machine:** after putting the food in, it clicks the part that pulses green (lever, knob or knife), then confirms the new timer.
  - It turns the camera to the machine's CLICK sign when the sign is off to the side, and steps back if it is too close to see the part.
  - Where a walk ends with your character standing in front of the screen (toaster 5's often does), turning does not help: it clicks the part already pulsing in view and checks that the pulse stopped.
- **Boards (upstairs):** the floor button always lands at the same spot facing the same way, so boards have routes too (a turn, then a short walk). A board without a route is found by its glow or its free PLACE FOOD sign.
- **All machines busy:** it rolls and buys the food whose machine frees up first, then puts it in as soon as that machine frees.
- **Wrong food in hand:** it trashes the food only when another machine is about to free and the food's own machines free clearly later (or at no time it could read).
  - When the food's machine is not found free, it looks again after 1, 5, 10, then 15 minutes.
  - Food thrown away that way is not fetched again for 10 minutes (longer if it repeats).
- **Money:** it only walks to the Collect pad when the balance is below the amount set in Settings (1 Qa by default).

## Safety rules (built in, covered by `tests/test_safety.py`)

- **E key:** pressed only on exactly "Pull Lever", "Buy Food" (correct food, and only when not holding food) or "Insert". Never on "Finish Food" (that opens a Robux purchase) or "Sandwich Info".
- **Forbidden keys:** Enter, Return, Space and Escape are never sent, and neither is any modifier.
- **Forbidden click areas:** the right-side Robux / 2X Money buttons, the Trash button and the Roblox menu. Clicks there are refused.
- **Trash (the one exception):** only clicked on its own "Trash" label, only while holding food, and only to drop food that has no use.
- **Purchase windows:** if one ever appears, the only thing the bot clicks is its **X**, found by image matching and well away from "Buy". If the X can't be found or the window won't close, all input stops and you get a notification.
- **Focus:** keys only go to Roblox. If another app is in front, nothing is sent.
- **Other apps' screens:** a capture taken while another app (or a system alert) was in front is never read for dialogs, never clicked on and never saved.
- **Prompt panels:** Roblox lets a click trigger a prompt, so the bot never clicks on a prompt panel (a running machine's "Finish Food" would open a purchase).
- **Insert:** pressed only where the machine glows for the food in hand. Roblox shows "Insert" at every empty machine, even ones that cannot take that food.
- **The overlay:** macOS leaves it out of every screenshot, and it only takes clicks from the user's own pointer.
- **A locked Mac:** the bot waits for the unlock instead of trying to "recover".
- **macOS dialogs** (for example the periodic screen-recording re-confirmation) are yours to answer. The bot never clicks them. It waits, tells you, and carries on once you have answered. Clicking the dialog it waits on does not count as taking over.
- **Never a runaway:**
  - The bot slows down and then stops if it repeats the same steps quickly.
  - It stops after 15 failed recoveries in a row.
  - It rejoins at most 4 times an hour.
  - It restarts itself fresh if it ever uses more than 1.5 GB of memory.
  - The app restarts a crashed bot at most 3 times in 30 minutes, with growing pauses, and never while the Mac is short of memory.
  - Whenever it stops itself, you get a notification saying why.

## Recovery

- **Disconnected:** it clicks **Reconnect**.
- **Roblox closed or stuck:** it rejoins the private server via its link (Settings). After 3 failed tries it joins a public server instead and notifies you.
- **The bot itself quit:** the app restarts it (at most 3 times in 30 minutes).
- **Still stuck after 3 failures in a row (optional, off by default):** it asks Claude (Claude Opus 5.5, low effort) to look at a screenshot of the game and pick one action from a fixed, safe list.
  - Needs your own Anthropic API key (Settings → Recovery).
  - Spending is capped at **$1/day**.
  - Server-side refusal fallbacks are enabled, so a declined request is retried on another model.

## For developers

Python 3.11 with pyobjc, in `.venv/` (`requirements.txt`; packaging tools in `requirements-build.txt`).

```zsh
.venv/bin/python -m sandwich_bot.app       # the app from source (= double-click "Sandwich Bot.command")
./run.sh [--dry-run [--pulls N]] [--once]  # the bot alone, in a terminal (r / p / q + Return)
.venv/bin/python -m pytest -q              # tests
packaging/build.sh                         # build/dist/Sandwicher.app and build/Sandwicher-<version>.dmg
```

- **Permissions from source:** run from source, the app and bot use the permissions of the app that launched them (Terminal, or your editor).
- **Data folder:** the project folder (`state.json`, `logs/`, `debug/`), unless `SANDWICHER_HOME` is set.
- **Settings:** any key of `sandwich_bot/config.py` can be overridden in a `config.json` in the data folder.
- **Live checks** (Roblox open, fullscreen, at the lever):

  ```zsh
  .venv/bin/python -m sandwich_bot.calibrate test     # what the bot sees (saves an annotated Roblox frame)
  .venv/bin/python -m sandwich_bot.calibrate input    # synthetic input must NOT pause; your touch MUST pause
  .venv/bin/python -m sandwich_bot.calibrate home     # clicks Home, confirms the Pull Lever prompt
  .venv/bin/python -m sandwich_bot.calibrate lever    # one lever pull + label reads
  ```
- **Test fixtures:** `tools/extract_fixtures.py` cuts the test fixtures from recordings in `data/*.mov` (git-ignored).
