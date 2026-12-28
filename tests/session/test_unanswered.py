"""What has to go out again when a connection is lost before the answer has begun (ADR-0053)."""

from __future__ import annotations

from jarvis.session.buffer import BYTES_PER_SECOND, Pending
from jarvis.session.unanswered import LATE, MAX_AUDIO_S, Unanswered
from jarvis.voice.base import AudioOut, HeardText, Picture, ToolCall

HALF, REST, END = Pending("audio", b"\1\0"), Pending("audio", b"\2\0"), Pending("end_turn")


def after(*items: Pending) -> Unanswered:
    unanswered = Unanswered()
    for item in items:
        unanswered.sent(item)
    return unanswered


def test_half_a_sentence_goes_out_as_it_was() -> None:
    unanswered = after(HALF, REST)
    assert unanswered.half_sent
    assert unanswered.take() == [HALF, REST]
    assert unanswered.take() == []


def test_a_whole_one_goes_out_in_one_piece_with_its_picture() -> None:
    picture = Picture(b"jpeg", "the screen")
    unanswered = after(HALF, Pending("audio", b"\2\0", picture=picture, batch=3), END)
    assert not unanswered.half_sent
    assert unanswered.take() == [Pending("turn", b"\1\0\2\0", LATE, picture, 3, again=True)]


def test_an_interruption_keeps_its_note() -> None:
    [again] = after(Pending("turn", b"\1\0", "over your answer")).take()
    assert (again.text, again.again) == ("over your answer", True)
    assert after(again).take() == []


def test_a_new_turn_replaces_the_last_one() -> None:
    assert after(HALF, END, REST).take() == [REST]


def test_the_beginning_of_an_answer_settles_it_but_a_transcript_does_not() -> None:
    unanswered = after(HALF, END)
    unanswered.observe(HeardText("what"))
    assert unanswered.take() != []
    for sign in (AudioOut(b"\1\0"), ToolCall("c", "probe")):
        unanswered = after(HALF, END)
        unanswered.observe(sign)
        assert unanswered.take() == []


def test_the_rest_of_an_older_answer_does_not_settle_half_a_sentence() -> None:
    unanswered = after(HALF)
    unanswered.observe(AudioOut(b"\1\0"))
    assert unanswered.take() == [HALF]


def test_nothing_is_said_when_there_was_no_speech() -> None:
    assert after(END).take() == []


def test_a_very_long_sentence_keeps_its_end() -> None:
    second = Pending("audio", b"\0" * BYTES_PER_SECOND)
    kept = after(*[second] * int(MAX_AUDIO_S + 5), HALF).take()
    assert kept[-1] == HALF
    assert len(kept) == MAX_AUDIO_S
