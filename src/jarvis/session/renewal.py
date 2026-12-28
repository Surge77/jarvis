"""When a connection is due to be replaced (ADR-0007): somebody wants it, the server is about to
close it or has gone quiet, or nobody has used it for a while."""

from __future__ import annotations

import asyncio
import contextlib
import math
from collections.abc import Callable

from jarvis.session.events import LinkSettings

_RETRY_GAP_S = 1.0  # at least, however often the user asks


async def pause(delay_s: float, wanted: asyncio.Event) -> None:
    """Before the next try to connect. Shorter if the user wants to talk: the line may be back."""
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(delay_s):
            await asyncio.sleep(min(delay_s, _RETRY_GAP_S))
            await wanted.wait()
    wanted.clear()


class Renewal:
    def __init__(
        self, settings: LinkSettings, busy: Callable[[], bool], clock: Callable[[], float]
    ) -> None:
        self._settings = settings
        self._busy = busy
        self._clock = clock
        self._plan: tuple[str, float] | None = None  # (reason, deadline)
        self._news = asyncio.Event()
        self._used_at = 0.0
        self._asked_at: float | None = None  # a whole turn went out, and nothing came since

    def reset(self) -> None:
        """For the next connection."""
        self._plan = self._asked_at = None
        self._used_at = self._clock()

    def request(self, reason: str, deadline: float = math.inf) -> None:
        """Once nobody is mid-turn, or at the deadline."""
        if self._plan is None or deadline < self._plan[1]:
            self._plan = (reason, deadline)
        self._news.set()

    def used(self, *, answer_due: bool = False) -> None:
        """Something was sent. `answer_due`: the server has to say something, if only that it is
        done; to live speech that is just noise it says nothing at all."""
        self._used_at = self._clock()
        if answer_due and self._asked_at is None:
            self._asked_at = self._used_at
            self._news.set()

    def heard(self) -> None:
        """The server is alive."""
        self._asked_at = None

    async def due(self) -> str:
        """Wait until there is a reason, and return it."""
        while (reason := self._reason()) is None:
            self._news.clear()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self._look_again_s()):
                    await self._news.wait()
        return reason

    def _reason(self) -> str | None:
        now, settings = self._clock(), self._settings
        if self._asked_at is not None and now >= self._asked_at + settings.silent_s:
            return "silent"
        if self._plan is not None:
            reason, deadline = self._plan
            if not self._busy() or now >= deadline - settings.go_away_margin_s:
                return reason
            return None
        idle = now >= self._used_at + settings.idle_recycle_s
        return "idle" if idle and not self._busy() else None

    def _look_again_s(self) -> float:
        settings = self._settings
        if self._plan is not None:
            return settings.poll_s
        at = self._used_at + settings.idle_recycle_s
        if self._asked_at is not None:
            at = min(at, self._asked_at + settings.silent_s)
        return max(settings.poll_s, at - self._clock())
