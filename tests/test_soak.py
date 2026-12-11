"""Memory soak tests: the bot reads the screen thousands of times an hour, so
anything that keeps a little per call adds up (live: the OCR kept every image,
~6 MB a read, until macOS killed the bot and the Mac struggled). Each call here
runs well past the warm-up; the footprint must stay flat."""
import pytest

from sandwich_bot import roblox, sysmon
from sandwich_bot.ocr import ocr


def _fixture(frame, name):
    return frame(name).img


def test_ocr_keeps_no_memory(frame):
    img = _fixture(frame, "home_view_standard")
    for _ in range(25):                              # warm-up: models, caches, pools
        ocr(img, scale=0.5)
    before = sysmon.footprint_mb()
    for _ in range(80):
        ocr(img, scale=0.5)
    grew = sysmon.footprint_mb() - before
    assert grew < 80, f"OCR footprint grew {grew:.0f} MB over 80 reads"   # leaking: ~480 MB


def test_roi_ocr_keeps_no_memory(frame):
    img = _fixture(frame, "hub_left_row")
    h, w = img.shape[:2]
    roi = (0, int(0.15 * h), int(0.885 * w), int(0.65 * h))
    for _ in range(20):
        ocr(img, roi)
    before = sysmon.footprint_mb()
    for _ in range(50):
        ocr(img, roi)
    grew = sysmon.footprint_mb() - before
    assert grew < 80, f"region OCR footprint grew {grew:.0f} MB over 50 reads"   # leaking: ~400 MB


def test_focus_checks_keep_no_memory():
    for _ in range(200):
        roblox.frontmost_is_roblox()
    before = sysmon.footprint_mb()
    for _ in range(3000):
        roblox.frontmost_is_roblox()
        roblox.is_running()
    grew = sysmon.footprint_mb() - before
    assert grew < 4, f"focus checks grew {grew:.1f} MB over 3000 calls"


def test_memory_readings_work():
    assert sysmon.footprint_mb() and sysmon.footprint_mb() > 1
    assert sysmon.footprint_mb(10 ** 7) is None              # no such process: None, never a hang
    assert sysmon.free_memory_percent() is None or 0 <= sysmon.free_memory_percent() <= 100


@pytest.mark.parametrize("w,h", [(3024, 1964)])
def test_capture_sized_images_convert_without_keeping_them(w, h):
    """The OCR's image conversion alone, at full screen size."""
    from sandwich_bot.ocr import _to_cgimage
    import numpy as np
    img = np.zeros((h, w, 3), np.uint8)
    for _ in range(5):
        _to_cgimage(img)
    before = sysmon.footprint_mb()
    for _ in range(40):
        _to_cgimage(img)
    grew = sysmon.footprint_mb() - before
    assert grew < 60, f"conversion kept {grew:.0f} MB over 40 full-screen images"   # leaking: ~950 MB
