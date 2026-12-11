"""Machine rows: reading screens, matching them to machines, per-machine timers,
the standard-view check, and the capture gates (nothing done on non-Roblox frames)."""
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


def test_a_failed_route_is_dropped_and_counted(tmp_path):
    from sandwich_bot.config import FOODS
    gm = _game(tmp_path)
    now = __import__("time").time()
    gm._routes("pan")["2"] = {"turn_pts": 300, "walk": 1.1}
    gm.go_to_machine = lambda *a, **k: (None, None)        # the walk ended at no prompt
    gm._deliver_by_sight = lambda food: now + 7200
    gm.deliver_to(FOODS["raspberry"], 2)
    assert "2" not in gm._routes("pan")
    assert gm.sched.learned["route_fails"] == {"pan2": 1}



def test_an_unread_screen_is_not_a_route_failure(tmp_path, monkeypatch):
    """Live: toaster 2's screen went unread from the hub once (the next try worked).
    No walk happened, so it is not the route's fault: not counted (two strikes stop
    learning for good) -- and that machine waits a while (never tried over and over)."""
    import numpy as np
    from sandwich_bot.capture import Frame
    gm = _game(tmp_path)
    now = __import__("time").time()
    for k in range(5):
        gm.sched.set_machine("toaster", k, now + 3000)
        gm.sched.set_machine("pan", k, now + 3000)
    gm.yaw_precise = lambda: True
    gm.to_hub = lambda m: True
    gm.snap = lambda: Frame(np.zeros((40, 60, 3), np.uint8))
    monkeypatch.setattr(V, "holding_food", lambda fr: False)
    faced = []
    gm._face_row_machine = lambda m, k: faced.append((m, k))      # -> None: screen not read
    assert gm.learn_a_route(now)
    assert faced == [("toaster", 0)]
    assert gm.sched.learned.get("route_fails", {}) == {}
    assert gm.learn_a_route(now) and faced[-1] == ("toaster", 1)  # the next one, not the same
    # a walk that ends at no prompt is the route's fault: counted
    gm._face_row_machine = lambda m, k: 0
    gm._walk_until_prompt = lambda max_s: (1.0, gm.snap(), None)
    assert gm.learn_a_route(now)
    assert gm.sched.learned["route_fails"] == {"toaster2": 1}
    # ten minutes on, the unread ones are tried again
    assert gm.learn_a_route(now + 601) and gm.sched.learned["route_fails"] == {"toaster0": 1, "toaster2": 1}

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
