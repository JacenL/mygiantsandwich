"""The holding-food decisions in Bot.step: when to wait, look again, or trash."""
import types

import pytest

from sandwich_bot import bot as B
from sandwich_bot import config
from sandwich_bot.scheduler import Scheduler

NOW = 100_000.0


class Calls(list):
    def __call__(self, *a):
        self.append(a)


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
    o.game = types.SimpleNamespace(scan_ground=lambda: None, scan_top=lambda: None, scan=lambda m: None,
                                   pending={"toaster": set(), "pan": set(), "board": set()}, rescan=set(),
                                   scanned_at={"toaster": NOW, "pan": NOW}, row_expected=lambda m: None)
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
    assert calls == ["toaster", "pan"]                   # each row tried once, then left for later
    assert b.idle_until                                  # and the bot went on to wait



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
