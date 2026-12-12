"""Hours of game time through the real decision code (Bot.step, Bot.trip, the
Scheduler, Bot._no_free_machine) against a fake game that keeps the true timers.

The fake: reads of the toaster row see only toasters 1-2 with food in hand (as
live); a delivery can land in another free machine than the one booked (the row
read after it fixes that); optionally one pan's way ends at its running neighbour
(the 2026-12-11 bug, handled the fixed way: by sight), and some reads are wrong.
Checked: nothing loops, machines stay busy, and food is not trashed for nothing.
"""
import random
import types

import pytest

from sandwich_bot import bot as B
from sandwich_bot import config, scheduler
from sandwich_bot.config import FOODS
from sandwich_bot.game import NoFreeMachine

N = 5
TYPES = ("toaster", "pan", "board")
T0 = 1_800_000_000.0


class Clock:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def __getattr__(self, name):            # strftime, localtime...
        import time
        return getattr(time, name)


class FakeGame:
    def __init__(self, sched, clk, rng, truth, faults, noise, boards_mapped=False):
        self.sched, self.clk, self.rng, self.truth = sched, clk, rng, truth
        self.faults, self.noise = faults, noise
        self.boards_mapped = boards_mapped
        self.pending = {m: set() for m in TYPES}
        self.rescan = set()
        self.scanned_at = {}
        self.held = None
        self.n = {"delivered": 0, "trashed": 0, "rolls": 0}
        self.done = {f.key: 0 for f in FOODS.values()}

    def row_expected(self, m):
        return [0.1] * N if m in ("toaster", "pan") or (m == "board" and self.boards_mapped) else None

    def mapped(self, m):
        return self.row_expected(m) is not None

    def _read(self, m):
        now = self.clk.t
        vis = (0, 1) if self.held and m == "toaster" else range(N)
        for k in vis:
            r = self.truth[m][k]
            if r > now and self.rng.random() < self.noise:
                r = now + max(30.0, (r - now) - self.rng.uniform(600, 3600))     # read much sooner
            self.sched.set_machine(m, k, r if r > now else now - 5, save=False)
        self.scanned_at[m] = now
        self.rescan.discard(m)
        self.clk.sleep(6)

    def scan(self, m):
        if not self.mapped(m):
            self.scan_top()
        else:
            self._read(m)

    def scan_row(self, m):
        self._read(m)
        return {}

    def scan_top(self):
        now = self.clk.t
        tb = self.truth["board"]
        self.sched.observe("board", [int(r - now) for r in tb if r > now], sum(r <= now for r in tb),
                           complete=True)
        self.scanned_at["top"] = now
        self.clk.sleep(12)

    def learn_a_route(self, now):
        return False

    def home(self):
        self.clk.sleep(2)

    def identify_held(self):
        return FOODS[self.held] if self.held else None

    def go_up(self):
        self.clk.sleep(3)

    def snap(self):
        return None

    def finish_pending(self, *a, **k):
        return False

    def roll(self, wanted):
        self.clk.sleep(self.rng.uniform(20, 90))
        self.n["rolls"] += 1
        return self.rng.choice(sorted(wanted))

    def buy(self, food):
        self.held = food.key
        return True

    def collect(self):
        pass

    def trash(self, why):
        self.n["trashed"] += 1
        self.held = None
        self.clk.sleep(3)
        return True

    def _put(self, m, k, food):
        self.truth[m][k] = self.clk.t + food.cook_s
        self.held = None
        self.done[food.key] += 1
        return self.truth[m][k]

    def deliver(self, food):
        m = food.machine
        self.clk.sleep(8)
        free = [k for k in range(N) if self.truth[m][k] <= self.clk.t]
        if not self.mapped(m):
            if not free:
                raise NoFreeMachine(m)
            r = self._put(m, free[0], food)
            self.sched.started("board", r)
            return r
        tried = set()
        for _ in range(N):
            cand = [k for k in self.sched.free_machines(m) if k not in tried]
            if not cand:
                if self.sched.unknown_machines(m) and self.clk.t - self.scanned_at.get(m, 0) > 60:
                    self._read(m)
                    continue
                raise NoFreeMachine(m)
            k = cand[0]
            tried.add(k)
            self.clk.sleep(4)
            if self.faults and m == "pan" and k == 1 and self.truth[m][2] > self.clk.t:
                if not free:                    # the way ends at running pan 3: by sight instead
                    raise NoFreeMachine(m)
                r = self._put(m, self.rng.choice(free), food)
                self.sched.set_machine(m, k, r)
                self.rescan.add(m)
                return r
            if self.truth[m][k] > self.clk.t:
                self.sched.set_machine(m, k, self.truth[m][k])     # found running there
                continue
            others = [x for x in free if x != k]
            j = self.rng.choice(others) if others and self.rng.random() < 0.1 else k
            r = self._put(m, j, food)
            self.sched.set_machine(m, k, r)     # booked to k; the row read after it tells
            self.rescan.add(m)
            return r
        raise NoFreeMachine(m)


