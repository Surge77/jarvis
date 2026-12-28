"""Keeps one voice connection warm and hides the Live API's limits (ADR-0007, ADR-0014).

The session talks to a `Link`, never to the backend directly. The link
- connects before the user speaks, resuming with the newest resumable handle;
- reconnects after `goAway` (once the current turn is over, if time allows) and after unexpected
  closes, backing off on repeated failures and going offline after the last try;
- recycles a connection idle for 100 s, before the server's silent cut-off at 120 s;
- queues user input, so that nobody has to wait for the network (ADR-0053), and sends it in order
  once there is a connection. What a lost one had not answered yet goes out once more.
Every connect attempt is recorded with its reason and duration, for the latency trace.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable

from jarvis.session.activity import TurnActivity
from jarvis.session.answer import Answer
from jarvis.session.buffer import InputBuffer, Pending
from jarvis.session.events import (
    ConnectAttempt,
    Connected,
    Disconnected,
    LinkEvent,
    LinkSettings,
    LinkState,
    Stop,
)
from jarvis.session.recap import Recap
from jarvis.session.renewal import Renewal, pause
from jarvis.session.unanswered import Unanswered
from jarvis.voice.base import (
    GoAway,
    KeyRefusedError,
    Picture,
    ResumeRefusedError,
    ResumptionHandle,
    VoiceBackend,
    VoiceEvent,
)

log = logging.getLogger(__name__)


class Link:
    def __init__(
        self,
        backend: VoiceBackend,
        settings: LinkSettings | None = None,
        *,
        busy: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._backend = backend
        self._settings = settings or LinkSettings()
        self._external_busy = busy  # e.g. tool calls still running
        self._clock = clock
        self._queue: asyncio.Queue[LinkEvent | Stop] = asyncio.Queue()
        self.buffer = InputBuffer(self._settings.max_buffered_audio_s)  # counts dropped audio
        self.state = LinkState.STOPPED
        self.generation = 0
        self.handle: str | None = None
        self.attempts: list[ConnectAttempt] = []
        self.cold = False  # some input waited for a connection; the session resets it per turn
        self.activity = TurnActivity(clock, self._settings.answer_wait_s)
        self._unanswered = Unanswered()
        self._recap = Recap()  # for a connection that cannot have the history
        self._fresh = False  # the next connection starts a new conversation
        self._renewal = Renewal(self._settings, lambda: self.busy, clock)
        self._wanted = asyncio.Event()  # the user would like a connection now
        self._why: Exception | None = None  # it could not connect
        self._supervisor: asyncio.Task[None] | None = None

    # --- control ---------------------------------------------------------------------------

    def start(self) -> None:
        if self._supervisor is None:
            self._supervisor = asyncio.create_task(self._supervise(), name="voice-link")

    async def close(self) -> None:
        supervisor, self._supervisor = self._supervisor, None
        if supervisor is not None:
            supervisor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await supervisor
        await self._backend.close()
        self.state = LinkState.STOPPED
        self._queue.put_nowait(Stop())

    def ensure_ready(self) -> None:
        """The user wants to talk: if the link gave up, or waits to try again, try now."""
        if self.state in (LinkState.OFFLINE, LinkState.CONNECTING):
            self._wanted.set()

    def recycle(self, reason: str = "request", *, fresh: bool = False) -> None:
        """Reconnect once the current turn is over: resuming, or `fresh` with no history."""
        self._fresh = self._fresh or fresh
        self._renewal.request(reason)

    def forget_input(self) -> None:
        """The user moved on: what they said and is not out yet stays here, and what is out is
        not sent again."""
        self.buffer.clear()
        if self.activity.user_talking or self._unanswered.half_sent or len(self.buffer) > 0:
            self.activity.user_finishes()
            self.recycle("unfinished turn")  # or the next question would be added to it
        self._unanswered.forget()

    def set_compression_trigger(self, trigger_tokens: int) -> None:
        self._backend.set_compression_trigger(trigger_tokens)

    @property
    def said(self) -> str:
        return self._recap.lines[-2_000:]

    @property
    def generating(self) -> bool:
        return self.activity.generating

    @property
    def busy(self) -> bool:
        waiting = len(self.buffer) > 0 and self.state is not LinkState.OFFLINE
        return waiting or self.activity.busy or self._external_busy()

    async def events(self) -> AsyncIterator[LinkEvent]:
        """Server events across every connection, with a marker at each boundary."""
        while not isinstance(item := await self._queue.get(), Stop):
            yield item

    # --- input -----------------------------------------------------------------------------

    # A picture goes with the words about it: on one connection, or not at all.

    async def send_audio(self, pcm: bytes, picture: Picture | None = None) -> None:
        self.activity.user_talks()
        await self._send(Pending("audio", pcm, "", picture, self.buffer.batch))

    async def end_turn(self) -> None:
        self.activity.user_finishes()
        await self._send(Pending("end_turn"))

    async def send_turn(self, pcm: bytes, note: str, picture: Picture | None = None) -> None:
        self.activity.user_finishes()
        await self._send(Pending("turn", pcm, note, picture, self.buffer.batch))

    async def send_text(self, text: str, picture: Picture | None = None) -> None:
        self.activity.user_finishes()
        await self._send(Pending("text", b"", text, picture, self.buffer.batch))

    async def send_tool_result(self, generation: int, answer: Answer) -> bool:
        """Deliver a result on the connection that asked for it; False if that one is gone."""
        if generation != self.generation or self.state is not LinkState.READY:
            return False
        if not answer.silent:  # before the await, like in _deliver
            self.activity.expect_answer()
        try:
            async with asyncio.timeout(self._settings.send_s + answer.seconds):
                await answer.send_to(self._backend)
        except Exception:
            log.info("tool result send failed; reconnecting", exc_info=True)
            self.state = LinkState.CONNECTING
            self._renewal.request("dropped", deadline=0.0)
            return False
        self._renewal.used()
        return True

    async def _send(self, item: Pending) -> None:
        if self.state is not LinkState.READY:
            self.cold = True
        self.buffer.add(item)
        await asyncio.sleep(0)  # on a line that is not congested it is out when this returns

    async def _deliver(self, item: Pending) -> None:
        if item.wants_answer:
            # Before the await: the reply can arrive while the send is still finishing.
            self.activity.expect_answer()
        cleared = self.buffer.cleared
        async with asyncio.timeout(self._settings.send_s + item.seconds):
            await item.send_to(self._backend)
        if cleared == self.buffer.cleared:  # else the user has moved on
            self._unanswered.sent(item)
        if item.kind == "text" and not item.again:  # what is spoken comes back as HeardText
            self._recap.add("User", item.text)
        self._renewal.used(answer_due=item.kind in ("turn", "text"))

    # --- connection loop -------------------------------------------------------------------

    async def _supervise(self) -> None:
        reason = "start"
        while True:
            # Cleared before connecting, not after: a request made meanwhile (a fresh start, a new
            # compression setting) came too late for this connection and needs the next one.
            self._renewal.reset()
            if not await self._connect(reason):
                self.state = LinkState.OFFLINE
                self._queue.put_nowait(Disconnected("offline", self.busy, why=self._why))
                self._wanted.clear()
                await self._wanted.wait()
                reason = "revive"
                continue
            reason = await self._serve()
            mid_turn = self.busy
            self.state = LinkState.CONNECTING
            self.activity.connection_lost()
            again = self._unanswered.take() if mid_turn else []  # else nobody waits for an answer
            self._unanswered.forget()
            self.buffer.put_first(again)
            self.cold = self.cold or len(self.buffer) > 0
            self._queue.put_nowait(Disconnected(reason, mid_turn, again=bool(again)))

    async def _connect(self, reason: str) -> bool:
        self.state = LinkState.CONNECTING
        delays, refused = self._settings.backoff_s, 0
        self._wanted.clear()
        for attempt in range(len(delays) + 1):
            # The last try starts fresh: a handle the server rejects must not keep Jarvis offline.
            last_try = attempt == len(delays) and attempt > 0
            handle = None if last_try or self._fresh or refused > 1 else self.handle
            started, ok = self._clock(), False
            try:
                async with asyncio.timeout(self._settings.connect_s):
                    await self._backend.connect(handle)
                if handle is None:
                    self.handle = None  # the server knows nothing of what was said
                    fresh, self._fresh = self._fresh, False  # first: it can be asked for again
                    await self._recap.tell(self._backend, wanted=not fresh)
                self.generation += 1
                self.activity.connection_lost()  # nothing from the old connection carries over
                self._queue.put_nowait(Connected(self.generation, handle is not None, reason))
                await self.buffer.replay(self._deliver)
                self.state = LinkState.READY
                ok = True
            except Exception as exc:
                self._why = exc
                refused += isinstance(exc, ResumeRefusedError)
                log.warning("connect failed (%s, try %d)", reason, attempt + 1, exc_info=True)
            took_ms = round((self._clock() - started) * 1000, 1)
            self.attempts.append(ConnectAttempt(reason, handle is not None, took_ms, ok))
            if ok:
                return True
            await self._backend.close()
            self.buffer.put_first(self._unanswered.take())  # what did go out
            if isinstance(self._why, KeyRefusedError):
                return False
            if attempt < len(delays):
                await pause(delays[attempt], self._wanted)
        return False

    async def _serve(self) -> str:
        """Run one connection until something wants a reconnect; return what did."""
        pump = asyncio.create_task(self._pump(), name="voice-pump")
        sender = asyncio.create_task(self._send_queued(), name="voice-sender")
        due = asyncio.create_task(self._renewal.due(), name="voice-renewal")
        try:
            await asyncio.wait({pump, sender, due}, return_when=asyncio.FIRST_COMPLETED)
            reason = due.result() if due.done() and not pump.done() else "dropped"
            self.state = LinkState.CONNECTING  # input from here on waits for the next connection
            sender.cancel()
            await asyncio.wait({sender})  # what it had in hand is back in the queue
            await self._backend.close()  # ends the stream; the pump forwards what already arrived
            await asyncio.wait({pump}, timeout=self._settings.close_s)
        finally:
            for task in (pump, sender, due):
                task.cancel()
        return reason

    async def _send_queued(self) -> None:
        try:
            await self.buffer.send_all(self._deliver)
        except Exception:
            log.info("send failed; reconnecting", exc_info=True)

    async def _pump(self) -> None:
        try:
            async for event in self._backend.events():
                self._observe(event)
        except Exception:
            log.warning("voice event stream failed", exc_info=True)

    def _observe(self, event: VoiceEvent) -> None:
        self._renewal.heard()
        if isinstance(event, ResumptionHandle):
            if event.resumable and event.handle:
                self.handle = event.handle
            return
        if isinstance(event, GoAway):
            self._renewal.request("go_away", self._clock() + event.seconds_left)
            return
        self.activity.observe(event)
        self._unanswered.observe(event)
        self._recap.observe(event)
        self._queue.put_nowait(event)
