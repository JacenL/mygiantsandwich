"""Pure text helpers: fuzzy food matching, label parsing, timers, money.

Kept free of any screen/OS code so it can be unit tested on OCR strings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .config import FOODS

RARITIES = ["Common", "Uncommon", "Rare", "Epic", "Legendary", "Mythic", "Secret", "Exotic", "Divine"]

_SUFFIX = {"": 1.0, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12, "QA": 1e15, "QI": 1e18, "SX": 1e21, "SP": 1e24}


def norm(s: str) -> str:
    """lowercase, keep letters/digits/space only, collapse spaces."""
    s = s.lower()
    s = re.sub(r"[^a-z0-9 ]+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def match_food(text: str) -> tuple[str | None, float]:
    """Best target food for an OCR line -> (food key or None, score)."""
    best, best_r = None, 0.0
    t = norm(text)
    if not t:
        return None, 0.0
    for key, food in FOODS.items():
        r = SequenceMatcher(None, t, norm(food.name)).ratio()
        if r > best_r:
            best, best_r = key, r
    if best is None:
        return None, 0.0
    target = norm(FOODS[best].name)
    if len(target) > 4:
        need = 0.86
    else:  # short names ('kiwi'): one wrong letter allowed, same length + first letter
        need = 0.75 if (len(t) == len(target) and t[:1] == target[:1]) else 0.95
        # or the exact name plus one stray stroke OCR adds at the end ('Kiwil', 'Kiwi|')
        if len(t) == len(target) + 1 and t.startswith(target) and t[-1] in "il1|!":
            return best, 1.0
    return (best, best_r) if best_r >= need else (None, best_r)


def match_food_loose(text: str) -> str | None:
    """A target name embedded in merged OCR text ('INSER Kiwi', 'SEKiwi').
    Only ever used together with a matching price."""
    t = norm(text).replace(" ", "")
    for key, food in FOODS.items():
        n = norm(food.name).replace(" ", "")
        if len(n) >= 4 and n in t:
            return key
    return None


def match_rarity(text: str) -> str | None:
    t = norm(text)
    if not t or len(t) > 12:
        return None
    best = max(RARITIES, key=lambda r: SequenceMatcher(None, t, r.lower()).ratio())
    return best if SequenceMatcher(None, t, best.lower()).ratio() >= 0.75 else None


_PRICE = re.compile(r"\$?\s*([0-9]+(?:[.,][0-9]+)?)\s*(K|M|B|T|QA|QI|SX|SP)?\b", re.I)


def parse_money(text: str) -> float | None:
    """'$29.08Qa' -> 2.908e16 ; '$458.69B/s' -> 4.5869e11 ; None if unparsable."""
    t = text.replace(" ", "").replace(",", ".")
    # common OCR slips: 'Qa' read as '0a'/'Oa'/'Q0'; '$O' for '$0'
    t = re.sub(r"(?<=\d)[0Oo][aA]\b", "Qa", t)
    t = re.sub(r"(?<=\d)Q[0Oo]\b", "Qa", t)
    t = re.sub(r"^\$[Oo]$", "$0", t)
    m = re.search(r"\$?([0-9]+(?:\.[0-9]+)?)(Qa|Qi|Sx|Sp|K|M|B|T)?", t, re.I)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    suf = (m.group(2) or "").upper()
    return val * _SUFFIX.get(suf, 1.0)


def price_matches(text: str, food_key: str) -> bool:
    """Tolerant price check ('$1TT' still counts as '$17T' for strudel)."""
    want = FOODS[food_key].price
    a, b = norm(text).replace(" ", ""), norm(want).replace(" ", "")
    if not a:
        return False
    if a == b:
        return True
    return SequenceMatcher(None, a, b).ratio() >= 0.75


@dataclass
class Label:
    food: str | None          # matched target key, or None for a non-target
    name: str                 # raw OCR name line
    rarity: str | None
    price: str | None
    cx: float
    cy: float
    confident: bool           # name+(rarity or price) agree

    def __repr__(self) -> str:
        tag = self.food or "-"
        return f"Label({self.name!r} [{tag}] {self.rarity} {self.price} ok={self.confident})"


def parse_label(boxes) -> Label | None:
    """Find the lever label among OCR boxes (Name / Rarity / Price stacked).

    Strategy: locate a rarity word; the name is the closest line directly above
    it, the price the closest line below. If no rarity was read, fall back to a
    strong target-name match on its own.
    """
    rar_boxes = [(b, match_rarity(b.text)) for b in boxes]
    rar_boxes = [(b, r) for b, r in rar_boxes if r]
    best: Label | None = None

    def aligned(b, rb) -> bool:  # label lines are centre-aligned
        return abs(b.cx - rb.cx) < 0.5 * max(b.w, rb.w) * 0.6 + 18

    for rb, rarity in rar_boxes:
        above = [b for b in boxes if b is not rb and b.cy < rb.cy and aligned(b, rb)
                 and rb.cy - b.cy < 3.5 * rb.h and not re.search(r"\d{1,2}:\d{2}", b.text)]
        below = [b for b in boxes if b is not rb and b.cy > rb.cy and aligned(b, rb)
                 and b.cy - rb.cy < 3.5 * rb.h]
        if not above:
            continue
        name_b = min(above, key=lambda b: rb.cy - b.cy)
        price_b = min(below, key=lambda b: b.cy - rb.cy) if below else None
        food, score = match_food(name_b.text)
        price_txt = price_b.text if price_b else None
        confident = False
        if food:
            confident = rarity == "Secret" or (price_txt is not None and price_matches(price_txt, food))
        else:
            loose = match_food_loose(name_b.text)
            if loose and rarity == "Secret" and price_txt is not None and price_matches(price_txt, loose):
                food, confident = loose, True
        lab = Label(food, name_b.text, rarity, price_txt, name_b.cx, name_b.cy, confident)
        if best is None or (lab.food and not best.food):
            best = lab
    if best is not None:
        return best
    # no rarity line read: accept only a very strong target-name match
    for b in boxes:
        food, score = match_food(b.text)
        if food and score >= 0.95:
            return Label(food, b.text, None, None, b.cx, b.cy, False)
    return None


_T_HMS = re.compile(r"^(\d{1,2})[:.;](\d{2})[:.;](\d{2})$")
_T_MS = re.compile(r"^(\d{1,2})[:.;](\d{2})$")
_T_HMS_NOCOLON = re.compile(r"^([0-2])(\d{2})[:.;](\d{2})$")   # '159:58' -> 1:59:58


def parse_timer(text: str) -> int | None:
    """'1:29:59' -> 5399 ; '53:26' -> 3206 ; '159:58' -> 7198 ; else None."""
    t = text.strip().strip(".-_'\"").replace(" ", "")
    t = t.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1")
    m = _T_HMS.match(t)
    if m:
        h, mm, ss = map(int, m.groups())
        return h * 3600 + mm * 60 + ss if mm < 60 and ss < 60 else None
    m = _T_HMS_NOCOLON.match(t)
    if m:
        h, mm, ss = map(int, m.groups())
        return h * 3600 + mm * 60 + ss if mm < 60 and ss < 60 else None
    m = _T_MS.match(t)
    if m:
        mm, ss = map(int, m.groups())
        return mm * 60 + ss if ss < 60 else None
    return None


def _digits_seconds(d: str) -> int | None:
    """A machine timer's digits without colons -> seconds: 'SS' never, 'MSS',
    'MMSS', 'HMMSS' (cook times stay under two hours)."""
    if len(d) == 5:
        h, mm, ss = int(d[0]), int(d[1:3]), int(d[3:])
        return h * 3600 + mm * 60 + ss if h <= 2 and mm < 60 and ss < 60 else None
    if len(d) in (3, 4):
        mm, ss = int(d[:-2]), int(d[-2:])
        return mm * 60 + ss if ss < 60 else None
    return None


def misread_of(text: str, expected_s: float, tol: float = 90.0) -> bool:
    """Could this timer text be a timer at ``expected_s`` read short? A thin '1'
    is easily lost ('2:32' of '21:32', live: a pan's timer read 19 min short), so
    is the hour ('6:25' of '1:06:25'), and a screen cut off by held food shows
    hours and minutes as if they were minutes and seconds ('1:13' of '1:13:05').
    Each such misread had the bot fetch food for a machine nowhere near free."""
    t = text.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1").strip()
    if not re.fullmatch(r"[\d:;.,' ]+", t):
        return False                        # not a timer at all
    d = re.sub(r"\D", "", t)
    if not d:
        return False
    cands = {_digits_seconds(d[:i] + "1" + d[i:]) for i in range(len(d) + 1)}
    base = parse_timer(t)
    if base is None:
        base = _digits_seconds(d)
    if base is not None and base < 3600:
        cands.add(base + 3600)
    if len(d) == 3 and int(d[0]) <= 2 and int(d[1:]) < 60:
        cands.add(int(d[0]) * 3600 + int(d[1:]) * 60 + 30)
    return any(c is not None and abs(c - expected_s) <= tol for c in cands)


# prompt action texts --------------------------------------------------------
ALLOWED_ACTIONS = {"Pull Lever", "Buy Food", "Insert"}
FORBIDDEN_ACTION_WORDS = ("finish", "sandwich info", "robux", "buy robux", "purchase")


def classify_action(text: str) -> str | None:
    """Map an OCR'd prompt action line to an allowed action, else None.

    Matching is deliberately strict: 'INSERT FOOD' (a machine sign) is NOT the
    'Insert' prompt, and anything mentioning finish/robux is never allowed.
    """
    raw = text.strip()
    low = raw.lower()
    if any(w in low for w in FORBIDDEN_ACTION_WORDS):
        return None
    for a in ALLOWED_ACTIONS:
        if raw == a:
            return a
    # tolerate small OCR slips but keep case/length discipline
    for a in ALLOWED_ACTIONS:
        if raw[:1] == a[:1] and abs(len(raw) - len(a)) <= 1 and SequenceMatcher(None, raw, a).ratio() >= 0.85:
            return a
    return None


def is_forbidden_action(text: str) -> bool:
    low = text.lower()
    return any(w in low for w in FORBIDDEN_ACTION_WORDS)
