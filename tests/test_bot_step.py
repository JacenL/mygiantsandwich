"""The holding-food decisions in Bot.step: when to wait, look again, or trash."""
import types

import pytest

from sandwich_bot import bot as B
from sandwich_bot import config
from sandwich_bot.scheduler import Scheduler

NOW = 100_000.0


class Calls(list):
    def __call__(self, *a, **kw):
        self.append(a + ((kw,) if kw else ()))


@pytest.fixture
def b(tmp_path, monkeypatch):
    monkeypatch.setattr(B.time, "time", lambda: NOW)
    o = B.Bot.__new__(B.Bot)
    o.sched = Scheduler(str(tmp_path / "s.json"))
    o.T = config.load()["timing"]
    o.args = types.SimpleNamespace(once=False)
    o.once_done = set()
    o.started_up = True
    o.held_failures = 0
    o.held_retry_at = 0.0
    o.not_before, o.fetch_blocks, o.confirmed = {}, {}, {}
    o._dialog_notified = 0.0
    o.game = types.SimpleNamespace(scan_ground=lambda: None, scan_top=lambda: None, scan=lambda m: None,
                                   pending={"toaster": set(), "pan": set(), "board": set()}, rescan=set(),
                                   scanned_at={"toaster": NOW, "pan": NOW}, row_expected=lambda m: None)
    o.game.mapped = lambda m: o.game.row_expected(m) is not None
    o.idle_until, o.trip, o._drop_held = Calls(), Calls(), Calls()
    # every machine busy for an hour unless a test says otherwise
    for m in o.sched.slots:
        o.sched.slots[m] = [NOW + 3600 + i for i in range(5)]
    o.holding = "strudel"
    return o


def test_waits_for_its_own_timer(b):
    b.sched.slots["toaster"][0] = NOW + 600
    b.step()
    assert not b._drop_held and not b.trip
    assert b.idle_until == [(NOW + 600 + b.sched.margin,)]


def test_no_trash_while_the_other_machine_is_far_off(b):
    # after a failed look: toaster only known at 40 min, a pan at 7 min
    b.held_failures = 1
    b.sched.slots["toaster"] = [NOW + 2400, NOW + 2500, NOW + 2600, NOW + 2700, None]
    b.sched.skip_until["toaster"] = NOW + 300
    b.sched.slots["pan"][0] = NOW + 420
    b.step()
    assert not b._drop_held
    # wakes when the trash question comes up (pan 5 min away), before the hidden-toaster recheck
    assert b.idle_until == [(NOW + 420 + b.sched.margin - b.T["trash_lookahead_s"],)]


def test_trash_when_the_other_machine_is_about_to_free(b):
    b.held_failures = 1
    b.sched.slots["toaster"] = [NOW + 2400, NOW + 2500, NOW + 2600, NOW + 2700, None]
    b.sched.skip_until["toaster"] = NOW + 300
    b.sched.slots["pan"][0] = NOW + 200
    b.step()
    assert len(b._drop_held) == 1 and "pan" in b._drop_held[0][0]


def test_hidden_machine_is_rechecked_while_holding(b):
    # nothing else frees soon: look for the hidden toaster again at its recheck time
    b.held_failures = 1
    b.sched.slots["toaster"] = [NOW + 2400, NOW + 2500, NOW + 2600, NOW + 2700, None]
    b.sched.skip_until["toaster"] = NOW + 300
    b.step()
    assert not b._drop_held and b.idle_until == [(NOW + 300,)]
    b.sched.skip_until["toaster"] = NOW - 1
    b.idle_until.clear()
    b.step()
    assert b.trip == [({"strudel"},)]


def test_three_failures_trash_only_when_something_else_is_due(b):
    b.held_failures = 3
    b.sched.slots["toaster"] = [None] * 5
    b.sched.skip_until["toaster"] = NOW + 300
    b.step()
    assert not b._drop_held
    b.sched.slots["board"][0] = NOW + 60
    b.idle_until.clear()
    b.step()
    assert len(b._drop_held) == 1 and "3 times" in b._drop_held[0][0]


def test_an_unreadable_row_recheck_is_not_retried_at_once(b):
    """Holding food after a restart: the rows cannot be read (the plate is hidden);
    the 20-minute recheck must not loop on that."""
    b.sched.slots["toaster"][0] = NOW + 1800
    calls = []
    b.game.row_expected = lambda m: [0.1] * 5
    b.game.scanned_at = {}
    b.game.scan_row = lambda m: calls.append(m)          # returns None: could not be read
    b.step()
    b.step()
    b.step()
    b.step()
    assert calls == ["toaster", "pan", "board"]          # each row tried once, then left for later
    assert b.idle_until                                  # and the bot went on to wait



