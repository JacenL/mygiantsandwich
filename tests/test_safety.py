"""Safety gates: run the real Game logic on fixture frames with a dry input layer."""
import pytest

from sandwich_bot import config, game as game_mod
from sandwich_bot.config import FOODS
from sandwich_bot.game import Game, NeedRecovery
from sandwich_bot.inputs import FORBIDDEN_KEYCODES, KEY, Controller, Inputs, Paused, Stopped
from sandwich_bot.roblox import blocking_dialog as _real_blocking_dialog   # (before conftest stubs it)
from sandwich_bot.scheduler import Scheduler

CFG = config.load()
SCREEN = (1512.0, 982.0)


@pytest.fixture
def g(tmp_path, monkeypatch):
    monkeypatch.setattr(game_mod, "notify", lambda *a, **k: None)
    ctl = Controller()
    inp = Inputs(ctl, SCREEN, CFG["screen"]["no_click"], dry=True)
    sched = Scheduler(str(tmp_path / "state.json"))
    gm = Game(CFG, inp, ctl, sched, {})
    gm.ensure_focus = lambda: None
    return gm


def feed(gm, frame_fn, *names):
    seq = [frame_fn(n) for n in names]
    state = {"i": 0}

    def snap():
        f = seq[min(state["i"], len(seq) - 1)]
        state["i"] += 1
        return f
    gm.snap = snap


def e_presses(gm):
    return [p for p in gm.inp.posted if p[0] == "key" and p[1] == KEY["e"] and p[2]]


def test_no_forbidden_keys_mapped():
    assert not set(KEY.values()) & FORBIDDEN_KEYCODES
    inp = Inputs(Controller(), SCREEN, [], dry=True)
    for code in FORBIDDEN_KEYCODES:
        with pytest.raises(ValueError):
            inp._key(code, True)


def test_no_click_areas_refused():
    inp = Inputs(Controller(), SCREEN, CFG["screen"]["no_click"], dry=True)
    for nx, ny in [(0.94, 0.38), (0.94, 0.65), (0.50, 0.95), (0.05, 0.05)]:   # Robux buttons, 2X, Trash, menu
        with pytest.raises(ValueError):
            inp.click_norm(nx, ny)
    inp.click_norm(0.65, 0.075)  # Home button is allowed
    assert any(p[0] == "down" for p in inp.posted)


def test_pause_and_stop_block_output():
    ctl = Controller()
    inp = Inputs(ctl, SCREEN, [], dry=True)
    ctl.pause("test")
    with pytest.raises(Paused):
        inp.tap("e")
    ctl.resume()
    inp.tap("e")
    ctl.stop("test")
    with pytest.raises(Stopped):
        inp.hold(["w"], 0.1)


@pytest.mark.parametrize("name", ["finish_food_prompt", "rasp_started_finish_food", "strudel_started"])
def test_press_e_refuses_finish_food(g, frame, name):
    feed(g, frame, name)
    for expected in ("Pull Lever", "Buy Food", "Insert"):
        assert g.press_e(expected, food=FOODS["raspberry"]) is False
    assert e_presses(g) == []


def test_press_e_pull_lever(g, frame):
    feed(g, frame, "after_home_1")
    assert g.press_e("Pull Lever") is True
    assert len(e_presses(g)) == 1
    assert g.press_e("Insert") is False   # wrong expectation -> no press


def test_press_e_insert(g, frame):
    feed(g, frame, "strudel_insert_prompt")
    assert g.press_e("Insert") is True


def test_buy_refused_for_wrong_food(g, frame):
    feed(g, frame, "collect_on_pad")   # pedestal holds Whole Wheat Bread
    assert g.press_e("Buy Food", food=FOODS["raspberry"]) is False
    assert e_presses(g) == []


def test_buy_refused_while_holding(g, frame, monkeypatch):
    feed(g, frame, "collect_on_pad")
    monkeypatch.setattr(game_mod.V, "holding_food", lambda fr: True)
    monkeypatch.setattr(game_mod.tm, "match_food", lambda t: ("raspberry", 1.0))
    assert g.press_e("Buy Food", food=FOODS["raspberry"]) is False
    assert e_presses(g) == []


def test_purchase_window_closed_only_via_x(g, frame):
    feed(g, frame, "robux_window", "robux_window_closed")
    with pytest.raises(NeedRecovery):
        g.press_e("Pull Lever")
    downs = [p for p in g.inp.posted if p[0] == "down"]
    assert len(downs) == 1
    x, y = downs[0][1], downs[0][2]
    # X is at px (1905, 714) of 3024x1964 -> points (952.5, 357)
    assert abs(x - 952) <= 3 and abs(y - 357) <= 3
    # Buy button centre is ~ (756, 606) pts: the click must be far from it
    assert ((x - 756) ** 2 + (y - 606) ** 2) ** 0.5 > 150
    assert e_presses(g) == []
    assert g.sched.stats["purchase_windows"] == 1


