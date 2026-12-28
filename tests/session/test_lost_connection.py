"""What the user said is not lost with a connection, and what they no longer want is (ADR-0053)."""

from __future__ import annotations

import asyncio

import pytest

from helpers import wait_until
from jarvis.session.events import LinkState
from jarvis.session.notices import KEY_REFUSED, LOST, OFFLINE, USED_UP
from jarvis.session.ports import State
from jarvis.session.unanswered import LATE
from jarvis.voice.base import (
    AudioOut,
    Interrupted,
    KeyRefusedError,
    QuotaRefusedError,
    ToolCall,
    TurnComplete,
)
from session_rig import Rig

ONE, TWO, THREE = b"\x01\x00", b"\x02\x00", b"\x03\x00"


async def say(rig: Rig, *parts: bytes) -> None:
    rig.session.voice_onset()
    for part in parts:
        await rig.session.send_audio(part)
    await rig.session.end_turn()


async def drop(rig: Rig) -> None:
    rig.fake.sent.clear()
    before = rig.session.link.generation
    rig.fake.drop_connection()
    link = rig.session.link
    await wait_until(lambda: link.generation > before and link.state is LinkState.READY)


def turns(rig: Rig) -> list[tuple[bytes, str]]:
    return [s.payload for s in rig.fake.sent if s.kind == "turn"]


async def test_a_question_lost_with_the_connection_is_asked_again(rig: Rig) -> None:
    await say(rig, ONE, TWO)
    await drop(rig)

    assert turns(rig) == [(ONE + TWO, LATE)]
    assert rig.session.state is State.THINKING
    assert rig.observer.notices == []
    rig.fake.emit(AudioOut(THREE), TurnComplete())
    await rig.hear_out()
    assert rig.speaker.played == [THREE]
    assert rig.session.state is State.IDLE


async def test_but_not_a_third_time(rig: Rig) -> None:
    """The question itself may be what the server stumbles over."""
    await say(rig, ONE)
    await drop(rig)
    await drop(rig)
    assert turns(rig) == []
    await wait_until(lambda: rig.observer.notices == [LOST])
    assert rig.session.state is State.IDLE


async def test_the_start_of_a_sentence_goes_out_again_before_its_end(rig: Rig) -> None:
    rig.session.voice_onset()
    await rig.session.send_audio(ONE)
    await rig.session.send_audio(TWO)
    rig.fake.sent.clear()
    rig.fake.drop_connection()
    await rig.session.send_audio(THREE)
    await rig.session.end_turn()
    await wait_until(lambda: "end_turn" in rig.fake.sent_kinds())
    assert [s.payload for s in rig.fake.sent] == [ONE, TWO, THREE, None]


async def test_what_went_out_before_a_connection_failed_again_is_kept_too(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, fails = rig.fake.send_audio, [True]

    async def send_audio(pcm: bytes) -> None:
        if pcm == TWO and rig.session.link.generation == 2 and fails.pop():
            raise ConnectionError
        await real(pcm)

    monkeypatch.setattr(rig.fake, "send_audio", send_audio)
    fails.insert(0, False)
    rig.session.voice_onset()
    await rig.session.send_audio(ONE)
    await rig.session.send_audio(TWO)
    rig.fake.sent.clear()
    rig.fake.drop_connection()
    await wait_until(lambda: rig.session.link.generation == 3)
    assert [s.payload for s in rig.fake.sent] == [ONE, ONE, TWO]


async def test_an_answer_that_had_begun_is_not_asked_for_again(rig: Rig) -> None:
    """A tool may have done its work, and the user has heard the start."""
    await say(rig, ONE)
    rig.fake.emit(AudioOut(TWO))
    await wait_until(lambda: rig.speaker.playing)
    await drop(rig)

    assert turns(rig) == []
    await wait_until(lambda: rig.observer.notices == [LOST])
    assert rig.session.state is State.SPEAKING  # the rest of what has arrived
    rig.speaker.drain()
    rig.session.playback_drained()
    assert rig.session.state is State.IDLE


async def test_noise_that_nobody_answered_is_not_repeated_later(rig: Rig) -> None:
    await say(rig, ONE)
    rig.session.give_up()
    await drop(rig)
    assert rig.fake.sent == []
    assert rig.observer.notices == []


@pytest.mark.parametrize("closes", [True, False])
async def test_what_waits_for_a_connection_is_dropped_with_the_talk_key(
    rig: Rig, closes: bool
) -> None:
    rig.fake.hung = True
    rig.fake.drop_connection()
    await wait_until(lambda: len(rig.fake.connects) == 2)
    await say(rig, ONE)
    if closes:
        rig.session.hush()
    else:
        rig.session.begin_turn()
        await rig.session.send_audio(TWO)
    assert len(rig.session.link.buffer) == (0 if closes else 1)


async def test_an_old_answer_that_has_not_started_is_not_heard_after_the_key(rig: Rig) -> None:
    await say(rig, ONE)
    rig.session.begin_turn()
    rig.fake.emit(AudioOut(ONE), ToolCall("old", "probe"))
    await wait_until(lambda: rig.results() != [])
    assert rig.tool.runs == []
    assert rig.speaker.played == []

    await rig.session.send_audio(TWO)
    rig.fake.emit(Interrupted())  # the server hears the user, and stops
    await rig.session.end_turn()
    rig.fake.emit(AudioOut(TWO), TurnComplete())
    await rig.hear_out()
    assert rig.speaker.played == [TWO]


async def test_nor_after_the_microphone_was_closed(rig: Rig) -> None:
    await say(rig, ONE)
    rig.session.hush()
    rig.fake.emit(AudioOut(ONE), TurnComplete())
    await wait_until(lambda: not rig.session.link.activity.awaited or rig.speaker.playing)
    await asyncio.sleep(0.01)
    assert rig.speaker.played == []
    assert rig.session.state is State.IDLE


async def test_an_answer_that_never_came_does_not_silence_the_next(rig: Rig) -> None:
    await say(rig, ONE)  # noise
    rig.session.begin_turn()
    await rig.session.send_audio(TWO)
    await rig.session.end_turn()
    rig.fake.emit(AudioOut(TWO), TurnComplete())
    await rig.hear_out()
    assert rig.speaker.played == [TWO]


async def test_a_very_late_answer_is_heard_if_nobody_has_cancelled_it(rig: Rig) -> None:
    await say(rig, ONE)
    rig.session.give_up()
    rig.fake.emit(AudioOut(ONE), TurnComplete())
    await rig.hear_out()
    assert rig.speaker.played == [ONE]


async def test_the_server_cannot_reopen_a_conversation_that_is_closed(rig: Rig) -> None:
    await say(rig, ONE)
    rig.session.hush()
    rig.fake.emit(Interrupted(), AudioOut(ONE))
    await wait_until(lambda: rig.speaker.playing)  # so it has seen both
    assert State.LISTENING not in rig.observer.states[-2:]


@pytest.mark.parametrize(
    ("why", "text"),
    [
        (KeyRefusedError("1007 API key not valid."), KEY_REFUSED),
        (QuotaRefusedError("1011 You exceeded your current quota"), USED_UP),
        (ConnectionError("no route"), OFFLINE),
    ],
)
async def test_the_user_is_told_why_there_is_no_connection(
    rig: Rig, why: Exception, text: str
) -> None:
    rig.fake.refusal = why
    rig.fake.drop_connection()
    await wait_until(lambda: rig.observer.notices == [text])
    tries = len(rig.fake.connects) - 1
    assert tries == (1 if text is KEY_REFUSED else 2)  # with a wrong key there is no point
