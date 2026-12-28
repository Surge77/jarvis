"""A network that has gone away without a word holds nobody up for long (ADR-0053)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable

import pytest

from helpers import wait_until
from jarvis.session import renewal
from jarvis.session.answer import Answer
from jarvis.session.events import LinkSettings, LinkState
from jarvis.session.link import Link
from jarvis.voice.base import HeardText, Picture, TurnComplete, Usage
from jarvis.voice.fake import FakeBackend

QUICK = LinkSettings(
    backoff_s=(0.01, 0.01), poll_s=0.005, connect_s=0.05, send_s=0.05, silent_s=0.08, close_s=0.05
)
Make = Callable[[LinkSettings], Link]


@pytest.fixture
def fake() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
async def link(fake: FakeBackend) -> AsyncIterator[Link]:
    started = Link(fake, QUICK)
    started.start()
    await wait_until(lambda: started.state is LinkState.READY)
    yield started
    await started.close()


async def reconnected(link: Link, times: int = 1) -> None:
    await wait_until(lambda: link.generation == 1 + times and link.state is LinkState.READY)


async def test_nobody_waits_for_a_stalled_send_and_nothing_is_lost(
    fake: FakeBackend, link: Link
) -> None:
    await link.send_audio(b"\x01\x00")
    fake.stalled = True
    started = time.monotonic()
    for n in range(2, 5):
        await link.send_audio(bytes([n, 0]))
    await link.end_turn()
    assert time.monotonic() - started < QUICK.send_s
    assert link.busy  # so nobody recycles it, or closes the microphone

    fake.sent.clear()
    await wait_until(lambda: link.state is LinkState.CONNECTING)
    fake.stalled = False
    await reconnected(link)
    assert [s.payload for s in fake.sent] == [bytes([n, 0]) for n in range(1, 5)] + [None]
    assert link.cold


async def test_a_tool_result_does_not_wait_for_ever(fake: FakeBackend, link: Link) -> None:
    fake.stalled = True
    assert not await link.send_tool_result(1, Answer("c1", "probe", {}))
    fake.stalled = False
    await reconnected(link)


async def test_long_speech_gets_more_time(fake: FakeBackend, link: Link) -> None:
    fake.stalled = True
    await link.send_turn(b"\x00" * 32_000, "note")  # a second of it
    await asyncio.sleep(4 * QUICK.send_s)
    assert link.generation == 1


def test_a_picture_counts_like_speech_of_its_size() -> None:
    picture = Picture(b"\x00" * 64_000, "the screen")
    assert Answer("c1", "look", {}, picture=picture).seconds == 2.0
    assert Answer("c1", "look", {}).seconds == 0.0


async def test_a_connection_that_never_opens_is_given_up(fake: FakeBackend, link: Link) -> None:
    fake.hung = True
    fake.drop_connection()
    await wait_until(lambda: len(link.attempts) >= 2)
    fake.hung = False
    await reconnected(link)


async def test_the_talk_key_shortens_the_wait_for_the_next_try(
    fake: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(renewal, "_RETRY_GAP_S", 0.01)
    fake.fail_connects = 1
    link = Link(fake, LinkSettings(backoff_s=(30.0,)))
    link.start()
    await wait_until(lambda: len(link.attempts) == 1)
    await asyncio.sleep(0.05)
    assert link.state is LinkState.CONNECTING
    link.ensure_ready()
    await wait_until(lambda: link.state is LinkState.READY)
    await link.close()


async def test_but_not_below_a_second_however_often_it_is_pressed(fake: FakeBackend) -> None:
    fake.fail_connects = 3
    link = Link(fake, LinkSettings(backoff_s=(30.0, 30.0)))
    link.start()
    for _ in range(20):
        link.ensure_ready()
        await asyncio.sleep(0.005)
    assert len(link.attempts) == 1
    await link.close()


async def test_a_server_that_says_nothing_at_all_to_a_question_is_left(
    fake: FakeBackend, link: Link
) -> None:
    await link.send_text("are you there?")
    await reconnected(link)
    assert fake.sent_kinds().count("text") == 2  # asked once more
    await reconnected(link, 2)
    assert fake.sent_kinds().count("text") == 2  # and not for ever


@pytest.mark.parametrize("sign", [HeardText("are"), TurnComplete(), Usage(1, 1)])
async def test_any_word_of_it_is_enough(
    fake: FakeBackend, link: Link, sign: HeardText | TurnComplete | Usage
) -> None:
    await link.send_text("are you there?")
    fake.emit(sign)
    await asyncio.sleep(3 * QUICK.silent_s)
    assert link.generation == 1


async def test_silence_after_streamed_speech_is_normal(fake: FakeBackend, link: Link) -> None:
    await link.send_audio(b"\x01\x00")  # noise
    await link.end_turn()
    await asyncio.sleep(3 * QUICK.silent_s)
    assert link.generation == 1


async def test_a_question_cancelled_while_it_is_being_sent_stays_away(
    fake: FakeBackend, link: Link
) -> None:
    fake.stalled = True
    await link.send_text("delete everything")
    link.forget_input()
    link.activity.write_off()
    fake.stalled = False
    await reconnected(link)
    await asyncio.sleep(0.05)
    assert fake.sent_kinds() == []
