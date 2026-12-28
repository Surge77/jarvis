"""What the user is told when the connection goes."""

from __future__ import annotations

from jarvis.session.events import Disconnected
from jarvis.voice.base import KeyRefusedError, QuotaRefusedError

OFFLINE = "Cannot reach the voice service. Press the talk key to retry."
KEY_REFUSED = "Google does not accept the API key. Correct GEMINI_API_KEY and start Jarvis again."
USED_UP = "Google's free limit is used up for now. Try again shortly."
LOST = "The connection was lost before Jarvis was done. Please ask again."


def notice(lost: Disconnected, *, waiting: bool) -> str | None:
    """`waiting`: the user is expecting something."""
    if lost.reason == "offline":
        match lost.why:
            case KeyRefusedError():
                return KEY_REFUSED
            case QuotaRefusedError():
                return USED_UP
            case _:
                return OFFLINE
    return LOST if waiting and lost.mid_turn and not lost.again else None