def test_a_failed_look_waits_for_its_recheck(b):
    """Live: the held raspberry's pans were read free again at once after each
    failed delivery, and the bot walked to the same running pan every 16 s for
    22 minutes. Now nothing is tried again before the recheck time."""
    looked = []
    b.game.scan = lambda m: looked.append(m)
    b.held_failures, b.held_retry_at = 1, NOW + 300
    b.sched.slots["toaster"][0] = NOW - 10               # read 'free' again
    b.step()
    assert not looked and not b.trip
    assert b.idle_until == [(NOW + 300,)]
    b.held_retry_at = NOW - 1                            # due: look, then go
    b.step()
    assert looked == ["toaster"] and b.trip == [({"strudel"},)]


def test_failed_looks_pace_out(b):
    b.holding = "strudel"
    for want in (60, 300, 600, 900, 900):
        b._no_free_machine("toaster")
        assert b.held_retry_at == NOW + want
    assert b.held_failures == 5
    b.holding = None                                     # a new food starts afresh
    assert b.held_failures == 0 and b.held_retry_at == 0.0


def test_failed_looks_alone_never_trash_food_whose_machine_frees_as_soon(b):
    """Live (12:14): 'no free toaster found 3 times' trashed a strudel about a
    minute before its toaster freed; then a strudel was bought again."""
    b.held_failures = 3
    b.sched.slots["toaster"][1] = NOW + 150
    b.sched.slots["board"][0] = NOW + 60
    b.step()
    assert not b._drop_held


def test_food_trashed_for_want_of_a_machine_is_not_fetched_again_at_once(b, monkeypatch):
    """Live: raspberry was bought and trashed 27 times in two hours."""
    monkeypatch.setattr(B.V, "holding_food", lambda fr: True)
    trashed = []
    b.game.home = lambda: None
    b.game.trash = lambda why: trashed.append(why) or True
    b.held_failures = 2
    B.Bot._drop_held(b, "no free toaster found")
    assert trashed and b.holding is None
    assert b.not_before["strudel"] == NOW + 600
    b.sched.slots["toaster"][0] = NOW - 10               # a toaster reads free again
    assert "strudel" not in b._wanted_keys(NOW)
    assert "strudel" not in {f.key for f in b._foods()}
    assert "strudel" in b._wanted_keys(NOW + 601)
    b.holding, b.held_failures = "strudel", 1
    B.Bot._drop_held(b, "again")
    assert b.not_before["strudel"] == NOW + 1200         # longer each time in a row
    # trashed for another food that frees sooner (no failed look): no block
    b.holding = "raspberry"
    B.Bot._drop_held(b, "a toaster frees first")
    assert "raspberry" not in b.not_before


def test_the_row_that_frees_first_is_read_before_fetching_for_it(b):
    """A misread or a delivery booked to the wrong machine had food fetched for a
    machine an hour from free. Its row is read first unless read lately."""
    reads = []
    b.holding = None
    b.game.row_expected = lambda m: [0.1] * 5 if m in ("toaster", "pan") else None
    b.game.scanned_at = {"toaster": NOW - 1000, "pan": NOW}
    b.game.scan_row = lambda m: reads.append(m)
    b.game.learn_a_route = lambda now: False
    b.sched.slots["toaster"][0] = NOW + 100              # frees first
    b.step()
    assert reads == ["toaster"] and not b.trip
    b.step()                                             # read just now: fetch
    assert reads == ["toaster"] and b.trip == [({"strudel"}, {"deliver": False})]


def test_the_other_row_is_read_before_trashing_for_it(b):
    reads = []
    b.game.row_expected = lambda m: [0.1] * 5 if m in ("toaster", "pan") else None
    b.game.scanned_at = {"toaster": NOW, "pan": NOW - 1000}
    b.game.scan_row = lambda m: reads.append(m)
    b.sched.slots["pan"][2] = NOW + 30                   # a pan about to free, read long ago
    b.step()
    assert reads == ["pan"] and not b._drop_held
    b.step()                                             # still so: trash
    assert reads == ["pan"] and len(b._drop_held) == 1


