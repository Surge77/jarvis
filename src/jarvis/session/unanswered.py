"""What the user said last, until an answer to it begins (ADR-0053).

The server knows nothing of a turn that it had not answered when the connection was lost, not even
if that is resumed. So what went out of it is kept here, in memory only, to be sent again.
"""

from __future__ import annotations

from dataclasses import replace

from jarvis.session.buffer import BYTES_PER_SECOND, Pending
from jarvis.voice.base import AudioOut, ToolCall, VoiceEvent

MAX_AUDIO_S = 30.0  # as for the second try: the latest is what counts

LATE = (
    "[This reaches you late. If somebody asks or tells you something here, answer it now, and do "
    "not mention the delay. If it is just noise, or people talking to each other, say nothing at "
    "all.]"
)


class Unanswered:
    def __init__(self) -> None:
        self._sent: list[Pending] = []
        self._audio_bytes = 0
        self._over = False  # the server had all of it

    @property
    def half_sent(self) -> bool:
        """The server has the start of a turn, and not its end."""
        return bool(self._sent) and not self._over

    def sent(self, item: Pending) -> None:
        """This has gone out."""
        if self._over:
            self.forget()
        self._sent.append(item)
        self._audio_bytes += len(item.audio)
        while self._audio_bytes > MAX_AUDIO_S * BYTES_PER_SECOND and len(self._sent) > 1:
            self._audio_bytes -= len(self._sent.pop(0).audio)
        self._over = item.wants_answer

    def observe(self, event: VoiceEvent) -> None:
        """An answer that has begun is not asked for again: a tool may have done its work, and
        the user has heard the start of it."""
        if self._over and isinstance(event, AudioOut | ToolCall):
            self.forget()

    def forget(self) -> None:
        self._sent, self._audio_bytes, self._over = [], 0, False

    def take(self) -> list[Pending]:
        """What has to go out again on a new connection: the start of a sentence as it was, a
        whole question in one piece. Not a third time: the question itself may be the reason."""
        items, over = self._sent, self._over
        self.forget()
        if not over:
            return items
        if any(item.again for item in items):
            return []
        last = items[-1]
        if last.kind != "end_turn":
            return [replace(last, again=True)]
        audio = b"".join(item.audio for item in items)
        shown = [item for item in items if item.picture is not None]
        if not audio:
            return []
        picture, batch = (shown[-1].picture, shown[-1].batch) if shown else (None, 0)
        return [Pending("turn", audio, LATE, picture, batch, again=True)]
