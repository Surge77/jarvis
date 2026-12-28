"""Who has the floor: the user, or Jarvis, whose voice is turned down or cut off for them."""

from __future__ import annotations

from jarvis.session.ducking import Ducker
from jarvis.session.link import Link
from jarvis.session.ports import Onset, Speaker


class Floor:
    def __init__(self, speaker: Speaker, link: Link, duck_hold_s: float) -> None:
        self._speaker = speaker
        self._link = link
        self._ducker = Ducker(speaker, duck_hold_s)
        self.speech: Onset | None = None  # how what somebody is saying right now began
        self.muted = False  # drop the rest of an answer the user cut off, or all of it

    @property
    def taken(self) -> bool:
        """Between the local detector's onset and the end of speech."""
        return self.speech is not None

    def duck(self) -> None:
        """Maybe echo, a cough, the room: wait for the detector to confirm."""
        self._ducker.duck()

    def restore(self) -> None:
        self._ducker.restore()

    def play(self, pcm: bytes) -> None:
        # In the user's own turn it answers half a sentence: they went on talking. Not over other
        # people, who may never stop: `duck_hold_s` was their time.
        if self.speech is Onset.TURN and not self._ducker.active:
            self._ducker.duck()
        self._speaker.play(pcm)

    def silence(self) -> None:
        """What is playing stops now."""
        self._speaker.flush()
        self._ducker.restore()

    def clear(self) -> None:
        """Nobody has it."""
        if self._speaker.playing:
            self._speaker.flush()
        self._ducker.restore()
        self.speech = None

    def cut_off(self) -> None:
        """The user does not want the rest of this answer, until `interrupted` or its end."""
        self.muted = self._link.generating

    def cut_off_all(self) -> None:
        """Nor the one that has not started yet."""
        self.muted = self._link.generating or self._link.activity.awaited

    def next_question(self) -> None:
        """What starts now belongs to it. The server stops an older answer when the user talks,
        so one that has not started by now never will."""
        self.muted = self.muted and self._link.generating

    def cancel(self) -> None:
        self._ducker.cancel()
