from sandwich_bot import textmatch as tm
from sandwich_bot.ocr import TextBox


def box(text, cx, cy, w=120, h=40):
    return TextBox(text, 1.0, cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def test_match_food_targets():
    assert tm.match_food("Toaster Strudel")[0] == "strudel"
    assert tm.match_food("Raspberry")[0] == "raspberry"
    assert tm.match_food("Kiwi")[0] == "kiwi"
    assert tm.match_food("-Kiwi")[0] == "kiwi"
    assert tm.match_food("Raspbery")[0] == "raspberry"


def test_match_food_rejects_others():
    for name in ["Mushroom", "Zucchini Bread", "Pumpernickel Bread", "Potato", "Hamburger Patty",
                 "Sourdough", "Rye Bread", "Garlic Bread", "Green Onion", "Whole Wheat Bread",
                 "Orange", "Bagel", "Brioche", "Texas Toast", "Spinach", "Baguette", "Onion",
                 "INSERT FOOD", "Collect", "1:24:19", "Kimchi", "Kiwis Bread"]:
        assert tm.match_food(name)[0] is None, name


def test_label_requires_secret_or_price():
    lab = tm.parse_label([box("Raspberry", 500, 100), box("Secret", 500, 140, 80), box("$23.5T", 500, 180, 90)])
    assert lab.food == "raspberry" and lab.confident
    lab = tm.parse_label([box("Mushroom", 500, 100), box("Secret", 500, 140, 80), box("-$10.5T", 500, 180, 90)])
    assert lab.food is None and not lab.confident
    lab = tm.parse_label([box("Toaster Strudel", 500, 100, 260), box("Secret", 500, 140, 80), box("$1TT", 500, 180)])
    assert lab.food == "strudel" and lab.confident


def test_label_ignores_unaligned_name():
    # the owner's flag text sits to the right of the label; must not be the name
    boxes = [box("Kiwi", 500, 100, 60), box("Secret", 500, 140, 100), box("$20.5T", 500, 180, 100),
             box("Jasonfali's Sanduich", 860, 120, 300)]
    lab = tm.parse_label(boxes)
    assert lab.food == "kiwi" and lab.confident


def test_parse_timer():
    assert tm.parse_timer("1:30:00") == 5400
    assert tm.parse_timer("2:00:00") == 7200
    assert tm.parse_timer("1:45:00") == 6300
    assert tm.parse_timer("53:26") == 3206
    assert tm.parse_timer("159:58") == 7198
    assert tm.parse_timer("0:06") == 6
    assert tm.parse_timer("2731") is None
    assert tm.parse_timer("Б:02") is None
    assert tm.parse_timer("INSERT FOOD") is None


def test_parse_money():
    assert tm.parse_money("$29.08Qa") == 29.08e15
    assert abs(tm.parse_money("$1.050a") - 1.05e15) < 1e9
    assert tm.parse_money("$O") == 0
    assert tm.parse_money("$841.82T") == 841.82e12
    assert tm.parse_money("hello") is None


def test_classify_action_is_strict():
    assert tm.classify_action("Pull Lever") == "Pull Lever"
    assert tm.classify_action("Buy Food") == "Buy Food"
    assert tm.classify_action("Insert") == "Insert"
    assert tm.classify_action("Pull Levar") == "Pull Lever"   # one-letter OCR slip tolerated
    assert tm.classify_action("Insart") is None               # short words stay strict
    # never allowed
    for t in ["Finish Food", "finish food", "Sandwich Info", "INSERT FOOD", "INSERT", "Buy Robux",
              "Buy", "Purchase", "IN9", "", "Finish"]:
        assert tm.classify_action(t) is None, t
    assert tm.is_forbidden_action("Finish Food")
    assert tm.is_forbidden_action("Buy Robux and item")


def test_short_name_with_a_stray_trailing_stroke():
    from sandwich_bot import textmatch as tm
    assert tm.match_food("Kiwil")[0] == "kiwi"
    assert tm.match_food("Kiwi|")[0] == "kiwi"
    for other in ("Kiwis", "Kiwila", "Lkiwi", "Kiw"):
        assert tm.match_food(other)[0] is None, other


def test_misread_of_a_known_timer():
    """Timer readings far sooner than the known timer that a lost digit explains
    (each was seen live and had the bot fetch food for a machine not near free)."""
    assert tm.misread_of("2:32", 21 * 60 + 32)              # a thin '1' lost
    assert tm.misread_of("5:42", 51 * 60 + 42)
    assert tm.misread_of("6:25", 3600 + 6 * 60 + 25)        # the hour lost
    assert tm.misread_of("1:13", 3600 + 13 * 60 + 20)       # hours:minutes, seconds cut off
    assert tm.misread_of("1:17", 77 * 60 + 48)
    # real changes, and texts that are no timer
    assert not tm.misread_of("2:32", 40 * 60)
    assert not tm.misread_of("43:48", 50 * 60)
    assert not tm.misread_of("12:00", 30 * 60)
    assert not tm.misread_of("INSERT FOOD", 600)
    assert not tm.misread_of("", 600)