def simulate(tmp_path, monkeypatch, hours, seed, faults=False, noise=0.0, boards_mapped=False):
    rng = random.Random(seed)
    clk = Clock(T0)
    monkeypatch.setattr(B, "time", clk)
    monkeypatch.setattr(scheduler, "time", clk)
    cook = {f.machine: f.cook_s for f in FOODS.values()}
    truth = {m: [T0 + rng.uniform(-600, cook[m]) for _ in range(N)] for m in TYPES}
    sched = scheduler.Scheduler(str(tmp_path / f"sim{seed}.json"))
    for m in TYPES:
        sched.slots[m] = [None] * N
    game = FakeGame(sched, clk, rng, truth, faults, noise, boards_mapped)
    monkeypatch.setattr(B, "V", types.SimpleNamespace(holding_food=lambda fr: game.held is not None,
                                                      read_balance=lambda fr: 1e18))
    b = B.Bot.__new__(B.Bot)
    b.sched, b.game, b.T = sched, game, config.load()["timing"]
    b.cfg = {"collect_below": 0}
    b.args = types.SimpleNamespace(once=False)
    b.once_done, b.started_up = set(), True
    b.held_failures, b.held_retry_at = 0, 0.0
    b.not_before, b.fetch_blocks, b.confirmed = {}, {}, {}
    b.idle_until = lambda t: setattr(clk, "t", max(clk.t, t))
    for m in TYPES:
        game.scan(m)
    steps, idle, mismatches = [], 0.0, 0
    last = clk.t
    while clk.t < T0 + hours * 3600:
        t0 = clk.t
        steps.append(t0)
        try:
            b.step()
        except NoFreeMachine as e:
            b._no_free_machine(str(e))
        if b.holding != game.held:
            mismatches += 1
        if clk.t == t0:
            clk.sleep(1)
        idle += (clk.t - last) * sum(r <= clk.t for m in TYPES for r in truth[m])
        last = clk.t
    most, j = 0, 0
    for i, t in enumerate(steps):
        while t - steps[j] > 60:
            j += 1
        most = max(most, i - j + 1)
    share = {f.key: game.done[f.key] / (N * 3600 / f.cook_s * hours) for f in FOODS.values()}
    return types.SimpleNamespace(share=share, trashed=game.n["trashed"], most_per_min=most,
                                 idle=idle / (3 * N * hours * 3600), mismatches=mismatches)


@pytest.mark.parametrize("seed", [1, 2])
def test_true_readings_keep_every_machine_busy_without_trashing(tmp_path, monkeypatch, seed):
    r = simulate(tmp_path, monkeypatch, hours=12, seed=seed)
    assert min(r.share.values()) > 0.9, r.share
    assert r.trashed == 0 and r.mismatches == 0
    assert r.most_per_min <= 10 and r.idle < 0.1


@pytest.mark.parametrize("seed", [3, 4])
def test_a_route_to_a_neighbour_and_misreads_cause_no_loop(tmp_path, monkeypatch, seed):
    """The 2026-12-11 failure mode (a way that ends at a running neighbour), plus
    readings that are sometimes far too short: still no loop, little lost."""
    r = simulate(tmp_path, monkeypatch, hours=12, seed=seed, faults=True, noise=0.02)
    assert min(r.share.values()) > 0.85, r.share
    assert r.most_per_min <= 10 and r.mismatches == 0
    assert r.trashed <= 12


@pytest.mark.parametrize("seed", [5, 6])
def test_boards_told_apart_keep_every_machine_busy(tmp_path, monkeypatch, seed):
    """Boards with their own slots and routes (read from the arrival spot), like
    the rows: the same decisions keep all 15 machines busy."""
    r = simulate(tmp_path, monkeypatch, hours=12, seed=seed, boards_mapped=True)
    assert min(r.share.values()) > 0.9, r.share
    assert r.trashed == 0 and r.mismatches == 0
    assert r.most_per_min <= 10 and r.idle < 0.1
