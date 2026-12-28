"""What can go wrong on a live connection, as far as it does not need the SDK to say so."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable

from jarvis.voice.base import KeyRefusedError, QuotaRefusedError, ResumeRefusedError

log = logging.getLogger(__name__)

# A network can go away without a word. By default that takes 40 s to notice, and 10 to close.
SOCKET = {"close_timeout": 1.0, "ping_interval": 10.0, "ping_timeout": 10.0}
_REFUSED = (1007, 1008)  # 1006 is a line that is down
_MAX_UNREADABLE = 20  # in a row


def refusal(code: int | None, said: str, resuming: bool) -> Exception | None:
    """The service answered and said no, if it did. The code is 1007 for a wrong key as well."""
    if "api key" in said.lower():
        return KeyRefusedError(said)
    if "quota" in said.lower():
        return QuotaRefusedError(said)
    return ResumeRefusedError(said) if resuming and code in _REFUSED else None


async def every_message[T](receive: Callable[[], AsyncIterator[T]]) -> AsyncIterator[T]:
    """`receive()` stops after each turn, and the connection outlives turns. It also stumbles, with
    a TypeError, over a kind of message the SDK does not know: that one is left out."""
    unreadable = 0
    while True:
        try:
            async for message in receive():
                unreadable = 0
                yield message
        except TypeError:
            unreadable += 1
            log.warning("ignoring a message the SDK cannot read", exc_info=True)
            if unreadable > _MAX_UNREADABLE:
                raise
