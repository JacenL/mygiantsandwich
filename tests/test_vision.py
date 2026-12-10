"""Detectors against frames from the user's recordings."""
import pytest

from sandwich_bot import config
from sandwich_bot import vision as V

CFG = config.load()


@pytest.mark.parametrize("name,action", [
    ("rasp_home_label_raspberry", "Pull Lever"),
    ("after_home_1", "Pull Lever"),
    ("strudel_back_home", "Pull Lever"),
    ("rasp_insert_prompt", "Insert"),
    ("strudel_insert_prompt", "Insert"),
    ("kiwi_insert_prompt", "Insert"),
    ("collect_on_pad", "Buy Food"),
])
def test_allowed_prompts(frame, name, action):
    p = V.find_prompt(frame(name))
    assert p is not None and p.action == action and not p.forbidden


@pytest.mark.parametrize("name", ["finish_food_prompt", "rasp_started_finish_food", "strudel_started",
                                  "finish_timer_0_01", "robux_window_closed"])
def test_finish_food_is_never_allowed(frame, name):
    p = V.find_prompt(frame(name))
    assert p is not None
    assert p.action is None and p.forbidden


def test_buy_prompt_object_text(frame):
    p = V.find_prompt(frame("collect_on_pad"))
    assert "wheat" in p.obj.lower()


@pytest.mark.parametrize("name,food", [
    ("rasp_home_label_raspberry", "raspberry"),
    ("strudel_home_label", "strudel"),
    ("kiwi_label", "kiwi"),
    ("shot_kiwi", "kiwi"),
    ("shot_raspberry", "raspberry"),
    ("shot_toaster_strudel", "strudel"),
])
def test_target_labels(frame, name, food):
    lab = V.read_label(frame(name))
    assert lab is not None and lab.food == food and lab.confident


@pytest.mark.parametrize("name", ["rasp_home_label_mushroom_secret", "rasp_home_label_sourdough",
                                  "rasp_home_label_zucchini", "rasp_home_label_potato", "after_home_1"])
def test_non_target_labels(frame, name):
    lab = V.read_label(frame(name))
    assert lab is None or lab.food is None


@pytest.mark.parametrize("name,expected", [
    ("rasp_insert_prompt", True), ("strudel_toasters_highlight", True), ("kiwi_board_highlight", True),
    ("kiwi_holding_top", True), ("rasp_pans_highlight", True),
    ("after_home_1", False), ("collect_on_pad", False), ("collect_on_pedestal", False), ("rasp_back_home", False),
])
def test_holding(frame, name, expected):
    assert V.holding_food(frame(name)) is expected


@pytest.mark.parametrize("name,machine", [
    ("strudel_toasters_highlight", "toaster"), ("old_strudel_toasters_highlight", "toaster"),
    ("rasp_pans_highlight", "pan"), ("old_rasp_pans_highlight", "pan"),
    ("kiwi_board_highlight", "board"),
])
def test_highlight_targets_found(frame, name, machine):
    ts = V.machine_targets(frame(name), machine, CFG)
    assert ts and ts[0].has_sign


@pytest.mark.parametrize("name", ["after_home_1", "down_button_landing", "ground_pan_10", "top_arrival",
                                  "strudel_home_label", "kiwi_holding_top"])
def test_no_signed_highlight_when_not_applicable(frame, name):
    for m in ("toaster", "pan", "board"):
        assert not [t for t in V.machine_targets(frame(name), m, CFG) if t.has_sign], m


@pytest.mark.parametrize("name,fl", [("after_home_1", "ground"), ("finish_food_prompt", "ground"),
                                     ("top_arrival", "top"), ("kiwi_holding_top", "top")])
def test_floor(frame, name, fl):
    assert V.floor(frame(name)) == fl


def test_in_game(frame):
    assert V.in_game(frame("after_home_1"))
    assert V.in_game(frame("top_arrival"))
    assert not V.in_game(frame("robux_window"))       # dimmed by the dialog
    assert not V.in_game(frame("join_server_list"))   # Roblox app UI
    assert not V.in_game(frame("join_loading"))


def test_purchase_window_and_x(frame):
    for name in ["robux_window", "shot_finish_food_payment_menu"]:
        fr = frame(name)
        pw = V.purchase_window(fr)
        assert pw is not None and pw.x_point is not None
        x, y = pw.x_point
        assert abs(x - 1905) < 10                     # the X, top-right of the dialog
        assert pw.buy is not None and y < pw.buy.y0   # well above the Buy button
    for name in ["robux_window_closed", "finish_food_prompt", "after_home_1", "disconnected"]:
        assert V.purchase_window(frame(name)) is None


