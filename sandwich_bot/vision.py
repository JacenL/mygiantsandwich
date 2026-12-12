"""Screen understanding: prompts, labels, highlights, buttons, dialogs, timers."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import cv2
import numpy as np

from . import textmatch as tm
from .capture import Frame
from .ocr import TextBox, ocr

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_E_KEY = cv2.cvtColor(cv2.imread(os.path.join(_ASSETS, "e_key.png")), cv2.COLOR_BGR2GRAY)
_X_BTN = cv2.cvtColor(cv2.imread(os.path.join(_ASSETS, "purchase_x.png")), cv2.COLOR_BGR2GRAY)
E_KEY_MIN = 0.80
X_BTN_MIN = 0.85


def _gray(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def _match(gray: np.ndarray, tmpl: np.ndarray, roi=None):
    """Best template match -> (score, (cx, cy)) in full-image pixels."""
    ox = oy = 0
    g = gray
    if roi is not None:
        x0, y0, x1, y1 = (max(0, int(v)) for v in roi)
        g = gray[y0:y1, x0:x1]
        ox, oy = x0, y0
    if g.shape[0] < tmpl.shape[0] or g.shape[1] < tmpl.shape[1]:
        return 0.0, (0, 0)
    r = cv2.matchTemplate(g, tmpl, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(r)
    return float(mx), (ox + loc[0] + tmpl.shape[1] // 2, oy + loc[1] + tmpl.shape[0] // 2)


# ----------------------------------------------------------------- prompts
@dataclass
class Prompt:
    action: str | None     # allowed action ("Pull Lever" / "Buy Food" / "Insert") or None
    raw: str               # raw action text as read
    obj: str               # object text line above the action ('' if none)
    x: int                 # E-icon centre (px)
    y: int
    score: float

    @property
    def forbidden(self) -> bool:
        return tm.is_forbidden_action(self.raw) or tm.is_forbidden_action(self.obj)

    def __repr__(self) -> str:
        return f"Prompt({self.obj + ' / ' if self.obj else ''}{self.raw!r} -> {self.action})"


_E_KEY_HALF = cv2.resize(_E_KEY, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)


def find_e_key(frame: Frame) -> tuple[float, int, int] | None:
    """The prompt's E icon -> (score, x, y) px, or None. Found at half scale (~40 ms
    instead of ~150-350 ms), then confirmed at full resolution in a small window:
    the score that decides is still the full-resolution one."""
    x0, y0, x1, y1 = 0, int(0.10 * frame.H), int(0.885 * frame.W), int(0.92 * frame.H)
    half = cv2.resize(_gray(frame.img[y0:y1, x0:x1]), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    s_half, (hx, hy) = _match(half, _E_KEY_HALF)
    if s_half < 0.65:
        return None
    cx, cy = x0 + hx * 2, y0 + hy * 2
    r = 44
    score, (ix, iy) = _match(_gray(frame.img), _E_KEY, (cx - r, cy - r, cx + r, cy + r))
    if score < E_KEY_MIN:
        return None
    return score, ix, iy


def prompt_rect(x: int, y: int) -> tuple[int, int, int, int]:
    """Pixel box of the prompt panel whose E icon is at (x, y). Prompt panels can
    be clicked in Roblox (a 'Finish Food' one opens a Robux purchase): never click here."""
    return x - 45, y - 85, x + 480, y + 60


def on_prompt_panel(frame: Frame, x: float, y: float) -> bool:
    """Is pixel (x, y) on the prompt panel shown in this frame (if any)?"""
    k = find_e_key(frame)
    if k is None:
        return False
    x0, y0, x1, y1 = prompt_rect(k[1], k[2])
    return x0 <= x <= x1 and y0 <= y <= y1


def find_prompt(frame: Frame) -> Prompt | None:
    """The on-screen ProximityPrompt (E key + text), read at full resolution."""
    # never look inside the top bar / right-side buttons for prompts
    k = find_e_key(frame)
    if k is None:
        return None
    score, ix, iy = k
    # the prompt panel is ~450 px wide to the right of the key; text is white
    boxes = ocr(frame.img, (ix + 35, iy - 75, ix + 470, iy + 50))
    boxes = [b for b in boxes if b.x0 > ix + 20 and b.x0 < ix + 160 and _whiteish(frame.img, b)]
    if not boxes:
        return Prompt(None, "", "", ix, iy, score)
    # action line: vertically centred on the key (or just below it when an
    # object line is present); object line sits above it, smaller.
    cand = [b for b in boxes if iy - 30 <= b.cy <= iy + 40]
    if not cand:
        return Prompt(None, "", "", ix, iy, score)
    action_b = max(cand, key=lambda b: (b.h, b.cy))
    above = [b for b in boxes if b.cy < action_b.cy - 0.4 * action_b.h]
    obj = " ".join(b.text for b in above).strip()
    return Prompt(tm.classify_action(action_b.text), action_b.text, obj, ix, iy, score)


def _panel(frame: Frame, p: Prompt) -> np.ndarray:
    """The prompt panel's text shapes: bright, unsaturated pixels, softened so a
    pixel or two of drift still matches. The panel is see-through, so the scene
    behind it (the character pulling the lever) is left out this way."""
    x0, y0 = max(0, p.x + 35), max(0, p.y - 75)
    x1, y1 = min(frame.W, p.x + 470), min(frame.H, p.y + 50)
    hsv = cv2.cvtColor(frame.img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] > 190) & (hsv[..., 1] < 60)).astype(np.float32)
    return cv2.GaussianBlur(m, (0, 0), 2.0)


def prompt_signature(frame: Frame, p: Prompt) -> np.ndarray:
    """Text shapes of a prompt that was read, a little inset (see same_prompt)."""
    return _panel(frame, p)[6:-6, 6:-6].copy()


def same_prompt(frame: Frame, p: Prompt, sig: np.ndarray) -> bool:
    """True only if the E icon is where ``p`` was and the panel's text shapes match
    ``sig`` (from a prompt that was read). Anything different (other text, text
    fading after a pull) -> False, and the caller reads the prompt properly."""
    return same_prompt_detail(frame, p, sig)[0]


def same_prompt_detail(frame: Frame, p: Prompt, sig: np.ndarray) -> tuple[bool, str]:
    s = 24
    x0, y0 = p.x - 32 - s, p.y - 32 - s
    if x0 < 0 or y0 < 0 or p.x + 32 + s > frame.W or p.y + 32 + s > frame.H:
        return False, "edge"
    score, (cx, cy) = _match(_gray(frame.img[y0:p.y + 32 + s, x0:p.x + 32 + s]), _E_KEY)
    if score < E_KEY_MIN or abs(x0 + cx - p.x) > 4 or abs(y0 + cy - p.y) > 4:
        return False, f"key {score:.2f} at {x0 + cx - p.x:+d},{y0 + cy - p.y:+d}"
    panel = _panel(frame, p)
    if panel.shape[0] < sig.shape[0] or panel.shape[1] < sig.shape[1] or sig.sum() < 200:
        return False, "no text"
    best = float(cv2.matchTemplate(panel, sig, cv2.TM_CCOEFF_NORMED).max())
    return best >= 0.85, f"text match {best:.2f}"


def _whiteish(img: np.ndarray, b: TextBox) -> bool:
    """Prompt text is white/grey; machine signs are green, labels are coloured."""
    c = img[int(b.y0):int(b.y1), int(b.x0):int(b.x1)]
    if c.size == 0:
        return False
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    bright = hsv[..., 2] > 150
    if bright.sum() < 10:
        return False
    return float((hsv[..., 1][bright] < 70).mean()) > 0.6


# ------------------------------------------------------------------- label
LABEL_ROI = (0.0, 0.05, 0.885, 0.62)   # wide: the label moves with the camera angle


# at Home with the camera squared on the plate; read at half scale: same results
# on every fixture label, ~90 ms instead of ~190 ms for the wide area
ROLL_LABEL_ROI = (0.34, 0.12, 0.66, 0.40)


def read_label(frame: Frame, roi=None, scale: float = 1.0) -> tm.Label | None:
    return tm.parse_label(frame.ocr(roi or LABEL_ROI, scale=scale))


# --------------------------------------------------------------- holding
def holding_food(frame: Frame, roi=None) -> bool:
    """Red 'Trash' button visible at the bottom centre => carrying food.

    Colour alone is not enough (the red pedestal can fill that area when the
    camera zooms in), so the word 'Trash' must also be read there.
    """
    r = roi or (0.43, 0.915, 0.57, 0.985)
    c = frame.crop(r)
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    red = ((hsv[..., 0] < 8) | (hsv[..., 0] > 172)) & (hsv[..., 1] > 150) & (hsv[..., 2] > 110)
    if float(red.mean()) < 0.22:
        return False
    return any(tm.ratio(b.text, "Trash") >= 0.7 or "trash" in b.text.lower() for b in frame.ocr(r))


# --------------------------------------------------------------- top bar
def _orange_frac(c: np.ndarray) -> float:
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 0] >= 5) & (hsv[..., 0] <= 22) & (hsv[..., 1] > 140) & (hsv[..., 2] > 170)
    return float(m.mean())


def home_visible(frame: Frame) -> bool:
    """The Home button is clearly visible: in the game, though perhaps off our
    own plot (the floor button disappears there)."""
    home = frame.crop((0.585, 0.050, 0.715, 0.098))
    if _orange_frac(home) <= 0.6:
        return False
    # dialogs (Disconnected, purchase) blur/dim the HUD: the Home text loses its sharpness
    sharp = cv2.Laplacian(cv2.cvtColor(home, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
    return sharp > 800


def hud_present(frame: Frame) -> bool:
    """Roblox's own top bar is on screen (the orange Home button, perhaps dimmed by a
    dialog). False for anything else, e.g. the desktop while Roblox is still opening:
    such a capture is never examined for dialogs, acted on, or saved."""
    c = frame.crop((0.585, 0.050, 0.715, 0.098))
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 0] >= 5) & (hsv[..., 0] <= 22) & (hsv[..., 1] > 100) & (hsv[..., 2] > 60)
    return float(m.mean()) > 0.3


def in_game(frame: Frame) -> bool:
    """Home button + floor button clearly visible => in the game HUD, on our plot.

    (False while a dialog dims the screen or a toast covers the top bar.)
    """
    return _orange_frac(frame.crop((0.485, 0.047, 0.515, 0.096))) > 0.3 and home_visible(frame)


def floor(frame: Frame) -> str | None:
    """'ground' when the button shows ▲ (go up), 'top' when it shows ▼."""
    c = frame.crop((0.488, 0.050, 0.512, 0.094))
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    orange = (hsv[..., 0] >= 4) & (hsv[..., 0] <= 25) & (hsv[..., 1] > 120)
    m = (hsv[..., 2] > 170) & ~orange
    ys, _xs = np.nonzero(m)
    if len(ys) < 200:
        return None
    y0, y1 = ys.min(), ys.max()
    third = max(1, (y1 - y0) // 3)
    top = m[y0:y0 + third].sum()
    bot = m[y1 - third:y1 + 1].sum()
    r = top / (bot + 1)
    if r < 0.6:
        return "ground"   # ▲ (narrow apex at top, wide base at bottom)
    if r > 1.6:
        return "top"      # ▼
    return None


# ------------------------------------------------------------- highlights
@dataclass
class Blob:
    area: int
    cx: int
    cy: int
    x0: int
    y0: int
    x1: int
    y1: int


def green_blobs(frame: Frame, machine: str, cfg: dict) -> list[Blob]:
    """Empty machines of ``machine`` type glow green while you hold its food."""
    lo, hi = cfg["highlight_hsv"][machine]
    hsv = cv2.cvtColor(frame.img, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
    m[: int(0.11 * frame.H)] = 0
    for r in cfg["screen"]["no_click"]:
        x0, y0, x1, y1 = frame.roi(r)
        m[y0:y1, x0:x1] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((21, 21), np.uint8))
    n, _lab, st, cen = cv2.connectedComponentsWithStats(m)
    min_area = cfg["highlight_min_area_frac"] * frame.W * frame.H
    blobs = [Blob(int(st[i, 4]), int(cen[i][0]), int(cen[i][1]), int(st[i, 0]), int(st[i, 1]),
                  int(st[i, 0] + st[i, 2]), int(st[i, 1] + st[i, 3]))
             for i in range(1, n) if st[i, 4] >= min_area]
    return sorted(blobs, key=lambda b: -b.area)


def glow_at(frame: Frame, cfg: dict, x: float, y: float) -> bool:
    """Does an empty machine glow (any machine type's highlight) under the prompt
    whose E icon is at (x, y)? Holding food, Roblox shows 'Insert' at EVERY empty
    machine, but only those that take the held food glow (measured live: a
    raspberry held at a toaster gets 'Insert' and no glow, and E does nothing)."""
    for m in cfg["highlight_hsv"]:
        for b in green_blobs(frame, m, cfg):
            w, h = b.x1 - b.x0, b.y1 - b.y0
            if b.x0 - 0.3 * w <= x <= b.x1 + 0.3 * w and b.y0 - 0.6 * h <= y <= b.y1 + 0.6 * h:
                return True
    return False


@dataclass
class Target:
    blob: Blob
    has_sign: bool


def _is_free_sign(text: str, machine: str | None = None) -> bool:
    """An empty machine's sign: boards (top floor) say PLACE FOOD, toasters and
    pans INSERT FOOD -- a ground sign seen through the floor opening is no board."""
    low = text.lower().replace(" ", "")
    if machine == "board":
        return "place" in low or low.startswith("pla")
    if machine in ("toaster", "pan"):
        # also only its start or end peeking out past the sandwich or its flag
        # ('INSE', 'RT FOOD'); a board's PLACE FOOD ends in 'efood'
        return "insert" in low or low.startswith("ins") or low.endswith("tfood")
    return any(k in low for k in ("insertfood", "placefood", "insert", "place", "food"))


def machine_targets(frame: Frame, machine: str, cfg: dict, unsigned_ok: bool = False) -> list[Target]:
    """Highlighted (empty) machines, best first.

    A blob is trusted when a free-machine sign ('INSERT FOOD'/'PLACE FOOD') is
    on or just above it; that rules out other green-grey things such as the
    lever base. Large blobs without a readable sign are kept as fallbacks.
    """
    blobs = green_blobs(frame, machine, cfg)
    if not blobs:
        return []
    signs = [b for b in frame.text if _is_free_sign(b.text, machine) and not _whiteish(frame.img, b)]
    out: list[Target] = []
    for bl in blobs:
        w, h = bl.x1 - bl.x0, bl.y1 - bl.y0
        has = any(bl.x0 - 0.5 * w <= s.cx <= bl.x1 + 0.5 * w and bl.y0 - 2.2 * h <= s.cy <= bl.y1 + 0.3 * h
                  for s in signs)
        if has:
            out.append(Target(bl, has))
    if not out and unsigned_ok and machine != "board":
        # a glow whose sign the flag or sandwich hides: only at the height of the
        # machine row, and never the Collect pad under its label (upstairs the
        # sandwich tower comes through the floor in nearly the board colour: never)
        labels = [b for b in frame.text if tm.ratio(b.text, "Collect") >= 0.8]
        for bl in blobs:
            if not (0.22 * frame.H <= bl.cy <= 0.48 * frame.H):
                continue
            if any(abs(bl.cx - c.cx) < 0.1 * frame.W and 0 <= bl.cy - c.cy < 0.2 * frame.H for c in labels):
                continue
            out.append(Target(bl, False))
    # unsigned blobs are only a last resort (could be a timer screen or the lever)
    if any(t.has_sign for t in out):
        out = [t for t in out if t.has_sign]
    out.sort(key=lambda t: (not t.has_sign, -t.blob.area))
    return out


def is_free_sign(text: str, machine: str | None = None) -> bool:
    """An empty machine's sign of this type (PLACE FOOD: a board)."""
    return _is_free_sign(text, machine)


def free_signs(frame: Frame, machine: str) -> list:
    """Readable free-machine signs of this type in view ('PLACE FOOD' upstairs),
    the biggest (nearest) first."""
    out = [b for b in frame.text if _is_free_sign(b.text, machine) and not _whiteish(frame.img, b)]
    return sorted(out, key=lambda b: -(b.y1 - b.y0))


def green_parts(frame: Frame, cfg: dict) -> list[Blob]:
    """Solid green parts in view, biggest first. A loaded but unstarted pan's
    knob glows solid green (measured live: H 55-63, S 100-150, V 100-160) until
    it is clicked; empty pans' knobs are dark blue. Thin green sign lettering
    is removed by an opening, and the paid buttons are masked out."""
    lo, hi = cfg["part_hsv"]
    hsv = cv2.cvtColor(frame.img, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
    m[: int(0.11 * frame.H)] = 0
    for r in cfg["screen"]["no_click"]:
        x0, y0, x1, y1 = frame.roi(r)
        m[y0:y1, x0:x1] = 0
    k = max(5, int(0.008 * frame.H) | 1)          # ~15 px at 1964 px tall
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    n, _lab, st, cen = cv2.connectedComponentsWithStats(m)
    min_area = cfg["part_min_area_frac"] * frame.W * frame.H
    out = []
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in st[i])
        if a >= min_area and a / float(w * h) >= 0.45:
            out.append(Blob(a, int(cen[i][0]), int(cen[i][1]), x, y, x + w, y + h))
    return sorted(out, key=lambda b: -b.area)


def pulsing_parts(frames: list[Frame], cfg: dict) -> list[Blob]:
    """Green parts whose brightness pulses across ``frames`` (a still camera,
    frames ~0.2 s apart covering at least one ~1.2 s pulse), biggest first.

    A loaded machine's start part pulses green until it is clicked (measured
    live on the pan knob: V 69..117, H 57..74). Static greens -- sign lettering,
    timer digits, the kiwi, lettuce -- do not; a timer digit that changes is not
    green in every frame, so it is excluded too."""
    lo, hi = (np.array(v, np.uint8) for v in cfg["pulse_hsv"])
    s = 0.5                                     # half resolution is plenty
    green_all = None
    vmin = vmax = None
    for f in frames:
        hsv = cv2.cvtColor(cv2.resize(f.img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
        g = cv2.inRange(hsv, lo, hi) > 0
        v = hsv[..., 2]
        if green_all is None:
            green_all, vmin, vmax = g, v.copy(), v.copy()
        else:
            green_all &= g
            np.minimum(vmin, v, out=vmin)
            np.maximum(vmax, v, out=vmax)
    if green_all is None:
        return []
    m = (green_all & ((vmax.astype(np.int16) - vmin) >= cfg["pulse_min_dv"])).astype(np.uint8) * 255
    h, w = m.shape
    m[: int(0.11 * h)] = 0
    for r in cfg["screen"]["no_click"]:
        x0, y0, x1, y1 = int(r[0] * w), int(r[1] * h), int(r[2] * w), int(r[3] * h)
        m[y0:y1, x0:x1] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, st, _cen = cv2.connectedComponentsWithStats(m)
    min_area = cfg["pulse_min_area_frac"] * w * h
    # where a click may land (the same limits Game uses before clicking)
    ok = np.zeros((h, w), bool)
    ok[int(0.12 * h):int(0.9 * h), int(0.02 * w):int(0.88 * w)] = True
    for r in cfg["screen"]["no_click"]:
        x0, y0, x1, y1 = int(r[0] * w), int(r[1] * h), int(r[2] * w), int(r[3] * h)
        ok[y0:y1, x0:x1] = False
    out = []
    for i in range(1, n):
        x, y, bw, bh, a = (int(v) for v in st[i])
        if a < min_area:
            continue
        # cx, cy: a point ON the part inside the clickable area, as central as possible
        # (a long part like the knife can reach under the bottom limit)
        ys, xs = np.nonzero((lab == i) & ok)
        if len(xs) == 0:
            continue
        mx, my = xs.mean(), ys.mean()
        j = int(np.argmin((xs - mx) ** 2 + (ys - my) ** 2))
        out.append(Blob(int(a / s / s), int(xs[j] / s), int(ys[j] / s),
                        int(x / s), int(y / s), int((x + bw) / s), int((y + bh) / s)))
    return sorted(out, key=lambda b: -b.area)


def hover_green(img: np.ndarray, cfg: dict) -> int:
    """Count of strongly green pixels (hover-highlighted part) in an image crop."""
    lo, hi = cfg["hover_hsv"]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return int(cv2.countNonZero(cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))))


# ----------------------------------------------------------------- collect
@dataclass
class Collect:
    x: float
    y: float
    value: float | None
    raw: str
    h: float = 0.0          # text height in pixels


def find_collect(frame: Frame) -> Collect | None:
    hits = [b for b in frame.text if b.text.lower().strip(" .-") in ("collect", "collest", "coliect", "co11ect")
            or tm.ratio(b.text, "Collect") >= 0.8]
    if not hits:
        return None
    c = max(hits, key=lambda b: b.h)
    # value line under the word, read at full resolution (half-scale OCR
    # turns 'Qa' into '00')
    h = max(c.h, 12)
    boxes = ocr(frame.img, (c.cx - 6 * h, c.y1 - 0.2 * h, c.cx + 6 * h, c.y1 + 2.6 * h))
    val, raw = None, ""
    vals = [b for b in boxes if "$" in b.text or re.search(r"\d", b.text)]
    if vals:
        vb = min(vals, key=lambda b: abs(b.cx - c.cx) + abs(b.cy - c.cy))
        raw = vb.text
        val = tm.parse_money(vb.text)
    return Collect(c.cx, c.cy, val, raw, c.h)


def read_balance(frame: Frame) -> float | None:
    """The player's money (bottom-left, e.g. '$32.58Qa')."""
    vals = []
    for b in frame.ocr((0.0, 0.90, 0.25, 0.995)):
        if "$" not in b.text:
            continue
        v = tm.parse_money(b.text)
        # past $1K the counter always shows a suffix ('$43.24Qa'): a bare '$43.24'
        # means the suffix was not read (live: two needless collects), not $43
        if v and (v >= 1000 or "." not in b.text):
            vals.append(v)
    return max(vals) if vals else None


CLICK_FOOD = {"lever": "strudel", "knob": "raspberry", "knife": "kiwi"}


def click_signs(frame: Frame) -> list[tuple[str, TextBox]]:
    """Machines that were loaded but never started: their sign says 'CLICK LEVER/KNOB/KNIFE'."""
    out = []
    for b in frame.text:
        low = b.text.lower().replace(" ", "")
        if "click" in low or "cl1ck" in low:
            for word, food in CLICK_FOOD.items():
                if word in low:
                    out.append((food, b))
    return out


# ------------------------------------------------------------------ timers
@dataclass
class Sign:
    x: float
    y: float
    seconds: int | None    # None => free sign (INSERT/PLACE FOOD)
    text: str
    h: float = 0.0         # text height in pixels


def read_signs(frame: Frame, roi) -> list[Sign]:
    """Machine screens inside a normalised region: timers and free signs."""
    out: list[Sign] = []
    for b in frame.ocr(roi):
        t = b.text.strip()
        low = t.lower().replace(" ", "")
        # a free sign, also when only its start peeks out ('INSE' behind the sandwich)
        if "insertfood" in low or "placefood" in low or low in ("insert", "food") or low.startswith(("inse", "plac")):
            out.append(Sign(b.cx, b.cy, None, t, b.h))
            continue
        s = tm.parse_timer(t)
        if s is not None and 0 <= s <= 3 * 3600:
            out.append(Sign(b.cx, b.cy, s, t, b.h))
    return out


@dataclass
class MSign:
    """A machine's screen: a running timer, free ('INSERT FOOD' / 'PLACE FOOD'),
    or loaded but never started ('CLICK LEVER/KNOB/KNIFE': ``pending``)."""
    x: float               # centre, px
    y: float
    h: float               # text height, px
    kind: str              # 'timer' | 'free' | 'pending'
    seconds: int | None    # timers only
    food: str | None       # pending only: the food inside
    text: str

    def __repr__(self) -> str:
        what = {"timer": f"{self.seconds}s", "free": "FREE", "pending": f"CLICK({self.food})"}[self.kind]
        return f"MSign({self.text!r} {what} @{self.x:.0f},{self.y:.0f} h{self.h:.0f})"


def classify_sign(text: str) -> tuple[str, int | None, str | None] | None:
    """A machine screen's text -> (kind, seconds, food) or None. Tolerates partial
    reads ('INSERU', 'RT FOOD', 'CLCKLEVER', 'K LEVER') of signs seen at an angle."""
    t = text.strip()
    low = t.lower().replace(" ", "")
    if not low:
        return None
    for word, food in CLICK_FOOD.items():
        if word in low or (word == "lever" and "levr" in low):
            return "pending", None, food
    if ("insert" in low or "nsert" in low or low.startswith(("inse", "plac")) or "placefood" in low
            or low.endswith(("tfood", "efood", "foood")) or low in ("insert", "food")):
        return "free", None, None
    s = tm.parse_timer(t)
    if s is None:
        s = _timer_missing_colons(t)
    if s is not None and 0 <= s <= 3 * 3600:
        return "timer", s, None
    return None


_LOOSE_HMS = re.compile(r"^([0-2])[:.;]?(\d{2})[:.;]?(\d{2})$")
_LOOSE_MS = re.compile(r"^(\d{1,2})(\d{2})$")


def _timer_missing_colons(text: str) -> int | None:
    """A machine screen's timer read with a colon dropped: '11733' (1:17:33),
    '1:2717' (1:27:17), '5713' (57:13). Only used on machine screens, whose
    numbers are always timers."""
    t = text.strip().strip(".-_'\"").replace(" ", "")
    t = t.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1")
    m = _LOOSE_HMS.match(t)
    if m:
        h, mm, ss = map(int, m.groups())
        return h * 3600 + mm * 60 + ss if mm < 60 and ss < 60 else None
    m = _LOOSE_MS.match(t)
    if m:
        mm, ss = map(int, m.groups())
        return mm * 60 + ss if ss < 60 else None
    return None


def machine_signs(frame: Frame, roi, min_h: float = 0.0) -> list[MSign]:
    """Machine screens inside a normalised region, read at full resolution.
    ``min_h``: ignore text shorter than this fraction of the screen height (the
    far-away screens of other players' plots). White text (prompts such as
    'Pull Lever') is not a machine screen: those are green."""
    out = []
    for b in frame.ocr(roi):
        if b.h < min_h * frame.H:
            continue
        c = classify_sign(b.text)
        if c is None or _whiteish(frame.img, b):
            continue
        out.append(MSign(b.cx, b.cy, b.h, c[0], c[1], c[2], b.text))
    return sorted(out, key=lambda s: s.x)


def _bar_band(img: np.ndarray, s: MSign, dy: float) -> tuple[int, int, int] | None:
    """One band across a board's screen, ``dy`` text heights from the timer's
    middle: (where the bar starts, where its dark green ends, where it ends) in px,
    or None unless the band is plain bar from bezel to bezel -- dark green, then
    black (live: the knife across it shows as grey blade or black handle with
    white dots; the blade can also end a band early, as if it were the bezel)."""
    h = s.h
    y = int(round(s.y + dy * h))
    x0, x1 = int(max(0, s.x - 3.5 * h)), int(min(img.shape[1], s.x + 3.5 * h))
    if y < 1 or y + 2 > img.shape[0] or x1 - x0 < 20:
        return None
    hsv = cv2.cvtColor(img[y - 1:y + 2, x0:x1].mean(axis=0).astype(np.uint8)[None], cv2.COLOR_BGR2HSV)[0]
    hue, sat, val = (hsv[:, i].astype(int) for i in range(3))
    cls = np.full(len(hsv), "o")
    cls[(sat < 45) & (val > 90)] = "w"                                   # bezel (or the blade)
    cls[(hue >= 35) & (hue <= 85) & (sat > 90) & (val >= 45)] = "g"      # bar: elapsed
    cls[val < 45] = "k"                                                  # bar: to go
    runs: list[list] = []                                                # [class, start, length]
    for i, c in enumerate(cls):
        if runs and runs[-1][0] == c:
            runs[-1][2] += 1
        else:
            runs.append([c, i, 1])
    mid = int(s.x) - x0
    i = next((j for j, r in enumerate(runs) if r[1] <= mid < r[1] + r[2]), None)

    def bar(r):
        return r[0] in "gk" or r[2] <= 2                  # specks of 1-2 px are edges

    if i is None or not bar(runs[i]):
        return None
    a = i
    while a > 0 and bar(runs[a - 1]):
        a -= 1
    b = i
    while b + 1 < len(runs) and bar(runs[b + 1]):
        b += 1
    if a == 0 or b == len(runs) - 1 or runs[a - 1][0] != "w" or runs[b + 1][0] != "w":
        return None                                       # not bezel at both ends
    seq: list[list] = []
    for r in runs[a:b + 1]:
        if r[0] in "gk" and r[2] > 2:
            if seq and seq[-1][0] == r[0]:
                seq[-1][2] = r[1] + r[2] - seq[-1][1]
            else:
                seq.append(list(r))
    kinds = "".join(r[0] for r in seq)
    if kinds not in ("g", "k", "gk"):
        return None                                       # something across the bar
    start, end = runs[a][1], runs[b][1] + runs[b][2]
    green = seq[0][1] + seq[0][2] if kinds[0] == "g" else start
    if sum(r[2] for r in seq) < 0.85 * (end - start):
        return None
    return start, green, end


def board_fill(frame: Frame, s: MSign) -> float | None:
    """How far a cutting board has cut (0..1), from its screen's progress bar: dark
    green fills it from the left, black after (live, 2026-12-11: elapsed / 105 min
    to within ~2.5 %). The knife sweeping over the screen changes the timer's
    leading digit; this tells such reads from true ones. Read in bands just above
    and below the digits: both must be plain bar, turning black where they start
    to (a screen seen at an angle slants: up to ~8 px between the bands, live); one
    ending early (the blade over its black part) leaves the other. None when they
    do not agree (the knife across them) or the screen is too small."""
    if s.kind != "timer" or s.h < 12:
        return None
    up = _bar_band(frame.img, s, -0.65)
    down = _bar_band(frame.img, s, 0.6)
    if up is None or down is None:
        return None
    tol = max(3.0, 0.15 * s.h)
    shift = down[0] - up[0]
    if abs(down[1] - up[1] - shift) > tol:
        return None                                       # not turning black alike
    wide = max(up, down, key=lambda q: q[2] - q[0])
    if wide[2] - wide[0] < 2.5 * s.h:
        return None
    if abs(down[2] - up[2] - shift) <= tol:
        return ((up[1] - up[0]) / (up[2] - up[0]) + (down[1] - down[0]) / (down[2] - down[0])) / 2
    return (wide[1] - wide[0]) / (wide[2] - wide[0])


def toaster_body_above(frame: Frame, s: MSign) -> float:
    """How much of the area just above a machine screen is a toaster's grey body
    (0..1). A toaster's screen sits on its body; a pan's stands on its own with
    the room or the sandwich behind it (measured: toasters 0.43-0.60, pans 0.10-0.26)."""
    h = s.h
    w = max(3.2 * h, 60.0)
    x0, x1 = int(max(0, s.x - 0.5 * w)), int(max(0, s.x + 0.5 * w))
    y0, y1 = int(max(0, s.y - 3.0 * h)), int(max(0, s.y - 1.0 * h))
    c = frame.img[y0:y1, x0:x1]
    if c.size == 0:
        return 0.0
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    return float(((hsv[..., 1] < 45) & (hsv[..., 2] > 110) & (hsv[..., 2] < 235)).mean())


def is_toaster_screen(frame: Frame, s: MSign) -> bool:
    return toaster_body_above(frame, s) >= 0.35


def assign_row(signs: list[MSign], expected: list[float], width: float, tol: float = 0.045,
               max_shift: float = 0.10, heights: list[float] | None = None,
               height: float | None = None) -> dict[int, MSign]:
    """Match the screens read in a hub view to the row's machines, whose screens
    are expected at normalised x positions ``expected`` (left to right). The whole
    view may be shifted a little (camera a degree or two off): the shift that
    matches the most screens is used. Each machine gets at most one screen.

    Screens are evenly spaced, so a view shifted by one machine can match as many
    screens as the right one (e.g. when the end machine is cut off). ``heights``
    (expected text heights, fraction of ``height`` px) settle it: the row's
    nearest machine has by far the biggest screen."""
    xs = [s.x / width for s in signs]
    best_shift, best_score = 0.0, None
    cands = {0.0} | {x - e for x in xs for e in expected if abs(x - e) <= max_shift}
    for d in sorted(cands, key=abs):
        pairs = _greedy(xs, expected, d, tol)
        score = float(len(pairs))
        if heights is not None and height and pairs:
            # each screen read at a size unlike its machine's costs up to ~1 match
            score -= sum(min(1.0, abs(np.log(max(signs[i].h, 1.0) / (heights[k] * height))) / 1.2)
                         for k, i in pairs.items())
        if best_score is None or score > best_score + 1e-9:
            best_shift, best_score = d, score
    return {k: signs[i] for k, i in _greedy(xs, expected, best_shift, tol).items()}


def _greedy(xs: list[float], expected: list[float], shift: float, tol: float) -> dict[int, int]:
    pairs = sorted((abs(x - shift - e), i, k) for i, x in enumerate(xs) for k, e in enumerate(expected)
                   if abs(x - shift - e) <= tol)
    used_i, used_k, out = set(), set(), {}
    for _, i, k in pairs:
        if i not in used_i and k not in used_k:
            used_i.add(i)
            used_k.add(k)
            out[k] = i
    return out


def find_text(boxes: list[TextBox], pattern: str) -> list[TextBox]:
    rx = re.compile(pattern, re.I)
    return [b for b in boxes if rx.search(b.text)]


# ----------------------------------------------------- dialogs / app states
@dataclass
class PurchaseWindow:
    title: TextBox | None
    buy: TextBox | None
    x_point: tuple[int, int] | None   # px of the close X (validated), else None
    x_score: float


_PURCHASE_CUES = r"buy robux|robux and item|payment method|will be charged|terms of use|purchase|buy item|confirm purchase"


def purchase_window(frame: Frame) -> PurchaseWindow | None:
    """Detect a Roblox purchase dialog and locate its close X safely."""
    cues = find_text(frame.text, _PURCHASE_CUES)
    if not cues:
        return None
    title = next((b for b in cues if re.search(r"buy robux|robux and item|buy item|purchase", b.text, re.I)), cues[0])
    buys = [b for b in frame.text if b.text.strip().lower() == "buy"]
    buy = max(buys, key=lambda b: b.h) if buys else None
    # X: template match on the title's row, to the right of the title
    g = _gray(frame.img)
    row = (title.x1, title.y0 - 70, min(frame.W, title.x1 + 0.30 * frame.W), title.y1 + 70)
    score, (xx, xy) = _match(g, _X_BTN, row)
    x_point = None
    if score >= X_BTN_MIN:
        ok = True
        if buy is not None:
            if np.hypot(xx - buy.cx, xy - buy.cy) < 150 or xy > buy.y0:
                ok = False
        if abs(xy - title.cy) > 80:
            ok = False
        if ok:
            x_point = (xx, xy)
    return PurchaseWindow(title, buy, x_point, score)


@dataclass
class Disconnect:
    reconnect: TextBox | None
    text: str


def disconnected(frame: Frame) -> Disconnect | None:
    # the word itself ('Connected' alone scores 0.86 against it, so no fuzzy ratio)
    d = [b for b in frame.text if "isconnect" in tm.norm(b.text).replace(" ", "") or "error code" in b.text.lower()]
    if not d:
        return None
    rec = [b for b in frame.text if re.match(r"^rec\w{2,6}t$", b.text.strip().lower())]
    return Disconnect(rec[0] if rec else None, " | ".join(b.text for b in d))


def loading_screen(frame: Frame) -> bool:
    t = " ".join(b.text.lower() for b in frame.text)
    return "goofy sandwiches" in t and not in_game(frame)
