"""Mac notifications + sound (no network)."""
from __future__ import annotations

import logging
import subprocess

log = logging.getLogger("bot.notify")


def notify(message: str, title: str = "Sandwicher", sound: bool = True) -> None:
    log.warning("NOTIFY: %s", message)
    from . import status
    if status.STATUS.enabled:
        # run by the Sandwicher app: it shows the message (and a Mac notification
        # when the user wants them)
        status.event("notify", text=message, sound=sound)
        return
    msg = message.replace("\\", "/").replace('"', "'")[:240]
    ttl = title.replace('"', "'")
    try:
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{ttl}"'],
                       timeout=5, check=False, capture_output=True)
        if sound:
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:  # pragma: no cover
        log.exception("notification failed")
