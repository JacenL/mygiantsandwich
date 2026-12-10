"""Control panel logic (no window is opened)."""
from sandwich_bot import jobs
from sandwich_bot import panel as P


def test_hotkey_rules():
    assert P.combo_problem(11, ["ctrl", "alt"]) is None            # default Control+Option+B
    assert P.combo_problem(97, []) is None                         # F6 alone is fine
    assert P.combo_problem(11, []) is not None                     # plain B: fires while typing
    assert P.combo_problem(11, ["cmd"]) is not None                # Command+B alone: app shortcuts
    assert P.combo_problem(35, ["ctrl", "alt"]) is not None        # the bot's own pause
    assert P.combo_problem(12, ["ctrl", "alt", "shift"]) is not None   # the bot's own quit
    assert P.combo_problem(53, ["ctrl"]) is not None               # Esc cancels recording
    assert P.combo_name(11, ["alt", "ctrl"]) == "⌃⌥B"
    assert P.combo_name(97, []) == "F6"


def test_bot_output_drives_the_status():
    assert P.bot_phase("2026-12-10 02:59:49 WARNING bot.input: PAUSED: you touched it")[0] == "paused"
    assert P.bot_phase("2026-12-10 02:26:35 INFO    bot: startup complete: toaster: ...")[0] == "running"
    assert P.bot_phase("2026-12-10 02:30:00 WARNING bot.input: RESUMED")[0] == "running"
    assert P.bot_phase("2026-12-10 02:30:00 INFO    bot.game: rolled kiwi after 4 pulls") is None
    assert P.tidy("2026-12-10 02:30:00 INFO    bot.game: rolled kiwi after 4 pulls") == "02:30:00  rolled kiwi after 4 pulls"
    assert P.tidy("2026-12-10 02:30:00 INFO    bot.game: camera aligned (plate x=0.5, 0 steps)") is None
    assert P.tidy("Traceback (most recent call last):") is None


def test_machine_rows():
    now = 1000.0
    st = {"slots": {"toaster": [now + 600, None, now - 10, now + 120, None],
                    "pan": [None] * 5, "board": [now + 3600] * 5}}
    rows = dict(P.machine_rows(st, now))
    assert rows["Toasters"] == "FREE  2m  10m  ?  ?"
    assert rows["Pans"] == "?  ?  ?  ?  ?"
    assert rows["Boards"].startswith("60m")


def test_bot_job_uses_the_usual_flags():
    name, argv, out = jobs.bot_job()
    assert name == "bot" and out == "bot" and argv[-1].startswith("--")
