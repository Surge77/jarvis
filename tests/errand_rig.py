"""A browser and a model that do as they are told, for tests of the tasks in the browser."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from jarvis.browser.errand import Errands
from jarvis.browser.page import Page

SHOP = Page("https://shop.example/", "Shop", "the shop", {"e1": ("button", "Pay")})


class FakeBrowser:
    fresh = False

    def __init__(self, page: Page = SHOP) -> None:
        self.now = page
        self.done: list[tuple[str, Mapping[str, Any]]] = []
        self.problem: Exception | None = None
        self.closed = 0

    async def act(self, tool: str, args: Mapping[str, Any]) -> str:
        if self.problem is not None:
            raise self.problem
        self.done.append((tool, args))
        return ""

    async def page(self) -> Page:
        return self.now

    async def close(self) -> None:
        self.closed += 1


class Model:
    """Says what it is told to, and keeps what it was shown."""

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.shown: list[str] = []
        self.meanwhile: list[Callable[[], None]] = []  # happens while it thinks

    async def __call__(self, talk: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        self.shown.append(json.dumps(talk))
        if self.meanwhile:
            self.meanwhile.pop()()
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        if step == "hang":
            await asyncio.sleep(60)
        return {
            "role": "model",
            "parts": [
                {"functionCall": {"name": name, "args": args}} for name, args in calls_in(step)
            ],
        }


FINISH = ("finish", {"answer": "It costs 5.", "worked": True})
CLICK = "Click the button 'Pay'"
PAY = ("click", {"ref": "e1"})


def errands(browser: FakeBrowser, model: Model, notes: list[str], look: Any = None) -> Errands:
    return Errands(browser, model, note=notes.append, second_look=look, looks_s=0)


def calls_in(step: Any) -> list[Any]:
    return cast("list[Any]", step) if isinstance(step, list) else [step]


FORM = Page(
    "https://shop.example/",
    "Shop",
    "a form",
    {"e1": ("button", "Send"), "e2": ("textbox", "Name"), "e3": ("textbox", "Message")},
)
