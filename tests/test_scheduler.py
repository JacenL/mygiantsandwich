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
    assert s.unknown_count("board", 200.0) == 0
    assert "kiwi" not in [f.key for f in s.wanted(200.0)]
    assert s.next_ready("board", 200.0) == 400.0
    assert s.unknown_count("board", 401.0) == 5       # worth a look again
    assert all(r is None for r in s.slots["board"])   # no made-up timers


def test_presume_busy_forgets_expired_timers(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    s.observe("board", [50, 3000], free_signs=0, now=100.0, complete=True)   # 50 s: maybe a misread
    assert s.free_count("board", 200.0) == 1
    s.presume_busy("board", 300, now=200.0)
    assert s.free_count("board", 200.0) == 0
    assert s.next_ready("board", 300.0) == 500.0       # recheck time, before the real 3000 s timer


def test_next_event_picks_soonest_machine(tmp_path):
    from sandwich_bot.config import FOODS
    s = Scheduler(str(tmp_path / "s.json"))
    now = 1000.0
    for m, t in (("toaster", 900), ("pan", 300), ("board", 2000)):
        for _ in range(5):
            s.started(m, now + t, now)
    t, food = s.next_event(now)
    assert food.key == "raspberry" and abs(t - (now + 303)) < 1e-6
    t, food = s.next_event(now, [FOODS["kiwi"], FOODS["strudel"]])
    assert food.key == "strudel"


def test_spend_cap(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    s.add_spend(0.4)
    s.add_spend(0.25)
    assert abs(s.spent_today() - 0.65) < 1e-9


def test_unknown_recheck_is_not_a_free_time(tmp_path):
    s = Scheduler(str(tmp_path / "s.json"))
    now = 1000.0
    s.observe("pan", [1800, 2400, 3000, 3600], free_signs=0, now=now)      # 5th pan never seen
    s.presume_busy("pan", 300, now=now)
    for _ in range(5):
        s.started("toaster", now + 900, now)
        s.started("board", now + 5000, now)
    assert s.next_ready("pan", now) == now + 300                          # worth a look then
    t, food = s.next_event(now, known_only=True)
    assert food.key == "strudel" and t == now + 903                       # but the toaster really frees first
    assert s.next_ready("pan", now, known_only=True) == now + 1803


def test_distinct_readings():
    from sandwich_bot.game import _distinct
    # two boards 8 s apart, each read twice, plus a one-off misread
    reads = [1000.0, 1000.6, 1008.0, 1008.4, 3000.0, 3001.0, 5000.0, 6000.0, 6000.5, 7000.0, 7000.2, 200.0]
    out = _distinct(reads, 5)
    assert len(out) == 5 and 200.0 not in out and 5000.0 not in out
    assert abs(out[0] - 1000.3) < 0.01 and abs(out[1] - 1008.2) < 0.01
    assert _distinct([10.0, 11.0, 50.0], 5) == [10.5, 50.0]


def test_distinct_drops_hour_misreads():
    from sandwich_bot.game import _distinct
    reads = [100.0 + 6268, 100.0 + 2667]       # '1:44:28' and its hour-dropped misread '44:27'
    assert _distinct(reads, 5) == [6368.0]


def test_merge_ground_maps_turned_views_back():
    from sandwich_bot.game import _merge_ground
    from sandwich_bot.vision import Sign
    mid0 = 1500.0
    straight = [Sign(400, 0, 1200, "20:00"), Sign(1300, 0, 960, "16:00"), Sign(1650, 0, 820, "13:40"),
                Sign(2600, 0, 580, "9:40")]                       # the toaster behind the sandwich is hidden
    # turned right: machines moved 700 px left, the pan at 1650 now sits LEFT of the plate's old x,
    # and the hidden toaster's free sign peeks out at 700 (-> 1400 straight on: a toaster)
    turned = [Sign(-300 + 700 - 700, 0, 1200, "20:00"), Sign(600, 0, 960, "16:00"), Sign(950, 0, 820, "13:40"),
              Sign(1900, 0, 580, "9:40"), Sign(700, 0, None, "INSE")]
    reads, frees = _merge_ground([straight, turned], [0.0, 0.0], mid0, 3024.0)
    assert sorted(r for r, _ in reads["toaster"]) == [960, 960, 1200, 1200]
    assert sorted(r for r, _ in reads["pan"]) == [580, 580, 820, 820]
    assert all(sus for r, sus in reads["toaster"] if r == 960)       # by the sandwich straight on
    assert not any(sus for r, sus in reads["pan"] if r == 580)
    assert frees == {"toaster": 1, "pan": 0}


def test_distinct_needs_two_reads_for_a_timer_about_to_end():
    from sandwich_bot.game import _distinct
    now = 1000.0
    assert _distinct([now + 94], 5, now) == []                      # '1:34' once: a partial read
    assert _distinct([now + 94, now + 94.5], 5, now) == [now + 94.25]
    assert _distinct([now + 3000], 5, now) == [now + 3000]          # long timers may be read once


def test_distinct_suspect_reads_need_two():
    from sandwich_bot.game import _distinct
    reads = [(5000.0, True), (5000.5, True), (9000.0, True), (7000.0, False)]
    assert _distinct(reads, 5, 0.0) == [5000.25, 7000.0]


def test_prune_debug_keeps_newest_stamped_frames(tmp_path):
    from sandwich_bot.game import prune_debug
    names = [f"20261209-2{i:05d}_start_pan.jpg" for i in range(10)] + ["latest_scan_ground.jpg", "run_bot.command"]
    for n in names:
        (tmp_path / n).write_text("x")
    assert prune_debug(str(tmp_path), 3) == 7
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == sorted(names[7:10] + ["latest_scan_ground.jpg", "run_bot.command"])


def test_full_scan_keeps_timers_of_machines_we_started(tmp_path):
    p = str(tmp_path / "s.json")
    s = Scheduler(p)
    now = 10_000.0
    s.started("toaster", now + 780, now)            # ours: hidden behind the tower later
    s2 = Scheduler(p)                                # a restart remembers it
    s2.observe("toaster", [4400, 4500, 4600, 4700], free_signs=0, now=now + 5, complete=True)
    assert sorted(r for r in s2.slots["toaster"] if r is not None)[0] == now + 780
    assert s2.unknown_count("toaster", now + 5) == 0
    # a reading that matches it is not counted twice
    s2.observe("toaster", [774, 4400, 4500], free_signs=0, now=now + 5, complete=True)
    assert sum(1 for r in s2.slots["toaster"] if r is not None and abs(r - (now + 780)) < 30) == 1
    # once it has finished it no longer fills a slot
    s2.observe("toaster", [3000], free_signs=1, now=now + 900, complete=True)
    assert now + 780 not in s2.slots["toaster"]
