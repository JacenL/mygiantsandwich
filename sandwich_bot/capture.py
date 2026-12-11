"""Screen capture (full Retina resolution) and a Frame wrapper with cached OCR."""
from __future__ import annotations

import time

import numpy as np
import objc
import Quartz

from .ocr import TextBox, ocr


def screen_points() -> tuple[float, float]:
    """Main display size in points (the coordinate space for mouse events)."""
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return float(b.size.width), float(b.size.height)


def grab() -> np.ndarray:
    """Whole main screen as a BGR uint8 array at native pixel resolution.

    Needs the Screen Recording permission for the app running Python; without
    it macOS returns only the desktop wallpaper (no windows).
    """
    with objc.autorelease_pool():           # nothing of a capture outlives it
        img = Quartz.CGWindowListCreateImage(
            Quartz.CGRectInfinite,
            Quartz.kCGWindowListOptionOnScreenOnly,
            Quartz.kCGNullWindowID,
            Quartz.kCGWindowImageDefault,
        )
        if img is None:
            raise RuntimeError("screen capture failed (Screen Recording permission?)")
        w = Quartz.CGImageGetWidth(img)
        h = Quartz.CGImageGetHeight(img)
        bpr = Quartz.CGImageGetBytesPerRow(img)
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
        arr = np.frombuffer(data, dtype=np.uint8).reshape(h, bpr // 4, 4)[:, :w, :3]
        return np.ascontiguousarray(arr)


class Frame:
    """One screenshot plus lazily computed, cached OCR results."""

    def __init__(self, img: np.ndarray, ts: float | None = None):
        self.img = img
        self.ts = ts if ts is not None else time.time()
        self.H, self.W = img.shape[:2]
        self._full: list[TextBox] | None = None
        # False when another app was in front at capture time (e.g. the desktop while
        # Roblox opens): such a frame is never acted on or saved (see Game.snap)
        self.roblox = True

    # normalised <-> pixel helpers
    def px(self, nx: float, ny: float) -> tuple[int, int]:
        return int(nx * self.W), int(ny * self.H)

    def roi(self, r) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = r
        return int(x0 * self.W), int(y0 * self.H), int(x1 * self.W), int(y1 * self.H)

    def crop(self, r) -> np.ndarray:
        x0, y0, x1, y1 = self.roi(r)
        return self.img[y0:y1, x0:x1]

    @property
    def text(self) -> list[TextBox]:
        """Full-screen OCR at half scale (~70 ms), cached."""
        if self._full is None:
            self._full = ocr(self.img, scale=0.5)
        return self._full

    def ocr(self, r=None, **kw) -> list[TextBox]:
        """OCR a normalised region at full resolution (not cached)."""
        return ocr(self.img, self.roi(r) if r is not None else None, **kw)

    def find(self, needle: str, *, exact: bool = False) -> list[TextBox]:
        n = needle.lower()
        if exact:
            return [b for b in self.text if b.text.strip().lower() == n]
        return [b for b in self.text if n in b.text.lower()]


def snap() -> Frame:
    return Frame(grab())
