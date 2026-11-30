"""Claude vision 'rescue mode': when scripted recovery fails, ask Claude what
to do next from a screenshot. Claude can only pick ONE action from a fixed
list; every action is executed by the bot's own guarded routines (it can never
click arbitrary coordinates, press Enter/Space, or touch a purchase window
other than via the X-only close routine).
"""
from __future__ import annotations

import base64
import json
import logging

import cv2
import numpy as np

log = logging.getLogger("bot.rescue")

MODEL = "claude-opus-5-5"
# $ per token (Claude Opus 5.5: $4 / $20 per million input / output tokens)
PRICE_IN = 4.0 / 1e6
PRICE_OUT = 20.0 / 1e6

ACTIONS = [
    "press_home",             # click the Home button (teleport to the lever)
    "go_up",                  # click the ▲ floor button
    "rotate_left",            # turn the camera left ~45°
    "rotate_right",           # turn the camera right ~45°
    "walk_forward", "walk_back", "walk_left", "walk_right",   # short step
    "close_purchase_window",  # close a Robux purchase window with its X (never Buy)
    "click_reconnect",        # press Reconnect on a 'Disconnected' box
    "rejoin_server",          # quit and rejoin the private server
    "wait",                   # do nothing for a few seconds (e.g. loading)
    "stop_and_alert",         # stop the bot and notify the human
]

SYSTEM = """You are the recovery advisor for an automation script that plays the Roblox game "My Giant Sandwich" on a Mac.
The script normally: presses Home (teleports to a lever), holds E on "Pull Lever" until a target food (Toaster Strudel, Raspberry or Kiwi) is on the pedestal, buys it with E ("Buy Food"), walks to an empty machine (toaster / pan on the ground floor, cutting board on the top floor reached with the ▲ button), presses E on "Insert", then clicks the machine's lever/knob/knife.
Something unexpected happened and the scripted recovery failed. Look at the screenshot and pick the single best next action to get back to a normal state (in the game, standing at the lever after pressing Home).

Hard rules:
- Never suggest anything that could spend Robux or real money. If a purchase window ("Buy Robux and item", "Buy", "payment method will be charged") is visible, the only acceptable action is close_purchase_window.
- If a "Disconnected" box is visible, choose click_reconnect.
- If the Roblox app home/menu or a loading screen is visible instead of the game, choose wait (loading) or rejoin_server (menus).
- If the game HUD is visible (orange Home button at the top), usually choose press_home.
- If you cannot tell what is going on, or something looks unsafe, choose stop_and_alert.
Reply only with the JSON object."""

SCHEMA = {
    "type": "object",
    "properties": {
        "observation": {"type": "string"},
        "action": {"type": "string", "enum": ACTIONS},
    },
    "required": ["observation", "action"],
    "additionalProperties": False,
}


class Rescue:
    def __init__(self, api_key: str | None, sched, daily_cap_usd: float = 1.0, enabled: bool = True):
        self.sched = sched
        self.cap = daily_cap_usd
        self.client = None
        if enabled and api_key:
            import anthropic
            self.client = anthropic.Anthropic(api_key=api_key, timeout=60.0, max_retries=2)

    @property
    def available(self) -> bool:
        return self.client is not None and self.sched.spent_today() < self.cap

    def ask(self, img: np.ndarray, context: str) -> tuple[str, str] | None:
        """Return (action, observation) or None if unavailable/failed."""
        if not self.available:
            log.info("rescue unavailable (no key, disabled, or daily cap $%.2f reached)", self.cap)
            return None
        h, w = img.shape[:2]
        small = cv2.resize(img, (1280, int(1280 * h / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            return None
        b64 = base64.standard_b64encode(buf.tobytes()).decode("ascii")
        import anthropic
        try:
            resp = self.client.beta.messages.create(
                model=MODEL,
                max_tokens=4000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=SYSTEM,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                        {"type": "text", "text": f"Context from the script: {context}"},
                    ],
                }],
            )
        except anthropic.AuthenticationError:
            log.error("rescue: invalid ANTHROPIC_API_KEY; disabling rescue mode")
            self.client = None
            return None
        except anthropic.RateLimitError:
            log.warning("rescue: rate limited")
            return None
        except anthropic.APIStatusError as e:
            log.warning("rescue: API error %s: %s", e.status_code, e.message)
            return None
        except anthropic.APIConnectionError:
            log.warning("rescue: network error")
            return None
        u = resp.usage
        cost = (u.input_tokens or 0) * PRICE_IN + (u.output_tokens or 0) * PRICE_OUT
        self.sched.add_spend(cost)
        self.sched.count("rescues")
        if resp.stop_reason == "refusal":
            log.warning("rescue: request declined (%s)", getattr(resp.stop_details, "category", None))
            return None
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            log.warning("rescue: unparsable reply %r", text[:200])
            return None
        action = data.get("action")
        if action not in ACTIONS:
            return None
        log.warning("rescue (%.3f USD, today %.2f): %s -> %s", cost, self.sched.spent_today(),
                    data.get("observation", "")[:200], action)
        return action, data.get("observation", "")
