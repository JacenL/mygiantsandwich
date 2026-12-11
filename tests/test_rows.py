"""Machine rows: reading screens, matching them to machines, per-machine timers,
the standard-view check, and the capture gates (nothing done on non-Roblox frames)."""
import time
import types

import numpy as np
import pytest

from sandwich_bot import layout as L
from sandwich_bot import vision as V
from sandwich_bot.capture import Frame
from sandwich_bot.scheduler import Scheduler


@pytest.mark.parametrize("text,want", [
    ("INSERT FOOD", ("free", None, None)), ("INSERU", ("free", None, None)), ("RT FOOD", ("free", None, None)),
    ("HINSERT FOOD", ("free", None, None)), ("PLACE FOOD", ("free", None, None)), ("INSER]", ("free", None, None)),
    ("43:48", ("timer", 2628, None)), ("1:20:53", ("timer", 4853, None)),
    ("11733", ("timer", 4653, None)), ("1:2717", ("timer", 5237, None)), ("5713", ("timer", 3433, None)),
    ("CLICK LEVER", ("pending", None, "strudel")), ("CLCKLEVER", ("pending", None, "strudel")),
    ("K LEVER", ("pending", None, "strudel")), ("CLICK KNOB", ("pending", None, "raspberry")),
    ("CLICK KNIFE", ("pending", None, "kiwi")),
])
def test_classify_sign(text, want):
    assert V.classify_sign(text) == want


@pytest.mark.parametrize("text", ["Max Floors (2)", "$614.77B/s", "Collect", ":To", "Player's Sandwich", ""])
def test_not_a_machine_screen(text):
    assert V.classify_sign(text) is None


def _signs(xs, width=1000.0):
    return [V.MSign(x * width, 300, 30, "free", None, None, "INSERT FOOD") for x in xs]


EXP = [0.077, 0.242, 0.357, 0.455, 0.548]


def test_assign_row_exact_and_a_pan_beyond_the_row():
    got = V.assign_row(_signs([0.08, 0.24, 0.36, 0.45, 0.55, 0.626]), EXP, 1000.0)
    assert sorted(got) == [0, 1, 2, 3, 4]
    assert abs(got[4].x - 550) < 1                      # the pan at 0.626 is not taken for machine 5


def test_assign_row_shifted_view_and_a_missing_screen():
    # camera ~2 degrees off: everything 0.03 further right, machine 1's screen unread
    got = V.assign_row(_signs([0.272, 0.387, 0.485, 0.578, 0.656]), EXP, 1000.0)
    assert sorted(got) == [1, 2, 3, 4]
    assert abs(got[1].x - 272) < 1 and abs(got[4].x - 578) < 1


def test_assign_row_never_doubles_up():
    got = V.assign_row(_signs([0.24, 0.245, 0.36]), EXP, 1000.0)
    assert sorted(got) == [1, 2]


def test_hub_view_reads_the_whole_toaster_row(frame):
    fr = frame("hub_left_row")
    got = V.assign_row(V.machine_signs(fr, L.ROW_ROI, min_h=L.ROW_MIN_H), L.ROW_EXPECTED["toaster"], fr.W)
    kinds = {k: (s.kind, s.seconds, s.food) for k, s in got.items()}
    assert kinds == {0: ("pending", None, "strudel"), 1: ("timer", 2628, None), 2: ("free", None, None),
                     3: ("timer", 2960, None), 4: ("free", None, None)}


def test_prompt_text_is_not_a_machine_screen(frame):
    # 'Pull Lever' (white prompt text) must never count as a loaded toaster ('CLICK LEVER')
    fr = frame("after_home_1")
    assert not [s for s in V.machine_signs(fr, (0.0, 0.11, 0.885, 0.9)) if "pull" in s.text.lower()]


