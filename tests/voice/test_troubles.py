"""Refusals, and messages that the SDK cannot read."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from jarvis.voice.base import KeyRefusedError, QuotaRefusedError, ResumeRefusedError
from jarvis.voice.troubles import every_message, refusal

# As the service said it on 2026-12-28, with the code it also uses for a stale handle.
BAD_KEY = "1007 None. API key not valid. Please pass a valid API key."


@pytest.mark.parametrize(
    ("code", "said", "resuming", "kind"),
    [
        (1007, BAD_KEY, True, KeyRefusedError),
        (1007, BAD_KEY, False, KeyRefusedError),
        (1011, "You exceeded your current quota", False, QuotaRefusedError),
        (1008, "Session not found", True, ResumeRefusedError),
        (1008, "Policy", False, None),
        (1006, "Abnormal closure.", True, None),
    ],
)
def test_what_a_refusal_means(
    code: int, said: str, resuming: bool, kind: type[Exception] | None
) -> None:
    assert type(refusal(code, said, resuming)) is (kind or type(None))


async def test_an_unreadable_message_is_left_out() -> None:
    turns = [["a", None, "b"], ["c"], []]

    async def receive() -> AsyncIterator[str]:
        if not turns:
            raise ConnectionError
        turn = turns[0]
        while turn:
            if (message := turn.pop(0)) is None:
                raise TypeError("'<=' not supported between 'int' and 'NoneType'")
            yield message
        turns.pop(0)

    seen: list[str] = []
    with pytest.raises(ConnectionError):
        async for message in every_message(receive):
            seen.append(message)
    assert seen == ["a", "b", "c"]


async def test_but_not_for_ever() -> None:
    async def receive() -> AsyncIterator[str]:
        raise TypeError
        yield ""

    with pytest.raises(TypeError):
        async for _ in every_message(receive):
            pass
