"""Sandwicher's settings (``settings.json`` in the data folder).

Written by the app's Settings page, read by the app and the bot. Pure Python
(no AppKit), and always valid: unknown keys are dropped, bad values fall back
to the defaults. The file is private (mode 600): it can hold a Claude API key.
"""
from __future__ import annotations

import copy
import json
import os

from . import keys
from .config import DATA

DEFAULTS: dict = {
    "onboarded": False,
    "hotkeys": copy.deepcopy(keys.DEFAULT),
    "countdown_s": 3,                 # hands-off countdown before starting / resuming
    "auto_pause": True,               # touching the keyboard or trackpad pauses the bot
    "overlay": {"enabled": True, "collapsed": False, "x": None, "y": None},
    "notifications": True,            # Mac notifications when the bot stops or needs help
    "sounds": True,
    "server_link": "",                # private server share link (rejoins after a disconnect)
    "collect_below": 1e15,            # walk to the Collect pad only below this balance (1 Qa)
    "rescue": {"enabled": False, "api_key": ""},
    "auto_restart": True,             # restart the bot if it ever quits unexpectedly
    "verbose": False,
}

COLLECT_CHOICES = (0.0, 1e12, 1e15, 1e18, 1e300)   # never, 1 T, 1 Qa, 1 Qi, always (JSON has no inf)


def path() -> str:
    return os.path.join(DATA, "settings.json")


def _valid_hotkey(v) -> bool:
    return (isinstance(v, dict) and isinstance(v.get("code"), int) and isinstance(v.get("mods"), list)
            and all(m in keys.FLAG for m in v["mods"]) and keys.combo_problem(v["code"], v["mods"]) is None)


def clean(d: dict) -> dict:
    """Defaults merged with the valid parts of ``d``."""
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(d, dict):
        return out
    for k in ("onboarded", "auto_pause", "notifications", "sounds", "auto_restart", "verbose"):
        if isinstance(d.get(k), bool):
            out[k] = d[k]
    if isinstance(d.get("countdown_s"), (int, float)) and not isinstance(d.get("countdown_s"), bool):
        out["countdown_s"] = int(max(0, min(10, d["countdown_s"])))
    if isinstance(d.get("server_link"), str):
        out["server_link"] = d["server_link"].strip()[:500]
    cb = d.get("collect_below")
    if isinstance(cb, (int, float)) and not isinstance(cb, bool) and cb >= 0:
        out["collect_below"] = float(cb)
    hk = d.get("hotkeys")
    if isinstance(hk, dict):
        for slot in ("toggle", "stop"):
            if _valid_hotkey(hk.get(slot)):
                out["hotkeys"][slot] = {"code": hk[slot]["code"],
                                        "mods": [m for m in keys.MOD_ORDER if m in hk[slot]["mods"]]}
        if keys.same(out["hotkeys"]["toggle"], out["hotkeys"]["stop"]):
            out["hotkeys"] = copy.deepcopy(keys.DEFAULT)
    ov = d.get("overlay")
    if isinstance(ov, dict):
        for k in ("enabled", "collapsed"):
            if isinstance(ov.get(k), bool):
                out["overlay"][k] = ov[k]
        for k in ("x", "y"):
            if isinstance(ov.get(k), (int, float)) and not isinstance(ov.get(k), bool):
                out["overlay"][k] = float(ov[k])
    rs = d.get("rescue")
    if isinstance(rs, dict):
        if isinstance(rs.get("enabled"), bool):
            out["rescue"]["enabled"] = rs["enabled"]
        if isinstance(rs.get("api_key"), str):
            out["rescue"]["api_key"] = rs["api_key"].strip()[:300]
    return out


def load(p: str | None = None) -> dict:
    try:
        with open(p or path()) as f:
            return clean(json.load(f))
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULTS)


def save(d: dict, p: str | None = None) -> dict:
    d = clean(d)
    p = p or path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return d


def public(d: dict) -> dict:
    """The settings as shown in the app: never the API key itself."""
    out = copy.deepcopy(d)
    out["rescue"] = {"enabled": d["rescue"]["enabled"], "has_key": bool(d["rescue"]["api_key"])}
    return out