# -------------------------------------------------------------- per machine
def test_per_machine_states(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    now = 1000.0
    s.set_machine("toaster", 0, now + 600)
    s.set_machine("toaster", 2, now - 50)                 # free for a while
    s.set_machine("toaster", 4, now - 10)                 # just freed
    assert s.free_machines("toaster", now) == [2, 4]      # the longest-free first
    assert s.unknown_machines("toaster") == [1, 3]
    assert s.next_machine("toaster", now) == (2, now)
    s.set_machine("toaster", 2, now + 300)
    s.set_machine("toaster", 4, now + 200)
    assert s.next_machine("toaster", now) == (4, now + 200 + s.margin)
    assert Scheduler(str(tmp_path / "s.json")).slots["toaster"][0] == now + 600   # saved


# --------------------------------------------------------------- the view
def test_standard_view_passes(frame):
    from sandwich_bot.game import Game
    assert Game.view_off(frame("home_view_standard")) is None
    assert Game.view_off(frame("after_home_1")) is None


def test_zoomed_out_tilted_view_is_noticed(frame):
    from sandwich_bot.game import Game
    why = Game.view_off(frame("home_view_zoomed_out"))      # the public-server session's view
    assert why is not None and "tilted" in why


# ------------------------------------------------------------ capture gates
def test_hud_present_only_on_roblox_frames(frame):
    assert V.hud_present(frame("robux_window"))           # a dialog dims, never hides, the top bar
    assert V.hud_present(frame("after_home_1"))
    for val in (0, 128, 255):
        assert not V.hud_present(Frame(np.full((1964, 3024, 3), val, np.uint8)))


def test_right_drag_refuses_to_start_on_paid_buttons():
    from sandwich_bot.inputs import Controller, Inputs
    inp = Inputs(Controller(), (1512.0, 982.0), [[0.885, 0.15, 1.0, 0.75]], dry=True)
    with pytest.raises(ValueError):
        inp.right_drag(0, 50, at=(0.95, 0.5))
    inp.right_drag(0, 57, at=(0.70, 0.62))
    dy = sum(e[2] for e in inp.posted if e[0] == "rdrag")
    assert dy == 57                                        # whole-point steps add up exactly


# ---------------------------------------------------------- delivery choice
def _game(tmp_path):
    from sandwich_bot import config
    from sandwich_bot.game import Game
    from sandwich_bot.inputs import Controller, Inputs
    cfg = config.load()
    gm = Game(cfg, Inputs(Controller(), (1512.0, 982.0), cfg["screen"]["no_click"], dry=True),
              Controller(), Scheduler(str(tmp_path / "s.json")), {})
    gm.home = lambda *a, **k: None          # at the lever, camera squared precisely
    gm._yaw_drag = 0
    return gm


def test_deliver_row_skips_a_machine_found_running(tmp_path):
    from sandwich_bot.config import FOODS
    from sandwich_bot.game import MachineBusy
    gm = _game(tmp_path)
    now = __import__("time").time()
    for k in range(5):
        gm.sched.set_machine("toaster", k, now + 3000)
    gm.sched.set_machine("toaster", 1, now - 100)          # free (so it thinks)
    gm.sched.set_machine("toaster", 3, now - 50)           # free
    tried = []

    def deliver_to(food, k):
        tried.append(k)
        if k == 1:
            gm.sched.set_machine("toaster", 1, now + 900)  # its timer was read on arrival
            raise MachineBusy("toaster")
        return now + 5400
    gm.deliver_to = deliver_to
    assert gm.deliver_row(FOODS["strudel"]) == now + 5400
    assert tried == [1, 3]                                  # the longest-free first, then the next


def test_deliver_row_reads_the_row_before_giving_up(tmp_path):
    import pytest as _pytest
    from sandwich_bot.config import FOODS
    from sandwich_bot.game import NoFreeMachine
    gm = _game(tmp_path)
    now = __import__("time").time()
    for k in range(4):
        gm.sched.set_machine("pan", k, now + 3000)          # pan 5 never read
    scans = []

    def scan_row(m):
        scans.append(m)
        gm.scanned_at[m] = __import__("time").time()
        gm.sched.set_machine("pan", 4, now + 2000)          # it was running too
    gm.scan_row = scan_row
    with _pytest.raises(NoFreeMachine):
        gm.deliver_row(FOODS["raspberry"])
    assert scans == ["pan"]                                 # looked once, then gave up


@pytest.mark.parametrize("name,glows", [
    ("rasp_insert_prompt", True), ("old_strudel_insert", True), ("strudel_insert_prompt", True),
    ("rasp_at_toaster_insert", False),     # raspberry held at a toaster: 'Insert' shows, nothing glows
])
def test_insert_only_where_the_machine_glows(frame, name, glows):
    from sandwich_bot import config
    fr = frame(name)
    p = V.find_prompt(fr)
    assert p is not None and p.action == "Insert"
    assert V.glow_at(fr, config.load(), p.x, p.y) is glows


@pytest.mark.parametrize("name,want", [
    ("hub_left_row", {0: "CLICK LEVER", 1: "43:48", 2: "INSERT FOOD", 3: "49:20", 4: "INSERT FOOD"}),
    # the hub ~2 studs off (camera squared only roughly): toaster 1 cut off at the edge,
    # pan 1 peeking out by the sandwich -- never matched one machine over
    ("hub_left_row_shifted", {1: "INSERT FOOD", 2: "INSERT FOOD", 3: "4:21", 4: "INSERT FOOD"}),
    ("hub_left_row_shifted2", {1: "INSERT FOOD", 2: "INSERT FOOD", 3: "INSERT FOOD", 4: "INSERT FOOD"}),
])
def test_read_row_never_slips_a_machine(frame, tmp_path, name, want):
    gm = _game(tmp_path)
    got = gm.read_row("toaster", frame(name))
    assert {k: s.text for k, s in got.items()} == want


def test_read_row_pans_ignore_toasters(frame, tmp_path):
    gm = _game(tmp_path)
    got = gm.read_row("pan", frame("hub_right_row"))
    assert sorted(got) == [0, 1, 2, 3, 4] and all(s.kind == "free" for s in got.values())


def test_toaster_and_pan_screens_told_apart(frame):
    fr = frame("hub_left_row")
    kinds = [(round(s.x / fr.W, 2), V.is_toaster_screen(fr, s)) for s in V.machine_signs(fr, L.ROW_ROI, L.ROW_MIN_H)]
    assert kinds[:5] == [(x, True) for x, _ in kinds[:5]] and kinds[5][1] is False   # the 6th is pan 1


def test_unsquared_camera_delivers_by_sight(tmp_path):
    """Held food hides the plate after a restart: no route is walked with a camera
    that may be degrees off; the food goes in by sight and the row is read later."""
    from sandwich_bot.config import FOODS
    gm = _game(tmp_path)
    gm._yaw_drag = None
    now = __import__("time").time()
    for k in range(5):
        gm.sched.set_machine("toaster", k, now - 10)
    gm.deliver_to = lambda food, k: (_ for _ in ()).throw(AssertionError("no route without a squared camera"))
    gm._deliver_by_sight = lambda food: now + 5400
    assert gm.deliver_row(FOODS["strudel"]) == now + 5400
    assert "toaster" in gm.rescan
    assert gm.sched.learned.get("route_fails", {}) == {}     # not the route's fault


def test_pan_row_with_running_pans(frame, tmp_path):
    gm = _game(tmp_path)
    got = gm.read_row("pan", frame("hub_right_row_busy"))
    assert {k: s.text for k, s in got.items()} == {0: "INSERT FOOD", 1: "157:51", 2: "INSERT FOOD",
                                                   3: "158:43", 4: "1:44:18"}
    assert got[1].seconds == 1 * 3600 + 57 * 60 + 51          # '1:57:51' read without its first colon


def test_deliver_row_prefers_a_machine_with_a_route(tmp_path):
    from sandwich_bot.config import FOODS
    gm = _game(tmp_path)
    now = __import__("time").time()
    for k in range(5):
        gm.sched.set_machine("toaster", k, now + 3000)
    gm.sched.set_machine("toaster", 1, now - 100)          # free the longest, no route
    gm.sched.set_machine("toaster", 3, now - 50)           # free, route learned
    gm._routes("toaster")["3"] = {"turn_pts": 120, "walk": 0.8}
    tried = []
    gm.deliver_to = lambda food, k: tried.append(k) or now + 5400
    gm.deliver_row(FOODS["strudel"])
    assert tried == [3]


def test_no_route_yet_is_not_a_route_failure(tmp_path):
    """Holding food, with no route learned: find a free machine by sight from beside
    the row -- without counting it against that machine (routes are learned later,
    empty-handed; two failures would stop that for good)."""
    from sandwich_bot.config import FOODS
    gm = _game(tmp_path)
    now = __import__("time").time()
    gm.to_hub = lambda m: True
    gm.go_to_machine = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no route to walk"))
    gm._deliver_by_sight = lambda food: now + 7200
    assert gm.deliver_to(FOODS["raspberry"], 2) == now + 7200
    assert gm.sched.learned.get("route_fails", {}) == {}
    assert "pan" in gm.rescan                              # which pan got it: read the row again


def test_a_route_that_misses_twice_in_a_row_is_dropped_and_counted(tmp_path):
    """Once can be the walk's spread (the hub spot varies by a stud or so; live, a
    replay of toaster 2's route ended at a neighbour once): the route is kept. A
    second miss in a row drops it, and counts against learning it again."""
    from sandwich_bot.config import FOODS
    gm = _game(tmp_path)
    now = __import__("time").time()
    gm._routes("pan")["2"] = {"turn_pts": 300, "walk": 1.1}
    gm.go_to_machine = lambda *a, **k: (None, None)        # the walk ended at no prompt
    gm._deliver_by_sight = lambda food: now + 7200
    gm.deliver_to(FOODS["raspberry"], 2)
    assert gm._routes("pan")["2"]["fail"] == 1 and not gm.sched.learned.get("route_fails")
    gm.deliver_to(FOODS["raspberry"], 2)
    assert "2" not in gm._routes("pan")
    assert gm.sched.learned["route_fails"] == {"pan2": 1}
    # a delivery the row read confirms clears a miss
    gm._routes("pan")["3"] = {"turn_pts": 350, "walk": 1.2, "fail": 1}
    gm._last_delivery = {"m": "pan", "k": 3, "ready_at": now + 7190, "route": True, "t": now}
    gm._check_delivery("pan", {3: _sign("timer", 7188, "1:59:48")}, now)
    assert gm._routes("pan")["3"]["fail"] == 0



def test_an_unread_screen_is_not_a_route_failure(tmp_path, monkeypatch):
    """Live: toaster 2's screen went unread from the hub once (the next try worked).
    No walk happened, so it is not the route's fault: not counted (two strikes stop
    learning for good) -- and that machine waits a while (never tried over and over)."""
    import numpy as np
    from sandwich_bot.capture import Frame
    gm = _game(tmp_path)
    now = __import__("time").time()
    for k in range(5):
        gm.sched.set_machine("toaster", k, now + 3000 + 200 * k)
        gm.sched.set_machine("pan", k, now + 3000 + 200 * k)
    gm.yaw_precise = lambda: True
    gm.to_hub = lambda m: True
    gm.snap = lambda: Frame(np.zeros((40, 60, 3), np.uint8))
    monkeypatch.setattr(V, "holding_food", lambda fr: False)
    faced = []
    gm._face_row_machine = lambda m, k, running=False: faced.append((m, k))   # -> None: not read
    assert gm.learn_a_route(now)
    assert faced == [("toaster", 0)]
    assert gm.sched.learned.get("route_fails", {}) == {}
    assert gm.learn_a_route(now) and faced[-1] == ("toaster", 1)  # the next one, not the same
    # a walk that ends at no prompt: a failed try, tried again later (10, 20, 40 min)
    gm._face_row_machine = lambda m, k, running=False: 0
    gm._learn_walk = lambda m, k, ref: (None, "no prompt within 3.5s")
    assert gm.learn_a_route(now)
    assert gm.sched.learned["learn_fails"] == {"toaster2": 1} and not gm.sched.learned.get("route_fails")
    assert gm.learn_a_route(now) and gm.sched.learned["learn_fails"] == {"toaster2": 1, "toaster3": 1}
    # ten minutes on, the unread ones and the failed ones are tried again
    assert gm.learn_a_route(now + 601) and gm.sched.learned["learn_fails"]["toaster0"] == 1


def test_a_machine_that_fails_learning_is_tried_less_often_then_left_to_sight(tmp_path, monkeypatch):
    """Learning takes idle time only, and fails now and then by the walk's spread
    alone (live, toasters 2 and 3 each worked at the next try): a failed machine
    waits 10, 20, then 40 min, and is left to sight after LEARN_TRIES failures."""
    gm = _game(tmp_path)
    now = time.time()
    for k in range(5):
        gm.sched.set_machine("toaster", k, now + 30000 + 200 * k)
        gm.sched.set_machine("pan", k, now + 30000 + 200 * k)
        if k:
            gm._routes("toaster")[str(k)] = {"turn_pts": 0, "walk": 1.0}
        gm._routes("pan")[str(k)] = {"turn_pts": 0, "walk": 1.0}
    gm.yaw_precise = lambda: True
    gm.to_hub = lambda m: True
    gm.home = lambda: None
    gm.snap = lambda: Frame(np.zeros((40, 60, 3), np.uint8))
    monkeypatch.setattr(V, "holding_food", lambda fr: False)
    gm._face_row_machine = lambda m, k, running=False: 0
    walks = []
    gm._learn_walk = lambda m, k, ref: walks.append(k) or (None, "no prompt within 3.5s")
    t = now
    for wait in (600, 1200, 2400):
        assert gm.learn_a_route(t) and not gm.learn_a_route(t + wait - 5)
        t += wait + 1
    assert gm.learn_a_route(t) and gm.sched.learned["learn_fails"] == {"toaster0": L.LEARN_TRIES}
    assert not gm.learn_a_route(t + 10 ** 6) and len(walks) == L.LEARN_TRIES
    # a machine learned at last starts afresh
    gm.sched.learned["learn_fails"]["toaster0"] = 2
    gm._learn_later.clear()
    gm._learn_walk = lambda m, k, ref: (1.0, "test")
    gm._prompt_is = lambda *a, **k: "own"
    gm.inp.hold = lambda keys, s: None
    gm.yaw_drag = lambda pts, f=None: None
    gm.guard = lambda f=None: Frame(np.zeros((40, 60, 3), np.uint8))
    monkeypatch.setattr(V, "find_prompt", lambda f: _finish())
    assert gm.learn_a_route(t) and "0" in gm._routes("toaster")
    assert "toaster0" not in gm.sched.learned["learn_fails"]


# ------------------------------------------- whose machine is at a route's end
def _finish():
    return V.Prompt(action=None, raw="Finish Food", obj="Toaster Strudel", x=750, y=500, score=0.9)


def _sign(kind, seconds=None, text=""):
    return V.MSign(x=756.0, y=300.0, h=40.0, kind=kind, seconds=seconds, food=None, text=text)


def _route_end(tmp_path, monkeypatch, sign, glow=False):
    """A strudel held, toaster 3 (k=2) read free from the hub, toaster 4 running
    for 65 min; the route to toaster 3 ends at a 'Finish Food' prompt with
    ``sign`` the screen it floats by."""
    gm = _game(tmp_path)
    now = time.time()
    for k, left in enumerate((4000, 4500, -60, 3900, 4200)):
        gm.sched.set_machine("toaster", k, now + left)
    gm._routes("toaster")["2"] = {"turn_pts": -226, "walk": 1.955}
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    gm.go_to_machine = lambda m, k: (fr, _finish())
    # the screen the prompt floats by (or none readable)
    monkeypatch.setattr(V, "machine_signs", lambda f, roi, min_h=0.0: [sign] if sign else [])
    monkeypatch.setattr(V, "machine_targets", lambda f, m, cfg, unsigned_ok=False: ["glow"] if glow else [])
    by_sight = []
    gm._deliver_by_sight = lambda food: by_sight.append(food.key) or now + 5400
    return gm, now, by_sight


def test_a_free_screen_behind_a_running_neighbours_prompt_is_not_running(tmp_path, monkeypatch):
    """Live (2026-12-11): toaster 3's route ended where toaster 4's 'Finish Food'
    showed while toaster 3's own screen said INSERT FOOD. Taken as 'toaster 3 is
    running', it stayed empty for hours and strudels were trashed. Now the route
    is dropped and the strudel goes into the free one by sight."""
    from sandwich_bot.config import FOODS
    gm, now, by_sight = _route_end(tmp_path, monkeypatch, _sign("free", text="INSERT FOOD"))
    gm._routes("toaster")["2"]["fail"] = 1                   # (missed before: dropped now)
    assert gm.deliver_to(FOODS["strudel"], 2) == now + 5400
    assert by_sight == ["strudel"]
    assert "2" not in gm._routes("toaster") and gm.sched.learned["route_fails"] == {"toaster2": 1}
    assert gm.sched.slots["toaster"][2] == now + 5400       # booked to it until the row is read
    assert "toaster" in gm.rescan


def test_a_neighbours_timer_at_the_route_end_means_the_route_leads_there(tmp_path, monkeypatch):
    """Live: the routes to pans 2 and 3 both ended at pan 4 and read its timer;
    pans 2 and 3 were marked running with it and left empty."""
    from sandwich_bot.config import FOODS
    gm, now, by_sight = _route_end(tmp_path, monkeypatch, _sign("timer", 3900 - 20, "1:04:40"))
    gm.deliver_to(FOODS["strudel"], 2)
    assert by_sight == ["strudel"] and gm._routes("toaster")["2"]["fail"] == 1     # missed once
    gm.deliver_to(FOODS["strudel"], 2)
    assert gm.sched.learned["route_fails"] == {"toaster2": 1} and "2" not in gm._routes("toaster")
    assert gm.sched.slots["toaster"][3] == now + 3900       # the neighbour's timer stays its own


def test_its_own_timer_at_the_route_end_means_it_is_running(tmp_path, monkeypatch):
    from sandwich_bot.config import FOODS
    from sandwich_bot.game import MachineBusy
    gm, now, by_sight = _route_end(tmp_path, monkeypatch, _sign("timer", 5000, "1:23:20"))
    with pytest.raises(MachineBusy):
        gm.deliver_to(FOODS["strudel"], 2)
    assert by_sight == [] and gm.sched.slots["toaster"][2] == now + 5000
    assert "2" in gm._routes("toaster") and not gm.sched.learned.get("route_fails")


def test_running_but_an_empty_one_glows_nearby(tmp_path, monkeypatch):
    """k runs after all, but an empty toaster glows in view: it gets the food (by
    sight), k keeps its timer and its route, and the food is booked elsewhere."""
    from sandwich_bot.config import FOODS
    gm, now, by_sight = _route_end(tmp_path, monkeypatch, _sign("timer", 5000, "1:23:20"), glow=True)
    gm.deliver_to(FOODS["strudel"], 2)
    assert by_sight == ["strudel"] and "2" in gm._routes("toaster")
    assert gm.sched.slots["toaster"][2] == now + 5000
    assert not gm.sched.learned.get("route_fails")


def test_a_delivery_that_went_to_a_neighbour_drops_the_route(tmp_path):
    """Live: 'started in toaster 3', and the next read showed toaster 3 free and
    toaster 4 at 89 min. The row is read right after each delivery: the route that
    led to the neighbour is dropped."""
    gm = _game(tmp_path)
    now = time.time()
    gm._routes("toaster")["2"] = {"turn_pts": -226, "walk": 1.955, "fail": 1}    # missed before
    gm._last_delivery = {"m": "toaster", "k": 2, "ready_at": now + 5390, "route": True, "t": now}
    got = {2: _sign("free", text="INSERT FOOD"), 3: _sign("timer", 5385, "1:29:45")}
    gm._check_delivery("toaster", got, now)
    assert "2" not in gm._routes("toaster") and gm.sched.learned["route_fails"] == {"toaster2": 1}
    assert gm._last_delivery is None
    # where it was meant to go: nothing to do
    gm._routes("toaster")["1"] = {"turn_pts": -427, "walk": 1.6}
    gm._last_delivery = {"m": "toaster", "k": 1, "ready_at": now + 5390, "route": True, "t": now}
    gm._check_delivery("toaster", {1: _sign("timer", 5388, "1:29:48")}, now)
    assert "1" in gm._routes("toaster") and gm.sched.learned["route_fails"] == {"toaster2": 1}


def test_a_delivery_read_back_with_a_digit_lost_is_confirmed(tmp_path):
    """Live (2026-12-11 17:57): the row read after a strudel went into toaster 1 by
    its route showed '29:47' for 1:29:47. That is toaster 1 taking it (its route
    worked), not 'no machine shows the food'."""
    gm = _game(tmp_path)
    now = time.time()
    gm._routes("toaster")["0"] = {"turn_pts": -664, "walk": 0.944, "fail": 1}
    gm._last_delivery = {"m": "toaster", "k": 0, "ready_at": now + 5387, "route": True, "t": now}
    gm._check_delivery("toaster", {0: _sign("timer", 1787, "29:47"), 1: _sign("free", text="INSERT FOOD")}, now)
    assert gm._routes("toaster")["0"]["fail"] == 0 and not gm.sched.learned.get("route_fails")
    # but if a neighbour shows the new timer itself, it went there
    gm._last_delivery = {"m": "toaster", "k": 0, "ready_at": now + 5387, "route": True, "t": now}
    gm._check_delivery("toaster", {0: _sign("timer", 1787, "29:47"), 1: _sign("timer", 5385, "1:29:45")}, now)
    assert gm._routes("toaster")["0"]["fail"] == 1


def test_a_neighbour_seen_taking_the_food_is_one_miss_not_two(tmp_path, monkeypatch):
    """The loaded machine's CLICK sign off to the side counts a miss at once; the
    row read that follows shows the same thing and must not count it again (two
    misses would drop the route over one trip)."""
    from sandwich_bot.config import FOODS
    gm, now, _ = _route_end(tmp_path, monkeypatch, None)
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    gm.go_to_machine = lambda m, k: (fr, _prompt_at(0.45, 0.5, raw="Insert"))
    monkeypatch.setattr(V, "glow_at", lambda f, cfg, x, y: True)
    monkeypatch.setattr(V, "holding_food", lambda f: False)
    gm.press_e = lambda *a, **k: True
    gm.snap = lambda: fr
    gm.sleep = lambda s: None
    gm._find_sign = lambda f, text: types.SimpleNamespace(cx=0.85 * 1512)
    gm.activate = lambda food: now + 5400
    gm.deliver_to(FOODS["strudel"], 2)
    assert gm._routes("toaster")["2"]["fail"] == 1
    gm._check_delivery("toaster", {2: _sign("free", text="INSERT FOOD"), 3: _sign("timer", 5398, "1:29:58")}, now)
    assert gm._routes("toaster")["2"]["fail"] == 1 and not gm.sched.learned.get("route_fails")


def test_a_hidden_screen_at_the_route_end_is_running_until_the_row_says_free(tmp_path, monkeypatch):
    """At a route's end the machine's screen is often hidden behind the character
    and the food. Its 'Finish Food' prompt then means k runs -- until the row read
    right after shows k free: then the prompt was a neighbour's, and the route goes."""
    from sandwich_bot.config import FOODS
    from sandwich_bot.game import MachineBusy
    gm, now, by_sight = _route_end(tmp_path, monkeypatch, None)
    gm._routes("toaster")["2"]["fail"] = 1                   # missed before
    with pytest.raises(MachineBusy):
        gm.deliver_to(FOODS["strudel"], 2)
    assert by_sight == [] and gm.sched.slots["toaster"][2] > now + 500    # running, for now
    assert "toaster" in gm.rescan and "2" in gm._routes("toaster")
    gm._take_row("toaster", {2: _sign("free", text="INSERT FOOD"), 3: _sign("timer", 3890, "1:04:50")}, time.time())
    assert "2" not in gm._routes("toaster") and gm.sched.learned["route_fails"] == {"toaster2": 1}
    # running after all: the route stays
    (tmp_path / "b").mkdir()
    gm, now, by_sight = _route_end(tmp_path / "b", monkeypatch, None)
    with pytest.raises(MachineBusy):
        gm.deliver_to(FOODS["strudel"], 2)
    gm._take_row("toaster", {2: _sign("timer", 5000, "1:23:20")}, time.time())
    assert "2" in gm._routes("toaster") and not gm.sched.learned.get("route_fails")


def _at(x, y, kind="timer", seconds=3000, text="50:00"):
    """A machine screen at (x, y) as fractions of a 1512x982 frame."""
    return V.MSign(x=x * 1512, y=y * 982, h=40.0, kind=kind, seconds=seconds, food=None, text=text)


def _prompt_at(x, y, raw="Finish Food"):
    return V.Prompt(action="Insert" if raw == "Insert" else None, raw=raw, obj="", x=int(x * 1512),
                    y=int(y * 982), score=0.9)


def test_a_prompt_belongs_to_the_first_screen_right_of_it():
    """Measured live at the ends of walks (2026-12-11): a machine's screen is the
    first one right of its prompt's E key -- toasters +0.05..0.10 of the width,
    pans +0.04..0.19 (their screens stand on the counter behind them)."""
    from sandwich_bot.game import prompt_owner
    fr = Frame(np.zeros((982, 1512, 3), np.uint8))
    t3, t4 = _at(0.37, 0.55, text="1:04:32"), _at(0.71, 0.50, text="11:07")
    assert prompt_owner(fr, _prompt_at(0.31, 0.38), [t3, t4]) == (t3, False)      # toaster 3's
    t3, t4 = _at(0.30, 0.55, text="1:04:31"), _at(0.74, 0.50, text="11:06")
    assert prompt_owner(fr, _prompt_at(0.62, 0.38), [t3, t4]) == (t4, False)      # slid on: toaster 4's
    knob, p5 = _at(0.49, 0.35, "pending", None, "CLICK KNOB"), _at(0.81, 0.37, text="1:55:07")
    assert prompt_owner(fr, _prompt_at(0.767, 0.546), [knob, p5]) == (p5, False)  # a pan's
    # walking at pan 3: its prompt over the pan, its screen far right on the counter
    p1, p2, p3, t5 = (_at(0.37, 0.32, text="1:19:09"), _at(0.52, 0.33, text="1:14:15"),
                      _at(0.77, 0.36, text="1:12:57"), _at(0.10, 0.38, text="55:19"))
    assert prompt_owner(fr, _prompt_at(0.584, 0.46), [t5, p1, p2, p3]) == (p3, False)
    p1, p2, p3 = _at(0.35, 0.33, text="1:19:08"), _at(0.53, 0.34, text="1:14:14"), _at(0.82, 0.37, text="1:12:56")
    assert prompt_owner(fr, _prompt_at(0.40, 0.445), [p1, p2, p3]) == (p2, False)  # walked on: pan 2's
    # its own screen hidden behind the character: nothing near
    assert prompt_owner(fr, _prompt_at(0.40, 0.37), [_at(0.75, 0.44)]) == (None, False)
    # two screens about as near: not to be told
    assert prompt_owner(fr, _prompt_at(0.40, 0.37), [_at(0.45, 0.5), _at(0.49, 0.5)]) == (None, True)


def test_whose_prompt_shows_on_a_learning_walk(tmp_path, monkeypatch):
    gm = _game(tmp_path)
    now = time.time()
    ref = now + 3000                                       # k's timer, just read from the hub
    gm.sched.set_machine("toaster", 2, ref)
    gm.sched.set_machine("toaster", 3, now + 4000)         # a neighbour's, known too
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    signs = []
    monkeypatch.setattr(V, "machine_signs", lambda f, roi, min_h=0.0: signs)

    def state(p, *seen):
        signs[:] = seen
        monkeypatch.setattr(V, "find_prompt", lambda f: p)
        return gm._prompt_is("toaster", 2, ref, fr)
    assert state(None) == "none"
    assert state(_prompt_at(0.43, 0.37, "Insert")) == "none"            # not a running machine's
    assert state(_prompt_at(0.31, 0.38), _at(0.37, 0.55, seconds=3004)) == "own"
    assert state(_prompt_at(0.31, 0.38), _at(0.37, 0.55, seconds=4000)) == "other"
    assert state(_prompt_at(0.31, 0.38), _at(0.37, 0.55, "free", None, "INSERT FOOD")) == "other"
    # in the middle, its screen hidden behind the character
    assert state(_prompt_at(0.43, 0.37), _at(0.75, 0.44, seconds=4000)) == "hidden"
    # ... but k's screen is in view elsewhere: the prompt is not k's
    assert state(_prompt_at(0.43, 0.37), _at(0.06, 0.61, seconds=3001)) == "other"
    # its own screen half hidden and read wrong (live: '2:06', '315' for 31:5x)
    assert state(_prompt_at(0.40, 0.37), _at(0.47, 0.55, seconds=126, text="2:06")) == "hidden"
    assert state(_prompt_at(0.40, 0.37), _at(0.47, 0.55, seconds=4003)) == "other"
    # off to the side with no screen by it (the walk slid past toward the wall)
    assert state(_prompt_at(0.83, 0.52)) == "other"
    assert state(_prompt_at(0.40, 0.37), _at(0.45, 0.5, seconds=3000), _at(0.49, 0.5, seconds=4000)) == "other"


def test_the_middle_of_its_own_prompts_stretch_is_kept():
    from sandwich_bot.game import learn_zone
    # live, toaster 3: a prompt at 1.0 s, hidden, hidden, its own, then toaster 4's --
    # the hidden ones before its own may be a neighbour's: from its first own on
    z = learn_zone(1.0, [(1.28, "hidden"), (1.38, "hidden"), (1.48, "own"), (1.58, "other")])
    assert z == pytest.approx((1.43, 1.53, 1.48))
    # live, toaster 5: toaster 4's prompt, 0.4 s of hidden screens, then its own
    z = learn_zone(1.41, [(1.55, "other"), (1.65, "hidden"), (1.75, "hidden"), (2.05, "hidden"),
                          (2.15, "own"), (2.25, "own"), (2.35, "hidden"), (2.65, "own"), (2.75, "other")])
    assert z == pytest.approx((2.10, 2.70, 2.40))
    # hidden ones after its last own: to halfway past it
    z = learn_zone(1.0, [(1.1, "own"), (1.2, "hidden"), (1.3, "other")])
    assert z == pytest.approx((1.0, 1.15, 1.075))
    # a neighbour's prompt first (pans passed on the way)
    z = learn_zone(1.1, [(1.2, "other"), (1.3, "other"), (1.4, "own"), (1.5, "own"), (1.6, "none")])
    assert z == pytest.approx((1.35, 1.55, 1.45))
    # a hidden one with no own around it is not k's
    z = learn_zone(0.9, [(1.0, "hidden"), (1.1, "other"), (1.2, "own"), (1.3, "other")])
    assert z == pytest.approx((1.15, 1.25, 1.2))
    assert learn_zone(0.9, [(1.0, "hidden"), (1.1, "none")]) is None
    assert learn_zone(0.9, [(1.0, "own"), (1.1, "own")]) == pytest.approx((0.9, 1.1, 1.0))   # still its own


@pytest.mark.parametrize("states,holds,kept", [
    (["other"], [1.25], None),                               # the walk itself ends elsewhere
    (["own", "hidden"], [1.25, 1.31], 1.25),                 # and a little further too: kept
    (["hidden", "other", "own"], [1.25, 1.31, 1.22], 1.22),  # further ends at the next: shortened
    (["own", "other", "other"], [1.25, 1.31, 1.22], None),
])
def test_a_learned_route_is_kept_only_if_replays_end_at_its_own_prompt(tmp_path, monkeypatch, states, holds, kept):
    """Live, toaster 2: its prompt showed to 1.20 s walking in steps, but a walk of
    1.10 s in one go ended at toaster 3's once in two. The learned walk is replayed
    from the hub, and a little further too; a walk is kept only where they end at
    the machine's own prompt."""
    gm = _game(tmp_path)
    now = time.time()
    for k, left in enumerate((1000, 2000, 3000, 4000, 5000)):
        gm.sched.set_machine("pan", k, now + left)
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    gm.to_hub = lambda m: True
    gm.snap = lambda: fr
    gm.guard = lambda f=None: fr
    gm.yaw_drag = lambda pts, f=None: None
    held = []
    gm.inp.hold = lambda keys, s: held.append(round(s, 2))
    monkeypatch.setattr(V, "holding_food", lambda f: False)
    monkeypatch.setattr(V, "find_prompt", lambda f: _finish())
    gm._face_row_machine = lambda m, k, running=False: 200
    gm._learn_walk = lambda m, k, ref: (1.25, "test")
    it = iter(states)
    gm._prompt_is = lambda m, k, ref, f, p=None: next(it)
    gm.go_to_machine("pan", 2)
    assert held == holds
    if kept is None:
        assert "2" not in gm._routes("pan")
    else:
        assert gm._routes("pan")["2"] == {"turn_pts": 200, "walk": kept}


def test_a_route_stopped_before_its_replays_are_done_is_not_kept(tmp_path, monkeypatch):
    """Live: the bot was stopped during a replay; the walk being replayed (stored
    only to replay it) was saved with the state and would have been used unchecked."""
    from sandwich_bot.inputs import Stopped
    gm = _game(tmp_path)
    now = time.time()
    for k, left in enumerate((1000, 2000, 3000, 4000, 5000)):
        gm.sched.set_machine("pan", k, now + left)
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    gm.to_hub = lambda m: True
    gm.snap = lambda: fr
    gm.yaw_drag = lambda pts, f=None: None
    monkeypatch.setattr(V, "holding_food", lambda f: False)
    gm._face_row_machine = lambda m, k, running=False: 200

    def stop(*a):
        raise Stopped("user stop")
    gm.inp.hold = stop
    gm._learn_walk = lambda m, k, ref: (1.25, "test")
    with pytest.raises(Stopped):
        gm.go_to_machine("pan", 2)
    assert "2" not in gm._routes("pan")


def test_learning_skips_a_machine_whose_timer_a_neighbour_shares(tmp_path, monkeypatch):
    """Two machines started within seconds show the same time: whose screen is
    whose cannot be told, so neither is learned until one of them changes."""
    gm = _game(tmp_path)
    now = time.time()
    for k, left in enumerate((3000, 3030, 4000, 5000, 6000)):
        gm.sched.set_machine("toaster", k, now + left)
    gm.yaw_precise = lambda: True
    gm.to_hub = lambda m: True
    gm.snap = lambda: Frame(np.zeros((40, 60, 3), np.uint8))
    monkeypatch.setattr(V, "holding_food", lambda fr: False)
    faced = []
    gm._face_row_machine = lambda m, k, running=False: faced.append((m, k))
    assert gm.learn_a_route(now) and faced == [("toaster", 2)]


def test_a_timer_misread_short_keeps_the_known_one(tmp_path):
    """Live: pan 4 at 21 min was read '2:xx' once; the bot then trashed a strudel
    to fetch raspberry for it. A reading that is just a lost digit of the known
    timer is not taken; a real change is."""
    gm = _game(tmp_path)
    now = time.time()
    gm.sched.set_machine("pan", 3, now + 21 * 60 + 32)
    gm.apply_row("pan", {3: _sign("timer", 2 * 60 + 32, "2:32")}, now)
    assert gm.sched.slots["pan"][3] == now + 21 * 60 + 32
    gm.apply_row("pan", {3: _sign("timer", 7 * 60, "7:00")}, now)      # not a lost digit: taken
    assert gm.sched.slots["pan"][3] == now + 7 * 60
    gm.apply_row("pan", {3: _sign("free", text="INSERT FOOD")}, now)    # free is always taken
    assert gm.sched.slots["pan"][3] < now


def test_routes_from_before_the_identity_check_are_learned_again(tmp_path):
    from sandwich_bot import config
    from sandwich_bot.game import ROUTES_VERSION, Game
    from sandwich_bot.inputs import Controller, Inputs
    cfg = config.load()
    s = Scheduler(str(tmp_path / "s.json"))
    s.learned["routes"] = {"pan": {"2": {"turn_pts": 200, "walk": 0.55}}}
    s.learned["route_fails"] = {"pan0": 2}
    Game(cfg, Inputs(Controller(), (1512.0, 982.0), cfg["screen"]["no_click"], dry=True), Controller(), s, {})
    assert "routes" not in s.learned and "route_fails" not in s.learned
    assert s.learned["routes_version"] == ROUTES_VERSION
    s.learned["routes"] = {"pan": {"2": {"turn_pts": 180, "walk": 1.2}}}    # learned since: kept
    Game(cfg, Inputs(Controller(), (1512.0, 982.0), cfg["screen"]["no_click"], dry=True), Controller(), s, {})
    assert s.learned["routes"] == {"pan": {"2": {"turn_pts": 180, "walk": 1.2}}}

# ---------------------------------------------------------------- the tilt
def _camera_game(tmp_path, monkeypatch, collect, prompt):
    from sandwich_bot import game as G
    gm = _game(tmp_path)
    blank = Frame(np.zeros((1964, 3024, 3), np.uint8))
    gm.home = lambda *a, **k: blank
    gm.align_camera = lambda *a, **k: blank
    gm.snap = lambda: blank
    gm.sleep = lambda s: None
    gm.inp._sleep = lambda s: None
    monkeypatch.setattr(G.V, "find_collect", collect)
    monkeypatch.setattr(G.V, "find_prompt", prompt)
    return gm


def _lever(y):
    return V.Prompt("Pull Lever", "Pull Lever", "", 1450, int(y * 1964), 0.95)


def _drags(gm):
    return [e[2] for e in gm.inp.posted if e[0] == "rdrag"]


def test_tilt_reset_is_the_same_from_anywhere(tmp_path, monkeypatch):
    """Up to the game's limit, then down by the learned amount: needs nothing in view."""
    gm = _camera_game(tmp_path, monkeypatch, lambda fr: None, lambda fr: None)
    gm.sched.learned["tilt_from_top_pts"] = 1290
    gm.normalize_camera("test")
    d = _drags(gm)
    assert sum(d) == L.TILT_TOP_PTS + 1290 and min(d) < 0 and d[-1] > 0


def test_tilt_fine_tunes_on_the_lever_prompt_when_food_hides_the_label(tmp_path, monkeypatch):
    seq = [_lever(L.PROMPT_Y + 100 * L.PROMPT_PER_PT), _lever(L.PROMPT_Y)]   # 100 pt short, then right
    gm = _camera_game(tmp_path, monkeypatch, lambda fr: None, lambda fr: seq.pop(0) if seq else _lever(L.PROMPT_Y))
    gm.normalize_camera("test")
    assert abs(sum(_drags(gm)) - (L.TILT_TOP_PTS + L.TILT_FROM_TOP_DEFAULT + 100)) <= 2   # (pixel rounding)
    assert abs(gm.sched.learned["tilt_from_top_pts"] - (L.TILT_FROM_TOP_DEFAULT + 100)) <= 2      # learned


def test_tilt_prefers_the_collect_label(tmp_path, monkeypatch):
    seq = [V.Collect(1512.0, (L.COLLECT_Y - 50 * L.PITCH_PER_PT) * 1964, None, "Collect", 0.023 * 1964)]

    def collect(fr):
        return seq.pop(0) if seq else V.Collect(1512.0, L.COLLECT_Y * 1964, None, "Collect", 0.023 * 1964)
    gm = _camera_game(tmp_path, monkeypatch, collect, lambda fr: _lever(0.9))    # the prompt is ignored
    gm.normalize_camera("test")
    assert abs(sum(_drags(gm)) - (L.TILT_TOP_PTS + L.TILT_FROM_TOP_DEFAULT - 50)) <= 2


def test_view_off_uses_the_lever_prompt_when_the_label_is_hidden(frame):
    from sandwich_bot.game import Game
    fr = frame("rasp_home_label_raspberry")       # food on the pedestal: no Collect label
    assert V.find_collect(fr) is None
    why = Game.view_off(fr)                       # its prompt sits low (0.638): a different tilt
    assert why is not None and "prompt" in why


def test_facing_stops_at_a_screen_showing_a_neighbours_timer(tmp_path, monkeypatch):
    """The turn from the hub follows k's screen; if the screen it ends at shows
    another machine's known timer, the turn followed a neighbour: no walk (its
    prompts would be the neighbour's), and no strike against k's route."""
    gm = _game(tmp_path)
    now = time.time()
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    gm.row_view = lambda m: fr
    gm.snap = lambda: fr
    gm.sleep = lambda s: None
    gm.yaw_drag = lambda pts, f=None: None
    gm.sched.learned["turn_pts_per_x"] = 2000.0
    gm.read_row = lambda m, f: {0: _at(0.30, 0.5, seconds=4000), 1: _at(0.45, 0.5, seconds=3000)}
    monkeypatch.setattr(V, "machine_signs", lambda f, roi, min_h=0: [_at(0.5, 0.5, seconds=3000)])
    assert gm._face_row_machine("pan", 0, running=True) is None          # pan 2's 50:00
    monkeypatch.setattr(V, "machine_signs", lambda f, roi, min_h=0: [_at(0.5, 0.5, seconds=3999)])
    assert gm._face_row_machine("pan", 0, running=True) == L.HUB_VIEW_DRAG.get("pan", 0) - 400
    monkeypatch.setattr(V, "machine_signs", lambda f, roi, min_h=0: [_at(0.5, 0.5, seconds=126, text="2:06")])
    assert gm._face_row_machine("pan", 0, running=True) is not None      # unreadable: no telling


def test_facing_a_machine_from_the_hub_keeps_that_read_of_the_row(tmp_path):
    """Learning a route reads the whole row from the hub: those timers are kept,
    and a machine found not running there is not walked to (it would show no
    prompt empty-handed) and not counted against its route."""
    gm = _game(tmp_path)
    now = time.time()
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=now)
    gm.row_view = lambda m: fr
    gm.read_row = lambda m, f: {0: _sign("free", text="INSERT FOOD"), 2: _sign("timer", 3000, "50:00")}
    gm.sched.set_machine("toaster", 0, now + 2000)           # thought running: reads free
    gm.scanned_at["toaster"] = 0.0
    assert gm._face_row_machine("toaster", 0, running=True) is None
    assert gm.sched.slots["toaster"][0] < now
    assert gm.scanned_at["toaster"] >= now
    assert gm._face_row_machine("toaster", 2, running=True) == L.HUB_VIEW_DRAG.get("toaster", 0)
    assert abs(gm.sched.slots["toaster"][2] - (now + 3000)) < 1


