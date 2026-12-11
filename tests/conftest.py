import os
import sys

import cv2
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FIX = os.path.join(ROOT, "tests", "fixtures")

from sandwich_bot.capture import Frame  # noqa: E402

_cache: dict[str, object] = {}


def fixture_frame(name: str) -> Frame:
    path = os.path.join(FIX, name + ".png")
    if not os.path.exists(path):
        pytest.skip(f"fixture {name} missing (run tools/extract_fixtures.py)")
    if name not in _cache:
        _cache[name] = cv2.imread(path)
    return Frame(_cache[name].copy())


@pytest.fixture
def frame():
    return fixture_frame


@pytest.fixture(autouse=True)
def _no_real_screen_state(monkeypatch):
    """Tests never depend on what is on the real screen right now (a system dialog,
    a locked Mac): by default there is neither; a test can say otherwise."""
    from sandwich_bot import roblox
    monkeypatch.setattr(roblox, "blocking_dialog", lambda *a, **k: None)
    monkeypatch.setattr(roblox, "screen_locked", lambda: False)