def test_purchase_window_that_wont_close_stops_everything(g, frame):
    feed(g, frame, "robux_window")   # stays open forever
    with pytest.raises(Stopped):
        g.press_e("Pull Lever")
    assert g.ctl.stopped.is_set()
    downs = [p for p in g.inp.posted if p[0] == "down"]
    assert len(downs) == 3          # tried the X three times, nothing else
    assert all(abs(d[1] - 952) <= 3 and abs(d[2] - 357) <= 3 for d in downs)


def test_guard_detects_disconnect(g, frame):
    feed(g, frame, "disconnected")
    g.sleep = lambda s: None
    with pytest.raises(NeedRecovery):
        g.guard(frame("disconnected"))


def test_guard_ignores_a_passing_disconnect_word(g, frame):
    feed(g, frame, "after_home_1")        # one second later the game is back
    g.sleep = lambda s: None
    assert g.guard(frame("disconnected")) is not None


def _clicks(gm):
    return [p for p in gm.inp.posted if p[0] == "down"]


def test_trash_never_clicks_when_not_holding(g, frame):
    feed(g, frame, "after_home_1")
    assert g.trash("test") is True
    assert _clicks(g) == []


def test_trash_clicks_only_the_trash_label(g, frame):
    feed(g, frame, "kiwi_holding_top", "kiwi_holding_top", "after_home_1")
    g.sleep = lambda s: None
    assert g.trash("test") is True
    downs = _clicks(g)
    assert len(downs) == 1
    nx, ny = downs[0][1] / SCREEN[0], downs[0][2] / SCREEN[1]
    assert 0.43 <= nx <= 0.57 and 0.915 <= ny <= 0.985      # on the Trash button, nowhere else


def test_runner_only_runs_known_jobs():
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location(
        "runner", os.path.join(os.path.dirname(__file__), "..", "tools", "runner.py"))
    r = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r)
    assert r.parse("bot --no-rescue")[2] == "bot"
    assert r.parse("check lever")[1][-1] == "lever"
    assert r.parse("probe probe_center click")[2] == "probe"
    for bad in ("rm -rf /", "probe ../evil", "probe runner", "bot ; ls", "bot $(id)", "check", "probe nosuch"):
        assert isinstance(r.parse(bad), str), bad


def test_home_skips_the_teleport_when_nothing_moved(g, frame):
    feed(g, frame, "rasp_back_home")
    g.guard = lambda fr=None: g.snap()
    g._home_post, g._home_moves = g.inp.last_post, g.inp.moves
    g.home()
    assert g.inp.posted == []                      # no Home click, no camera turn
    g.inp.tap("e", 0.0)                            # pulling the lever or buying moves nobody
    g.home()
    assert all(e[0] == "key" and e[1] == KEY["e"] for e in g.inp.posted)
    clicks = []
    g.inp.click_norm = lambda *a, **k: clicks.append(a)
    g.inp.tap("w", 0.0)                            # a step since: the full Home runs
    g.home()
    assert clicks                                  # it clicked Home this time


def test_home_trusts_a_tracked_camera_when_food_hides_the_plate(g, frame):
    """After buying, nothing moved the character, but the food in hand hides the
    plate. Home is not clicked again (live, every delivery teleported a second
    time and waited 1 s); drags since are turned back exactly."""
    feed(g, frame, "rasp_back_home")
    g.guard = lambda fr=None: g.snap()
    g._plate_x = lambda fr: None                   # hidden by the food in hand
    g._yaw_drag = 0
    g._home_post, g._home_moves = g.inp.last_post, g.inp.moves
    g.inp.tap("e", 0.0)                            # bought
    g.home()
    g.yaw_drag(120)
    g.home()
    assert sum(e[1] for e in g.inp.posted if e[0] == "rdrag") == 0 and g._yaw_drag == 0
    assert not any(e[0] == "down" for e in g.inp.posted)     # never clicked Home
    # a click (the floor button, say) moves the character: Home is clicked again
    clicks = []
    g.inp.click_norm = lambda *a, **k: clicks.append(a)
    g.inp.click(g.inp.Wp * 0.5, g.inp.Hp * 0.5)
    g.home()
    assert clicks


def test_only_movement_keys_and_clicks_count_as_moves(g):
    m0 = g.inp.moves
    g.inp.tap("e", 0.0)
    g.inp.right_drag(50, 0)
    g.inp.hold(["right"], 0.0)                     # turns the camera only
    assert g.inp.moves == m0
    g.inp.hold(["w", "d"], 0.0)
    g.inp.click(g.inp.Wp * 0.5, g.inp.Hp * 0.5)
    assert g.inp.moves == m0 + 3


