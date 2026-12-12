"""All tunable numbers in one place.

Screen positions are *normalised* (0..1 of the full screen) so they do not
depend on the capture resolution. Values measured from the user's recordings
(3024x1964 fullscreen Roblox, Classic camera). Anything here can be overridden
by a ``config.json`` file in the project root (same keys, nested dicts merge).
"""
from __future__ import annotations

import copy
import json
import os
import sys
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "Sandwicher"
FROZEN = bool(getattr(sys, "frozen", False))     # running inside the packaged Sandwicher.app


def _data_dir() -> str:
    """Where state.json, settings, logs and debug frames live: $SANDWICHER_HOME, else
    ~/Library/Application Support/Sandwicher for the packaged app, else the project
    folder (running from source)."""
    d = os.environ.get("SANDWICHER_HOME")
    if d:
        return os.path.abspath(os.path.expanduser(d))
    if FROZEN:
        return os.path.join(os.path.expanduser("~/Library/Application Support"), APP_NAME)
    return ROOT


DATA = _data_dir()


@dataclass(frozen=True)
class Food:
    key: str            # short id
    name: str           # exact label text
    machine: str        # toaster | pan | board
    floor: str          # ground | top
    cook_s: int         # timer start value in seconds
    price: str          # label price text
    start_sign: str     # sign text after Insert
    income_bps: float   # income added (B/s) -- only used for tie-breaking/logs
    priority: int       # lower = preferred when several are wanted


FOODS: dict[str, Food] = {
    "kiwi": Food("kiwi", "Kiwi", "board", "top", 105 * 60, "$20.5T", "CLICK KNIFE", 1.17, 0),
    "raspberry": Food("raspberry", "Raspberry", "pan", "ground", 120 * 60, "$23.5T", "CLICK KNOB", 1.35, 1),
    "strudel": Food("strudel", "Toaster Strudel", "toaster", "ground", 90 * 60, "$17T", "CLICK LEVER", 1.0, 2),
}
FOOD_BY_MACHINE = {f.machine: f for f in FOODS.values()}

DEFAULTS: dict = {
    "machines_per_type": 5,
    # boards told apart from the spot the floor button lands on, with routes like
    # the toaster and pan rows (false: the older turn round upstairs, the boards
    # tracked as a group)
    "board_routes": True,
    # the bot stops itself above this memory footprint (the app starts a fresh one)
    "memory_limit_mb": 1500,
    # ---------------------------------------------------------------- screen
    "screen": {
        # Roblox GUI buttons (top bar)
        "home_btn": [0.650, 0.075],
        "floor_btn": [0.500, 0.075],
        "floor_btn_roi": [0.475, 0.035, 0.525, 0.115],
        "home_btn_roi": [0.585, 0.045, 0.715, 0.105],
        # where the character stands on screen in Classic camera (feet)
        "char_anchor": [0.500, 0.600],
        # lever label (Name / Rarity / Price) search area in the Home view
        "label_roi": [0.28, 0.08, 0.72, 0.40],
        # Trash button (only visible while holding food)
        "trash_roi": [0.43, 0.915, 0.57, 0.985],
        # band holding the ground machine screens in the Home view
        "ground_timer_band": [0.0, 0.24, 1.0, 0.42],
        # never click inside these (paid buttons, Trash, Roblox menu)
        "no_click": [
            [0.885, 0.15, 1.00, 0.75],   # right-side Robux/2X Money buttons
            [0.42, 0.90, 0.58, 1.00],    # Trash
            [0.00, 0.00, 0.15, 0.11],    # Roblox menu / chat / settings
            [0.00, 0.88, 0.25, 1.00],    # money counter (harmless, keep clear)
        ],
    },
    # ---------------------------------------------------------- colours (HSV, OpenCV 0..180)
    "highlight_hsv": {
        "toaster": [[64, 45, 70], [80, 140, 165]],
        "pan": [[54, 95, 35], [90, 210, 130]],     # live glow measured at H 57-65
        "board": [[25, 120, 160], [38, 200, 235]],
    },
    "highlight_min_area_frac": 0.0006,   # of screen area (≈3.5k px at 3024x1964)
    "hover_hsv": [[45, 90, 70], [85, 255, 255]],
    "hover_min_delta_frac": 0.00008,     # green pixels gained when hovering a part
    # only walk to the Collect pad when the balance (bottom left) is below this
    "collect_below": 1e15,               # 1 Qa
    # a loaded-but-unstarted pan's knob pulses dark<->bright green (live: H 58-71, S 115-150, V 60-160)
    "part_hsv": [[50, 70, 40], [82, 220, 215]],
    "part_min_area_frac": 0.002,         # ≈12k px at 3024x1964 (the knob up close is ≈85k)
    # a machine's start part pulses green until clicked: green in every frame, V swinging by >= pulse_min_dv
    "pulse_hsv": [[48, 35, 40], [88, 255, 240]],
    "pulse_min_dv": 20,
    "pulse_min_area_frac": 0.0004,       # ≈2.4k px (the toaster's lever bar is ≈7k)
    # ---------------------------------------------------------------- timing
    "timing": {
        "lever_hold_s": 0.15,         # live: 12/12 pulls registered (0.35 was needlessly long)
        "label_poll_s": 0.0,          # each read already takes ~0.1 s
        "label_wait_s": 3.0,          # 'Secret' reveals can take ~2 s to become readable
        "max_pulls": 300,
        "after_home_s": 1.0,
        "after_floor_s": 1.2,
        "ready_margin_s": 3,
        "lead_time_s": 45,
        "switch_margin_s": 120,       # drop the held food if another machine frees this much sooner
        "trash_lookahead_s": 300,     # ...and only once that machine is this close to freeing
        "anti_afk_every_s": 480,
        "safety_check_every_s": 30,
        "unknown_recheck_s": 300,
        "row_recheck_s": 1200,        # idle: read a machine row again after this long
        "confirm_fresh_s": 300,       # before fetching for the row that frees first: read it unless this fresh
    },
    # ----------------------------------------------------------------- servo
    "servo": {
        "tol_x": 0.04,
        "tol_y": 0.05,
        "min_ms": 70,
        "max_ms": 380,
        "max_steps": 40,
        "rotate_key_ms": 350,
    },
    # ---------------------------------------------------------------- rescue
    "rescue": {
        "enabled": True,
        "daily_cap_usd": 1.00,
    },
    # how the camera is turned: "keys" (Left/Right arrows) or "drag" (right mouse drag)
    "rotate_method": "keys",
    "rotate_drag_pts": 120,
    "roblox": {
        "place_id": 139546619723000,
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | None = None) -> dict:
    path = path or os.path.join(DATA, "config.json")
    cfg = copy.deepcopy(DEFAULTS)
    if os.path.exists(path):
        with open(path) as f:
            cfg = _merge(cfg, json.load(f))
    return cfg


def load_env() -> dict[str, str]:
    """Secrets and links, without exporting them globally: KEY=VALUE pairs from
    .env in the data folder, then the Sandwicher app's settings (server link,
    Claude API key), then the process environment."""
    env: dict[str, str] = {}
    p = os.path.join(DATA, ".env")
    if os.path.exists(p):
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    from . import settings
    st = settings.load()
    if st.get("server_link"):
        env["ROBLOX_SERVER_LINK"] = st["server_link"]
    if st["rescue"].get("api_key"):
        env["ANTHROPIC_API_KEY"] = st["rescue"]["api_key"]
    for k in ("ROBLOX_SERVER_LINK", "ANTHROPIC_API_KEY"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env