def test_the_servo_looks_once_more_at_rest_before_giving_up(tmp_path, monkeypatch):
    """Live (2026-12-11 18:01): the servo gave up beside an empty board; the frame
    taken right after showed its Insert prompt and glow (a prompt shows a moment
    after the character stops), and the kiwi held for it was trashed later."""
    gm = _game(tmp_path)
    frames = iter(range(100))
    gm.snap = lambda: next(frames)
    gm.guard = lambda f=None: next(frames)
    gm.sleep = lambda s: None
    gm.rotate = lambda *a, **k: None
    gm.inp.hold = lambda keys, s: None
    monkeypatch.setattr(V, "purchase_window", lambda f: None)
    # frames 0-4 come right after each step (no prompt yet); 5 is the look at rest
    assert gm.servo(lambda f: (0.5, 0.3), lambda f: f >= 5, max_steps=5, search_rotations=0) == 5
    # nothing in view, and nothing there at rest either
    assert gm.servo(lambda f: None, lambda f: False, max_steps=5, search_rotations=0) is None


def test_upstairs_a_free_sign_leads_when_no_glow_shows(tmp_path, monkeypatch):
    """Live (2026-12-11 18:16): the scan read a free board's PLACE FOOD, but no
    glow showed on two trips with a kiwi (the held food hides it until close).
    With no glow in view, the walk heads for the board under a free sign; E still
    needs its Insert prompt and glow."""
    from sandwich_bot.config import FOODS
    from sandwich_bot.game import NoFreeMachine
    from sandwich_bot.ocr import TextBox
    gm = _game(tmp_path)
    fr = Frame(np.zeros((982, 1512, 3), np.uint8), ts=time.time())
    gm.go_up = lambda: None
    gm.home = lambda: None
    gm.finish_pending = lambda *a, **k: None
    gm.snap = lambda: fr
    gm.save_debug = lambda *a, **k: None
    sign = TextBox("PLACE FOOD", 1.0, 0.38 * 1512, 0.31 * 982, 0.46 * 1512, 0.35 * 982)
    monkeypatch.setattr(V, "machine_targets", lambda f, m, cfg, unsigned_ok=False: [])
    monkeypatch.setattr(V, "free_signs", lambda f, m: [sign] if m == "board" else [])
    aims = []
    gm.servo = lambda locate, arrived, **k: aims.append(locate(fr))   # -> None: not reached
    with pytest.raises(NoFreeMachine):
        gm._deliver_by_sight(FOODS["kiwi"])
    assert aims and aims[0] == pytest.approx((0.42, 0.33 + L.BOARD_BELOW_SIGN))
    # on the ground a sign alone leads nowhere (the rows have their own ways)
    aims.clear()
    gm.to_hub = lambda m: True
    gm.inp.hold = lambda keys, s: None
    gm.sleep = lambda s: None
    with pytest.raises(NoFreeMachine):
        gm._deliver_by_sight(FOODS["strudel"])
    assert aims and all(a is None for a in aims)