def test_quick_lever_check_matches_only_the_same_prompt(frame):
    from sandwich_bot import vision as V
    from sandwich_bot.capture import Frame
    a = frame("rasp_home_label_raspberry")
    p = V.find_prompt(a)
    assert p and p.action == "Pull Lever"
    sig = V.prompt_signature(a, p)
    assert V.same_prompt(frame("rasp_home_label_raspberry"), p, sig)
    # another prompt pasted exactly where the lever's was: only 'Pull Lever' may pass
    for other, ok in (("finish_food_prompt", False), ("rasp_started_finish_food", False),
                      ("kiwi_insert_prompt", False), ("strudel_home_label", True)):
        b = frame(other)
        q = V.find_prompt(b)
        img = a.img.copy()
        img[p.y - 90:p.y + 60, p.x - 60:p.x + 480] = b.img[q.y - 90:q.y + 60, q.x - 60:q.x + 480]
        assert V.same_prompt(Frame(img), p, sig) is ok, other


def test_press_e_quick_path_still_refuses_a_changed_prompt(g, frame):
    feed(g, frame, "rasp_home_label_raspberry")
    assert g.press_e("Pull Lever")                 # read properly, remembered
    assert g._lever_sig is not None
    assert g.press_e("Pull Lever", frame=frame("rasp_home_label_raspberry"))   # quick path
    assert len(e_presses(g)) == 2
    feed(g, frame, "finish_food_prompt")          # the screen changed: every fresh look shows it
    assert not g.press_e("Pull Lever", frame=frame("finish_food_prompt"))      # read properly, refused
    assert len(e_presses(g)) == 2 and g._lever_sig is None


# ------------------------------------------------ captures of other apps
def _not_roblox(fr):
    fr.roblox = False                    # as Game.snap flags a capture with another app in front
    return fr


def test_purchase_text_in_another_app_is_never_acted_on(g, frame, tmp_path):
    """While Roblox opens, the screen can show a browser or editor mentioning
    'purchase' or 'Buy': no click, no saved screenshot, and the bot is told
    Roblox is not in front."""
    from sandwich_bot.inputs import NotFocused
    g.debug_dir = str(tmp_path)
    fr = _not_roblox(frame("robux_window"))
    with pytest.raises(NotFocused):
        g.guard(fr)
    with pytest.raises(NotFocused):
        g.close_purchase(fr, game_mod.V.purchase_window(fr))
    assert _clicks(g) == [] and e_presses(g) == []
    assert g.sched.stats.get("purchase_windows", 0) == 0
    g.save_debug(fr, "anything")
    assert list(tmp_path.iterdir()) == []


def test_only_roblox_frames_are_saved(g, frame, tmp_path):
    import numpy as np
    from sandwich_bot.capture import Frame
    g.debug_dir = str(tmp_path)
    g.save_debug(Frame(np.full((1964, 3024, 3), 200, np.uint8)), "desktop")   # no Roblox top bar
    assert list(tmp_path.iterdir()) == []
    g.save_debug(frame("after_home_1"), "home")
    assert len(list(tmp_path.iterdir())) == 1


def test_never_clicks_on_a_prompt_panel(g, frame):
    """A part under a running machine's 'Finish Food' panel is not clicked: the
    click would trigger the prompt (a Robux purchase)."""
    feed(g, frame, "rasp_started_finish_food")
    fr = frame("rasp_started_finish_food")            # 'Finish Food' with its E icon at (1937, 945)
    assert g.click_world(fr, 2100, 930) is False
    assert g.click_world(fr, 1900, 900) is False
    assert _clicks(g) == []
    assert g.click_world(fr, 700, 1300) is True       # well away from the panel
    assert len(_clicks(g)) == 1



def test_rejoin_is_capped_per_hour(g, monkeypatch):
    """A rejoin quits Roblox: never over and over."""
    monkeypatch.setattr(game_mod.roblox, "is_running", lambda: False)
    monkeypatch.setattr(game_mod.roblox, "open_url", lambda url: None)
    monkeypatch.setattr(game_mod.roblox, "focus", lambda *a, **k: True)
    g.wait_in_game = lambda timeout: True
    g.sleep = lambda s: None
    g.home = lambda *a, **k: None
    for _ in range(4):
        g.rejoin()
    with pytest.raises(NeedRecovery):
        g.rejoin()