# ------------------------------------------------------------ runaway guards
def test_runaway_guard_slows_then_stops_a_fast_loop():
    g = B.RunawayGuard()
    t, actions = 0.0, []
    for _ in range(5 * 20):                      # a step every second, over and over
        t += 1.0
        a = g.step(t)
        if a:
            actions.append(a)
    assert actions == [15.0, 30.0, 45.0, 60.0, -1]


def test_runaway_guard_ignores_normal_steps():
    g = B.RunawayGuard()
    t = 0.0
    for _ in range(500):                         # a trip or a wait: several seconds each
        t += 4.0
        assert g.step(t) == 0


def test_runaway_guard_calms_down():
    g = B.RunawayGuard()
    t = 0.0
    for _ in range(20):
        t += 0.5
        g.step(t)
    assert g.spins == 1
    t += 1000
    g.step(t)
    assert g.spins == 0


def test_recovery_gives_up_after_15_failures_in_a_row(b, monkeypatch):
    from sandwich_bot.game import NeedRecovery
    from sandwich_bot.inputs import Controller
    b.ctl = Controller()
    b.inp = types.SimpleNamespace(release_all=lambda: None)
    b.rescue = types.SimpleNamespace(available=False)
    b.failures = 0
    b.exit_code = B.EXIT_OK
    b._nap = lambda s: None
    monkeypatch.setattr(B, "notify", lambda *a, **k: None)
    monkeypatch.setattr(B.roblox, "screen_locked", lambda: False)

    def fail(why):
        raise NeedRecovery("still lost")
    b.game.recover = fail
    tries = 0
    while not b.ctl.stopped.is_set() and tries < 50:
        tries += 1
        b._safe_recover("lost")
    assert tries == 15 and b.exit_code == B.EXIT_STUCK


# ------------------------------------------------------------ a system dialog
def test_answering_a_dialog_does_not_pause_the_bot():
    """Live: the bot said 'answer it and I carry on', and the click on Allow paused
    it. Reaching for the dialog and clicking it is not the user taking over; keys
    and clicks elsewhere still are."""
    import Quartz
    from sandwich_bot.inputs import Controller, InputMonitor
    m = InputMonitor(Controller(), types.SimpleNamespace(last_post=0.0))
    move, click, key = Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventKeyDown
    assert not m.answering_dialog(move, (700, 300))          # no dialog: everything counts
    m.waiting_on_dialog((626, 169, 260, 364))
    assert m.answering_dialog(move, (100, 900))               # on the way to it
    assert m.answering_dialog(click, (750, 500))              # its button
    assert not m.answering_dialog(click, (100, 900))          # somewhere else
    assert not m.answering_dialog(key, (750, 500))            # typing
    m.waiting_on_dialog(None)                                 # answered
    assert m.answering_dialog(move, (100, 900))               # moving away from it
    assert not m.answering_dialog(click, (750, 500))
    m.dialog_grace_until = 0.0
    assert not m.answering_dialog(move, (100, 900))           # later: the user is back


def test_dialog_wait_tells_the_monitor_and_leaves_a_paused_user_alone(b, monkeypatch):
    from sandwich_bot.inputs import Controller, InputMonitor
    b.ctl = Controller()
    b.inp = types.SimpleNamespace(release_all=lambda: None, last_post=0.0)
    b.monitor = InputMonitor(b.ctl, b.inp)
    b.status = types.SimpleNamespace(set=lambda **k: None, activity=lambda *a, **k: None)
    b.game.invalidate_home = lambda: None
    monkeypatch.setattr(B, "notify", lambda *a, **k: None)
    monkeypatch.setattr(B.time, "sleep", lambda s: None)
    seen, focused = [], []
    answers = iter([("UserNotificationCenter", (626, 169, 260, 364))] * 2 + [None])

    def dialog(*a, **k):
        seen.append(b.monitor.dialog_rect)
        return next(answers)
    monkeypatch.setattr(B.roblox, "blocking_dialog", dialog)
    monkeypatch.setattr(B.roblox, "focus", lambda: focused.append(1))
    assert b._wait_unblocked("UserNotificationCenter")
    assert seen[1] == (626, 169, 260, 364) and b.monitor.dialog_rect is None
    assert focused == [1]                                     # back to Roblox
    # the user clicked elsewhere meanwhile (paused): Roblox is not pulled forward
    answers = iter([("UserNotificationCenter", (626, 169, 260, 364)), None])
    b.ctl.pause("you used the mouse or keyboard")
    assert b._wait_unblocked("UserNotificationCenter")
    assert focused == [1]
