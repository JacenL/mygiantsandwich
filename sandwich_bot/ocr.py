"""Apple Vision text recognition for numpy (BGR) images.

All boxes are returned in *pixel coordinates of the full image passed in*
(top-left origin), even when a region of interest is used.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import objc
import Quartz
import Vision
from Foundation import NSData


@dataclass(frozen=True)
class TextBox:
    text: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    def __repr__(self) -> str:  # compact for logs
        return f"{self.text!r}@({self.cx:.0f},{self.cy:.0f}) c={self.conf:.2f}"


_COLORSPACE = Quartz.CGColorSpaceCreateDeviceRGB()


def _to_cgimage(img_bgr: np.ndarray):
    """A CGImage of the pixels. The data provider owns an NSData copy, so both go
    away with the image: a bytes-backed CGDataProviderCreateWithData (no release
    callback) kept every image's pixels forever -- about 6 MB per full-screen read,
    measured: +1.3 GB after 200 reads, against a flat ~250 MB this way."""
    rgba = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGBA)
    h, w = rgba.shape[:2]
    # alloc/init, not dataWithBytes: an autoreleased copy outlives the image unless
    # the caller happens to drain a pool (measured: 900 MB over 40 full screens)
    data = NSData.alloc().initWithBytes_length_(rgba.tobytes(), rgba.nbytes)
    provider = Quartz.CGDataProviderCreateWithCFData(data)
    return Quartz.CGImageCreate(
        w, h, 8, 32, w * 4, _COLORSPACE,
        Quartz.kCGImageAlphaNoneSkipLast, provider, None, False,
        Quartz.kCGRenderingIntentDefault,
    )


def ocr(
    img: np.ndarray,
    roi: tuple[int, int, int, int] | None = None,
    *,
    fast: bool = False,
    min_conf: float = 0.3,
    scale: float = 1.0,
) -> list[TextBox]:
    """Recognise text in ``img`` (BGR).

    roi   -- (x0, y0, x1, y1) in pixels; only that part is read.
    fast  -- use Vision's fast mode (less accurate, ~3x quicker).
    scale -- optionally downscale the crop first (speed); boxes are mapped back.
    """
    H, W = img.shape[:2]
    ox = oy = 0
    crop = img
    if roi is not None:
        x0, y0, x1, y1 = (int(max(0, roi[0])), int(max(0, roi[1])),
                          int(min(W, roi[2])), int(min(H, roi[3])))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return []
        crop = img[y0:y1, x0:x1]
        ox, oy = x0, y0
    if scale != 1.0:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ch, cw = crop.shape[:2]
    out: list[TextBox] = []
    with objc.autorelease_pool():
        cg = _to_cgimage(np.ascontiguousarray(crop))
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, None)
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(1 if fast else 0)  # 0 = accurate, 1 = fast
        req.setUsesLanguageCorrection_(False)
        req.setRecognitionLanguages_(["en-US"])
        ok, _err = handler.performRequests_error_([req], None)
        if not ok:
            return []
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            cand = cands[0]
            conf = float(cand.confidence())
            if conf < min_conf:
                continue
            bb = obs.boundingBox()  # normalised, origin bottom-left
            bx, by = bb.origin.x, bb.origin.y
            bw, bh = bb.size.width, bb.size.height
            x0 = ox + bx * cw / scale
            x1 = ox + (bx + bw) * cw / scale
            y0 = oy + (1 - by - bh) * ch / scale
            y1 = oy + (1 - by) * ch / scale
            text = str(cand.string()).strip()
            if text:
                out.append(TextBox(text, conf, x0, y0, x1, y1))
    return out
