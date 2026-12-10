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
