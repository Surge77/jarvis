"""The session orchestrator: one conversation, its turns and its states.

    idle ─begin_turn─▶ listening ─end_turn─▶ thinking ─first audio─▶ speaking
      ▲                                         │ tool calls pending        │
      └───────────── turn complete, nothing pending ◀──────────────────────┘

Barge-in is two-stage (ADR-0015, ADR-0022): a local voice onset over playback only ducks it, and
playback is flushed once the voice detector confirms it was the user. A dismissed onset, or none
confirmed within `duck_hold_s`, brings the volume back. What they said goes out whole (ADR-0023).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from jarvis.gate import Gate
from jarvis.session.budget import Budget
from jarvis.session.dispatch import ToolDispatcher
from jarvis.session.events import Connected, Disconnected, LinkEvent, LinkSettings
from jarvis.session.floor import Floor
from jarvis.session.interruption import Interruption
from jarvis.session.link import Link
from jarvis.session.notices import notice
from jarvis.session.ports import Observer, Onset, QuietObserver, Speaker, State
from jarvis.session.second_try import SecondTry
from jarvis.session.settings import SessionSettings
from jarvis.session.sight import Sight
from jarvis.tools.base import ToolRegistry
from jarvis.voice.base import (
    AudioOut,
    HeardText,
    Interrupted,
    OverQuota,
    Picture,
    SaidText,
    ToolCall,
    ToolCallCancelled,
    TurnComplete,
    Usage,
    VoiceBackend,
)

log = logging.getLogger(__name__)


class Session:
    def __init__(
        self,
        backend: VoiceBackend,
        registry: ToolRegistry,
        gate: Gate,
        speaker: Speaker,
        *,
        observer: Observer | None = None,
        settings: SessionSettings | None = None,
        link_settings: LinkSettings | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        settings = settings or SessionSettings()
        self._speaker = speaker
        self._observer = observer or QuietObserver()
        self.understood = 0  # turns of the user's the server made out words in
        self.link = Link(backend, link_settings, busy=self._occupied, clock=clock)
        self._floor = Floor(speaker, self.link, settings.duck_hold_s)
        self.sight = Sight(self.link, lambda: self.understood)
        send, saw = self.link.send_tool_result, self.sight.in_play
        timeout_s = settings.tool_timeout_s
        self.dispatcher = ToolDispatcher(registry, gate, send, saw_screen=saw, timeout_s=timeout_s)
        self.budget = Budget(self.link, self._observer, settings, clock)
        self._interruption = Interruption(self.link, self._floor.cut_off, self.sight, settings)
        self.second_try = SecondTry(self.link, self.budget.admit, lambda: self._floor.taken)
        self.state = State.IDLE
        self._consumer: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Connect ahead of the user (ADR-0014) and start handling server events."""
        self.link.start()
        if self._consumer is None:
            self._consumer = asyncio.create_task(self._consume(), name="session")

    async def close(self) -> None:
        self._floor.cancel()
        await self._interruption.aclose()
        await self.second_try.aclose()
        await self.dispatcher.aclose()
        await self.link.close()  # ends the event stream, so the consumer returns
        if self._consumer is not None:
            await self._consumer
            self._consumer = None

    # --- the user's side -------------------------------------------------------------------

    def begin_turn(self) -> bool:
        """The talk key was pressed. False if the per-minute quota cannot cover another turn."""
        self._silence()  # the key is an interruption even when the quota says no
        if not self.budget.admit():
            self._set(State.IDLE)
            return False
        self._listen()
        return True

    async def send_audio(self, pcm: bytes) -> None:
        self.second_try.record(pcm)
        if not self.budget.refused:
            await self.link.send_audio(pcm, self.sight.goes_out(self.sight.take()))

    async def end_turn(self) -> None:
        """Local voice detection decided the user finished (ADR-0013)."""
        self._floor.speech = None
        self._floor.next_question()
        held_back, picture = self.budget.refused, self.sight.take()
        self.sight.discard()
        if held_back and not self.budget.admit():
            self.second_try.drop()
            return
        if held_back:  # none of it has gone out, and by now the quota says yes
            self._listen()
        if self.state is State.LISTENING:
            self._set(State.THINKING)
        if held_back:
            await self.second_try.send_late(self.sight.goes_out(picture))
        else:
            await self.link.end_turn()
            self.second_try.turn_ended()

    def finish_barge_in(self, pcm: bytes) -> None:
        """The user finished what they said over Jarvis: all of it, as one turn."""
        if not self.budget.admit():  # they stopped Jarvis, but it cannot answer them
            self.hush()
            return
        self._floor.speech = None
        self._interruption.finish(pcm)
        self.sight.discard()
        if self.state is State.LISTENING:
            self._set(State.THINKING)

    async def ask(self, text: str, picture: Picture | None = None) -> bool:
        """A whole user turn as text (the task suite, ADR-0009)."""
        if not self.begin_turn():
            return False
        self._floor.next_question()
        await self.link.send_text(text, self.sight.goes_out(picture, typed=True))
        self._set(State.THINKING)
        return True

    def hush(self) -> None:
        """Stop talking and listening, and drop whatever the last turn was still doing."""
        self._silence()
        self.link.activity.write_off()
        self._set(State.IDLE)

    def give_up(self) -> None:
        """Nothing came for so long that it was noise, and noise is never answered."""
        self.hush()
        self._floor.muted = False  # should something come after all, the user hears it

    @property
    def busy(self) -> bool:
        """Is anyone mid-turn, or an answer still expected?"""
        return self.link.busy

    def playback_drained(self) -> None:
        """The speaker finished everything it had. Between chunks of one answer that is a gap."""
        if self.state is State.SPEAKING and not self.link.generating:
            self._set(self._at_rest())

    def voice_onset(self, *, sure: bool = True) -> Onset:
        """The local detector heard somebody start talking. `sure`: it is the user.

        Over playback the quota is not checked: letting the user stop Jarvis comes first.
        """
        onset = Onset.TURN
        if self._speaker.playing or self.state in (State.SPEAKING, State.THINKING):
            onset = Onset.OVER_JARVIS
            self._floor.duck()
        elif not sure:
            onset = Onset.UNSURE
        elif not self.budget.admit():
            onset = Onset.REFUSED
        else:
            self.sight.next_turn()
            self.dispatcher.abandon_unasked()
            self._listen()
        self._floor.speech = onset
        return onset

    def confirm_barge_in(self) -> None:
        """The user's: they take the floor, and the answer still streaming in is dropped."""
        self.sight.next_turn()
        self.second_try.drop()
        self._interruption.begin(self._speaker.unplayed)
        self._floor.silence()
        self.dispatcher.abandon_unasked()
        self._set(State.LISTENING)
        self.budget.refused = False

    def dismiss_barge_in(self) -> None:
        """It was not the user: Jarvis carries on at full volume."""
        self._floor.speech = None
        self._floor.restore()

    # --- the server's side -----------------------------------------------------------------

    async def _consume(self) -> None:
        async for event in self.link.events():
            try:
                self._handle(event)
            except Exception:  # one bad event must not end the session
                log.exception("failed to handle %r", type(event).__name__)

    def _handle(self, event: LinkEvent) -> None:
        cut_off = self._floor.muted or self._interruption.open  # the rest of an answer nobody wants
        self.second_try.observe(event, cut_off=cut_off)
        match event:
            case AudioOut() | SaidText() | ToolCall() if cut_off:
                if isinstance(event, ToolCall):
                    self.dispatcher.submit(event, self.link.generation, abandoned=True)
            case AudioOut(pcm=pcm):
                self._floor.play(pcm)
                self._interruption.voiced += len(pcm)
                if self.state is not State.LISTENING:
                    self._set(State.SPEAKING)
            case SaidText(text=text):
                self._interruption.said += text
                self._observer.on_caption("jarvis", text)
            case HeardText(text=text):
                self.understood += 1
                self._observer.on_caption("user", text)
            case ToolCall():
                self.dispatcher.submit(event, self.link.generation)
                if self.state in (State.IDLE, State.LISTENING):
                    self._set(State.THINKING)
            case ToolCallCancelled(call_ids=ids):
                self.dispatcher.withdraw(ids)
            case Interrupted():
                self._floor.muted = False
                self._floor.silence()
                self.dispatcher.abandon_unasked()
                # It must not reopen a turn the user has finished since, or a closed microphone.
                finished = self.state is State.THINKING and not self._floor.taken
                if self.state is not State.IDLE and not finished:
                    self._set(State.LISTENING)
            case TurnComplete():
                self.dispatcher.turn_over()
                self._floor.muted = False
                if self.state is not State.LISTENING:
                    self._set(self._at_rest())
            case Usage() | OverQuota():
                self.budget.record(event)
            case Disconnected():
                self._on_disconnect(event)
            case Connected(generation=generation, resumed=resumed, reason=reason):
                log.info("connected #%d (%s, resumed=%s)", generation, reason, resumed)
                if not resumed:
                    self.budget.new_conversation()
            case _:
                pass

    def _on_disconnect(self, lost: Disconnected) -> None:
        self._floor.muted = False  # the answer being dropped ended with its connection
        self.dispatcher.abandon_all()  # results bound to the old connection cannot be delivered
        waiting = self.state in (State.THINKING, State.SPEAKING)
        if text := notice(lost, waiting=waiting):
            self._observer.on_notice(text)
        if waiting and not lost.again:  # else what the user said goes out once more
            self.second_try.drop()
            self._set(State.SPEAKING if self._speaker.playing else State.IDLE)

    def _listen(self) -> None:
        self.link.cold = False
        self._interruption.forget_answer()
        self.link.ensure_ready()
        self._set(State.LISTENING)

    def _silence(self) -> None:
        self._floor.clear()
        self.sight.drop()
        self._interruption.drop()
        self.second_try.drop()
        self.link.forget_input()
        self._floor.cut_off_all()  # even with nothing queued yet: more may be coming
        self.dispatcher.abandon_all()

    def _at_rest(self) -> State:
        """The state once the model's turn is over: what the user still hears or waits for."""
        if self._speaker.playing:
            return State.SPEAKING
        return State.THINKING if self._occupied() or self.link.activity.owed else State.IDLE

    def _occupied(self) -> bool:
        """Something is under way that the link cannot see."""
        return bool(self.dispatcher.pending) or self._interruption.open

    def _set(self, state: State) -> None:
        if state is not self.state:
            self.state = state
            self._observer.on_state(state)