def test_disconnected(frame):
    d = V.disconnected(frame("disconnected"))
    assert d is not None and d.reconnect is not None
    assert V.disconnected(frame("after_home_1")) is None


def test_collect(frame):
    c = V.find_collect(frame("collect_before"))
    assert c is not None and c.value and c.value > 1e14
    c = V.find_collect(frame("collect_on_pad"))
    assert c is not None and c.value == 0


def test_started_timers(frame):
    s = [x.seconds for x in V.read_signs(frame("strudel_started"), (0, 0.12, 0.885, 0.85))]
    assert 5400 in s
    s = [x.seconds for x in V.read_signs(frame("rasp_started_finish_food"), (0, 0.12, 0.885, 0.85))]
    assert 7200 in s


@pytest.mark.parametrize("name,food", [("strudel_click_lever", "strudel"), ("rasp_click_knob", "raspberry"),
                                       ("kiwi_click_knife", "kiwi")])
def test_click_signs(frame, name, food):
    assert food in [k for k, _ in V.click_signs(frame(name))]


@pytest.mark.parametrize("name", ["after_home_1", "strudel_started", "rasp_insert_prompt"])
def test_no_click_signs(frame, name):
    assert V.click_signs(frame(name)) == []


def test_balance(frame):
    assert abs(V.read_balance(frame("collect_before")) - 27.99e15) < 1e13
    assert abs(V.read_balance(frame("collect_on_pad")) - 29.08e15) < 1e13


@pytest.mark.parametrize("text,want", [("$42.86", None), ("$43.24Qa", 43.24e15), ("$500", 500.0)])
def test_balance_without_suffix_is_unread(text, want):
    from sandwich_bot.ocr import TextBox

    class F:
        def ocr(self, roi):
            return [TextBox(text, 1.0, 10, 10, 50, 20)]

    got = V.read_balance(F())
    assert got == want if want is None else abs(got - want) < 1e10


def _synthetic(vs_pulse: int, digit_on: bool):
    """Orange floor with: a pulsing green square, a static green square, and a
    'timer digit' square that is green or black depending on ``digit_on``."""
    import cv2
    import numpy as np
    from sandwich_bot.capture import Frame
    hsv = np.zeros((982, 1512, 3), np.uint8)
    hsv[...] = (11, 200, 220)
    hsv[500:600, 300:420] = (62, 130, vs_pulse)       # the knob (pulses)
    hsv[500:600, 700:820] = (60, 140, 110)            # static green thing
    hsv[500:600, 1000:1060] = (58, 200, 230) if digit_on else (0, 0, 20)
    return Frame(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR))


def test_pulsing_parts_only_the_pulsing_one():
    vs = [70, 85, 100, 115, 100, 85, 70]
    frames = [_synthetic(v, digit_on=i < 4) for i, v in enumerate(vs)]
    parts = V.pulsing_parts(frames, CFG)
    assert len(parts) == 1
    p = parts[0]
    assert abs(p.cx / frames[0].W - 360 / 1512) < 0.01 and abs(p.cy / frames[0].H - 550 / 982) < 0.01


def test_pulsing_parts_nothing_when_static():
    frames = [_synthetic(90, digit_on=True) for _ in range(5)]
    assert V.pulsing_parts(frames, CFG) == []


def test_green_parts_finds_the_pan_knob(frame):
    f = frame("rasp_click_knob")
    knobs = [p for p in V.green_parts(f, CFG) if p.cy / f.H > 0.5]
    assert knobs and abs(knobs[0].cx / f.W - 0.676) < 0.03 and abs(knobs[0].cy / f.H - 0.67) < 0.03


def test_green_parts_none_at_home(frame):
    assert V.green_parts(frame("after_home_1"), CFG) == []


def test_pulsing_part_click_point_stays_clickable():
    """A long part reaching under the bottom limit is clicked on its visible upper end."""
    import cv2
    import numpy as np
    from sandwich_bot.capture import Frame
    frames = []
    for v in (70, 95, 120, 95, 70):
        hsv = np.zeros((982, 1512, 3), np.uint8)
        hsv[...] = (11, 200, 220)
        hsv[820:982, 1000:1060] = (70, 60, v)          # 'knife blade', mostly below y=0.9
        frames.append(Frame(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)))
    parts = V.pulsing_parts(frames, CFG)
    assert len(parts) == 1
    p = parts[0]
    assert p.cy / frames[0].H < 0.9 and 1000 <= p.cx <= 1060
