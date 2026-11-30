from sandwich_bot.scheduler import Scheduler


def test_unknown_slots_are_wanted(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    keys = [f.key for f in s.wanted(1000.0)]
    assert keys == ["kiwi", "raspberry", "strudel"]   # priority order


def test_started_and_free(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    now = 1000.0
    for m in ("toaster", "pan", "board"):
        for _ in range(5):
            s.started(m, now + 600, now)
    assert s.wanted(now) == []
    assert s.free_count("pan", now + 600 + 4) == 5
    nxt = s.next_event(now)
    assert nxt and abs(nxt[0] - (now + 603)) < 1e-6


def test_observe_and_persist(tmp_path):
    p = str(tmp_path / "s.json")
    s = Scheduler(p)
    now = 5000.0
    s.observe("toaster", [100, 200, 300], free_signs=1, now=now)
    assert s.free_count("toaster", now) == 1
    assert s.unknown_count("toaster") == 1
    s2 = Scheduler(p)
    assert s2.slots["toaster"] == s.slots["toaster"]


def test_presume_busy(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    s.presume_busy("board", 300, now=100.0)
    assert s.free_count("board", 200.0) == 0
    assert s.unknown_count("board") == 0
    assert "kiwi" not in [f.key for f in s.wanted(200.0)]
    assert s.next_ready("board", 200.0) == 403.0


def test_spend_cap(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    s.add_spend(0.4)
    s.add_spend(0.25)
    assert abs(s.spent_today() - 0.65) < 1e-9
