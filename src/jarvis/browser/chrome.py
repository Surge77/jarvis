"""The user's Chrome, through Microsoft's Playwright MCP server and its extension.

The extension puts the tabs Jarvis works in into a group of their own, and shows it the logins the
user has. The server runs only while there is something to do.
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from jarvis.browser.page import Page, asks, read_page
from jarvis.browser.reading import clean
from jarvis.mcp import Answer, McpError, McpServer
from jarvis.pc import PcError
from jarvis.programs import find_program

TOKEN = "PLAYWRIGHT_MCP_EXTENSION_TOKEN"  # noqa: S105 - the name of the variable
CLI = Path("node_modules") / "@playwright" / "mcp" / "cli.js"
_ANSWERS_S = 75.0  # a page may take a minute to load
_NO_FILE = "browser_file_upload"  # without a file, it closes the window that wants one


class BrowserError(Exception):
    """It did not work. The message is for the model or the user."""


class NoAnswerError(BrowserError):
    """Nobody knows whether it was done."""


class Chrome:
    def __init__(self, folder: Path, token: str, open_chrome: Callable[[], None]) -> None:
        node = find_program("node") or "node"
        more = ("--extension", "--snapshot-mode", "none", "--codegen", "none")
        ours = ("--session-name", "Jarvis", "--output-dir", str(folder / "output"))
        command = [node, str(folder / CLI), *more, *ours]
        self._output = folder / "output"
        self._open_chrome = open_chrome
        self._connected = False
        self._last = Page()
        self._clicked = False
        self._server = McpServer(command, folder, answers_s=_ANSWERS_S, env={TOKEN: token})

    @property
    def fresh(self) -> bool:
        """The next page will be an empty tab."""
        return not self._connected

    async def act(self, tool: str, args: Mapping[str, Any]) -> str:
        """What the browser says. BrowserError if it did not work."""
        answer = await self._ask(tool, args)
        if tool != "browser_handle_dialog":  # the click goes on after its question
            self._clicked = tool == "browser_click"
        if (question := asks(answer.text)) and not question.dialog:
            await self._ask(_NO_FILE, {})
            raise BrowserError("That wants a file, and you cannot give one.")
        return _checked(answer)

    async def page(self) -> Page:
        """As the user would see it: with the dialog in front of it, or the tab a click opened."""
        answer = await self._ask("browser_snapshot", {})
        if answer.error and (question := asks(answer.text)):
            if question.dialog:
                said = f"Dialog of the site ({question.dialog}): {question.message!r}"
                return replace(self._last, text=said, things={}, dialog=question.dialog)
            await self._ask(_NO_FILE, {})
            answer = await self._ask("browser_snapshot", {})
        page, before = read_page(_checked(answer)), self._last
        newest = len(page.tabs) - 1
        if self._clicked and newest >= max(len(before.tabs), 1) and page.tab != newest:
            self._clicked = False
            await self._ask("browser_tabs", {"action": "select", "index": newest})
            page = read_page(_checked(await self._ask("browser_snapshot", {})))
        self._last = page
        return page

    async def _ask(self, tool: str, args: Mapping[str, Any]) -> Answer:
        try:
            if not self._connected:  # a Chrome that the server had to start would end with it
                await asyncio.to_thread(self._open_chrome)
            answer = await self._server.call(tool, args)
        except (McpError, PcError, OSError) as exc:
            self._connected = False
            raise NoAnswerError(f"The browser does not answer: {exc}") from exc
        self._connected = self._connected or not answer.error
        return answer

    async def close(self) -> None:
        """The tabs stay open: the user may want to go on in them."""
        self._connected = self._clicked = False
        self._last = Page()
        await self._server.close()
        await asyncio.to_thread(shutil.rmtree, self._output, ignore_errors=True)


def _checked(answer: Answer) -> str:
    if answer.error:
        raise BrowserError(clean(answer.text)[:600])
    return answer.text