def test_a_dialog_over_the_game_is_waited_for_not_fought(g, monkeypatch):
    """A system dialog (e.g. macOS re-confirming screen recording) covers the lever:
    the bot must stop acting and wait, never retry Home over and over."""
    from sandwich_bot.game import ScreenBlocked
    monkeypatch.setattr(game_mod.roblox, "blocking_dialog", lambda *a, **k: "UserNotificationCenter")
    g._blocked_checked = 0.0
    with pytest.raises(ScreenBlocked):
        g.guard()


def test_blocking_dialog_finds_only_central_foreign_windows(monkeypatch):
    from sandwich_bot import roblox as R
    wins = [
        {"kCGWindowOwnerName": "Window Server", "kCGWindowLayer": 24, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1512, "Height": 33}},
        {"kCGWindowOwnerName": "Sandwicher", "kCGWindowLayer": 25, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 1266, "Y": 259, "Width": 236, "Height": 423}},
        {"kCGWindowOwnerName": "Vorssaint", "kCGWindowLayer": 26, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 612, "Y": 0, "Width": 287, "Height": 32}},
        {"kCGWindowOwnerName": "NotificationCenter", "kCGWindowLayer": 23, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 1150, "Y": 40, "Width": 350, "Height": 80}},
        # while a banner shows, a transparent window over the whole screen (live, macOS 26)
        {"kCGWindowOwnerName": "Notification Center", "kCGWindowLayer": 21, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1512, "Height": 982}},
        {"kCGWindowOwnerName": "Roblox", "kCGWindowLayer": 0, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0, "Y": 33, "Width": 1512, "Height": 949}},
    ]
    monkeypatch.setattr(R.Quartz, "CGWindowListCopyWindowInfo", lambda *a: wins)
    assert _real_blocking_dialog(1512, 982) is None    # menu bar, overlay, notch app, a banner, the game
    wins.insert(0, {"kCGWindowOwnerName": "UserNotificationCenter", "kCGWindowLayer": 8, "kCGWindowAlpha": 1.0,
                    "kCGWindowBounds": {"X": 626, "Y": 169, "Width": 260, "Height": 364}})
    assert _real_blocking_dialog(1512, 982) == "UserNotificationCenter"
    assert _real_blocking_dialog(1512, 982, with_rect=True) == ("UserNotificationCenter", (626, 169, 260, 364))



def test_no_recovery_or_rejoin_under_a_dialog(g, monkeypatch):
    """Under a system dialog the game cannot be seen (nor its Reconnect button):
    recovering -- or quitting Roblox to rejoin -- would be blind."""
    from sandwich_bot.game import ScreenBlocked
    quits = []
    monkeypatch.setattr(game_mod.roblox, "blocking_dialog", lambda *a, **k: "UserNotificationCenter")
    monkeypatch.setattr(game_mod.roblox, "quit_app", lambda: quits.append(1))
    with pytest.raises(ScreenBlocked):
        g.recover("not in game")
    with pytest.raises(ScreenBlocked):
        g.rejoin()
    assert not quits


@pytest.mark.parametrize("name, plate", [("home_view_standard", 0.503), ("after_home_2", 0.611),
                                         ("after_home_1", 0.455), ("rasp_back_home", 0.493)])
def test_the_lever_prompt_tells_where_a_hidden_plate_is(g, frame, monkeypatch, name, plate):
    """Food in hand hides the plate at Home. The 'Pull Lever' prompt then tells
    where it is (live, every restart with food in hand left the camera unsquared:
    no route could be used, and the food went by sight or nowhere)."""
    from sandwich_bot import vision as V
    monkeypatch.setattr(V, "find_collect", lambda f: None)
    monkeypatch.setattr(V, "read_label", lambda f: None)
    x = g._plate_x(frame(name))
    assert g._plate_src == "prompt" and x == pytest.approx(plate, abs=0.012)


def test_squaring_on_the_plate_learns_where_the_prompt_is(g, frame):
    f = frame("home_view_standard")
    g._learn_prompt_x(f, 0.503 - 0.5)
    assert g.sched.learned["prompt_x_square"] == pytest.approx(0.470, abs=0.003)


def test_an_empty_board_takes_the_kiwi_when_its_glow_is_hidden(g, frame):
    """Holding a kiwi at a board: the Insert prompt shows, the board's glow does
    not (the food in hand hides it), and the prompt's own screen says PLACE FOOD
    -- which only boards say. Live, the bot passed an empty board by for want of
    the glow. Other food still needs the glow."""
    from sandwich_bot import vision as V
    from sandwich_bot.config import FOODS
    f = frame("kiwi_insert_prompt")
    p = V.find_prompt(f)
    assert p.action == "Insert" and not V.glow_at(f, g.cfg, p.x, p.y)
    assert g._takes_food(f, p, FOODS["kiwi"])
    assert not g._takes_food(f, p, FOODS["strudel"])
