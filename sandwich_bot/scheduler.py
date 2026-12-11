"""Machine timers per type, persisted to state.json (survives restarts).

Each machine type has N slots; a slot holds the epoch time the machine
becomes free (``ready_at``), or None when unknown. Unknown slots are treated
as "maybe free" so the bot will look at them; when a look finds nothing free,
they stay unknown but are not trusted for a while (``presume_busy``) -- no
made-up timer is ever stored.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date

from . import textmatch as tm
from .config import FOODS, Food


def _clock(s: float) -> str:
    """Seconds as a machine screen shows them: '5:24', '1:05:24'."""
    s = int(round(s))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"

MACHINES = ("toaster", "pan", "board")


class Scheduler:
    def __init__(self, path: str, n: int = 5, ready_margin_s: float = 3.0):
        self.path = path
        self.n = n
        self.margin = ready_margin_s
        self.slots: dict[str, list[float | None]] = {m: [None] * n for m in MACHINES}
        self.stats: dict = {"delivered": {k: 0 for k in FOODS}, "pulls": 0, "collects": 0,
                            "rescues": 0, "rejoins": 0, "purchase_windows": 0, "failures": 0}
        self.spend: dict[str, float] = {}
        self.learned: dict = {}            # e.g. hover offsets per machine
        self.skip_until: dict[str, float] = {m: 0.0 for m in MACHINES}   # unknowns not trusted before this
        # ready times of machines this bot started itself: exact, so a scan that
        # cannot see the machine (behind the sandwich tower or the flag) keeps them
        self.own: dict[str, list[float]] = {m: [] for m in MACHINES}
        self.on_save = None                # called after every save (the app's live status)
        self.load()

    # --------------------------------------------------------- persistence
    def load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path) as f:
                d = json.load(f)
        except Exception:
            return
        for m in MACHINES:
            s = d.get("slots", {}).get(m)
            if isinstance(s, list) and len(s) == self.n:
                self.slots[m] = s
        self.stats.update(d.get("stats", {}))
        self.spend = d.get("spend", {})
        self.learned = d.get("learned", {})
        for m in MACHINES:
            v = d.get("own", {}).get(m)
            if isinstance(v, list):
                self.own[m] = [float(x) for x in v][-self.n:]

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"slots": self.slots, "stats": self.stats, "spend": self.spend,
                       "learned": self.learned, "own": self.own, "saved_at": time.time()}, f, indent=1)
        os.replace(tmp, self.path)
        if self.on_save is not None:
            self.on_save()

    # -------------------------------------------------------------- queries
    def free_count(self, machine: str, now: float | None = None) -> int:
        now = now or time.time()
        return sum(1 for r in self.slots[machine] if r is not None and r + self.margin <= now)

    def unknown_count(self, machine: str, now: float | None = None) -> int:
        """Unknown slots worth a look (none while a recent look found nothing)."""
        now = now or time.time()
        if now < self.skip_until.get(machine, 0.0):
            return 0
        return sum(1 for r in self.slots[machine] if r is None)

    def wanted(self, now: float | None = None) -> list[Food]:
        """Foods worth fetching right now (a free or unknown machine), best first."""
        now = now or time.time()
        out = [f for f in FOODS.values()
               if self.free_count(f.machine, now) > 0 or self.unknown_count(f.machine, now) > 0]
        return sorted(out, key=lambda f: f.priority)

    def next_event(self, now: float | None = None, foods=None,
                   known_only: bool = False) -> tuple[float, Food] | None:
        """Earliest time a machine becomes free (or worth a look), and its food.
        ``known_only``: from timers actually read (an unknown machine's recheck
        time is not a time it frees up)."""
        now = now or time.time()
        best = None
        for f in sorted(foods if foods is not None else FOODS.values(), key=lambda f: f.priority):
            t = self.next_ready(f.machine, now, known_only)
            if t != float("inf") and (best is None or t < best[0]):
                best = (t, f)
        return best

    def next_ready(self, machine: str, now: float | None = None, known_only: bool = False) -> float:
        """When the next machine of this type frees up: now if one is free or
        unknown; an unknown that is not trusted yet counts from its recheck time.
        ``known_only``: read timers only (inf if there are none)."""
        now = now or time.time()
        s = self.slots[machine]
        cands = [r + self.margin for r in s if r is not None]
        if known_only:
            return max(now, min(cands)) if cands else float("inf")
        if any(r is None for r in s):
            cands.append(self.skip_until.get(machine, 0.0))
        return max(now, min(cands)) if cands else now

    # -------------------------------------------------------------- updates
    def started(self, machine: str, ready_at: float, now: float | None = None):
        """A machine of this type was just started; fill the best slot."""
        now = now or time.time()
        s = self.slots[machine]
        free = [i for i, r in enumerate(s) if r is not None and r + self.margin <= now]
        unk = [i for i, r in enumerate(s) if r is None]
        if free:
            i = min(free, key=lambda i: s[i])
        elif unk:
            i = unk[0]
        else:  # inconsistent (we thought all were busy): replace the earliest
            i = min(range(len(s)), key=lambda i: s[i])
        s[i] = ready_at
        self.own[machine] = ([r for r in self.own.get(machine, []) if r > now] + [ready_at])[-self.n:]
        self.save()

    def observe(self, machine: str, timers_s: list[int], free_signs: int, now: float | None = None,
                complete: bool = False):
        """Replace slots with what was read on screen.

        ``complete`` -- every machine of this type was visible, so slots not
        accounted for are unknown rather than kept from the old state.
        """
        now = now or time.time()
        if complete:
            self.slots[machine] = self._whole_view(machine, timers_s, free_signs, now)
            self.save()
            return
        timers = sorted(timers_s)[: self.n]
        frees = min(free_signs, self.n - len(timers))
        new: list[float | None] = [now + t for t in timers] + [now - self.margin] * frees
        # keep previously known values we did not contradict
        for r in sorted(r for r in self.slots[machine] if r is not None and r > now):
            if len(new) >= self.n:
                break
            if all(abs(r - x) > 20 for x in new if x is not None):
                new.append(r)
        new += [None] * (self.n - len(new))
        self.slots[machine] = new
        self.save()

    def _whole_view(self, machine: str, timers_s: list[int], free_signs: int, now: float) -> list:
        """Slots from a look at every machine of the type (the boards' full circle).

        Some may have been hidden from it: the machines started here that no reading
        matches keep their timers, as far as there is room. More readings than
        machines means one was counted twice (a screen seen from two sides, or
        misread), so the surest go first: readings of machines started here (one
        each), free signs (the most seen in one view), the other readings, and last
        the unread ones started here -- a remembered timer never displaces what a
        screen shows. Live (2026-12-11): a bogus '5:24' displaced a free board, and a
        kiwi fetched for it was trashed. A reading that is an unread one's timer with
        a digit lost ('5:24' of '1:05:24') is that machine. ``timers_s`` come in
        order of trust (the surest first): the other readings fill up in that order.
        """
        reads = [now + t for t in timers_s]
        matched, unread = [], []
        own = sorted(r for r in self.own.get(machine, []) if r > now)
        for r in own:
            near = [x for x in reads if abs(x - r) <= 60]
            if not near:
                unread.append(r)
                continue
            x = min(near, key=lambda x: abs(x - r))
            matched.append(x)
            # the same screen read again from another side, a digit off (live: '29:47'
            # and '29:40', '1:38:21' and '1:38:24' made four boards of two, and two free
            # ones went unseen): a second machine this close would be started here too
            others = [o for o in own if o != r]
            reads = [y for y in reads if y != x and not (
                abs(y - x) <= 20 and not any(abs(y - o) < abs(y - r) for o in others))]
        for r in list(unread):
            short = [x for x in reads if x < r and tm.misread_of(_clock(x - now), r - now)]
            if short:
                reads.remove(short[0])
                unread.remove(r)
                matched.append(r)
        busy = matched[: self.n]
        frees = min(free_signs, self.n - len(busy))
        for r in reads + unread:
            if len(busy) + frees >= self.n:
                break
            busy.append(r)
        new: list[float | None] = sorted(busy) + [now - self.margin] * frees
        return new + [None] * (self.n - len(new))

    # ------------------------------------------------- one machine at a time
    # Toasters and pans are tracked by position: slot k is the k-th machine of its
    # row as seen from its hub (left to right), so a timer read on a machine and
    # the machine the bot walks to are the same one.
    def set_machine(self, machine: str, k: int, ready_at: float | None, save: bool = True):
        """Machine k's state: busy until ``ready_at`` (a past time: free), or None (unknown)."""
        self.slots[machine][k] = ready_at
        if save:
            self.save()

    def free_machines(self, machine: str, now: float | None = None) -> list[int]:
        """Indexes of machines known to be free, the longest-free first."""
        now = now or time.time()
        s = self.slots[machine]
        free = [k for k, r in enumerate(s) if r is not None and r + self.margin <= now]
        return sorted(free, key=lambda k: s[k])

    def unknown_machines(self, machine: str) -> list[int]:
        return [k for k, r in enumerate(self.slots[machine]) if r is None]

    def next_machine(self, machine: str, now: float | None = None) -> tuple[int, float] | None:
        """The machine of this type that frees first (by a timer actually read) -> (k, time)."""
        now = now or time.time()
        known = [(max(now, r + self.margin), k) for k, r in enumerate(self.slots[machine]) if r is not None]
        if not known:
            return None
        t, k = min(known)
        return k, t

    def presume_busy(self, machine: str, recheck_s: float, now: float | None = None):
        """Looked but no free machine of this type was visible: what we took for
        free (an expired timer, perhaps a misread) becomes unknown, and unknowns
        are not trusted for ``recheck_s``."""
        now = now or time.time()
        s = self.slots[machine]
        for i, r in enumerate(s):
            if r is not None and r + self.margin <= now:
                s[i] = None
        self.skip_until[machine] = now + recheck_s
        self.save()

    # ----------------------------------------------------------- bookkeeping
    def count(self, key: str, food: str | None = None, n: int = 1):
        if food:
            self.stats["delivered"][food] = self.stats["delivered"].get(food, 0) + n
        else:
            self.stats[key] = self.stats.get(key, 0) + n
        self.save()

    def spent_today(self) -> float:
        return float(self.spend.get(date.today().isoformat(), 0.0))

    def add_spend(self, usd: float):
        k = date.today().isoformat()
        self.spend[k] = round(self.spend.get(k, 0.0) + usd, 6)
        self.save()

    def summary(self, now: float | None = None) -> str:
        now = now or time.time()
        parts = []
        for m in MACHINES:
            vals = []
            for r in self.slots[m]:
                if r is None:
                    vals.append("?")
                elif r + self.margin <= now:
                    vals.append("FREE")
                else:
                    vals.append(f"{int(r - now) // 60}m")
            parts.append(f"{m}: " + ",".join(vals))
        return " | ".join(parts)
