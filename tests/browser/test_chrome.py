"""The server that works the browser, its setup, and the token that opens the user's Chrome."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest

from jarvis.browser import setup
from jarvis.browser.chrome import CLI, TOKEN, BrowserError, Chrome
from jarvis.mcp import Answer, McpServer
from jarvis.pc import PcError
from jarvis.platform import chrome as chrome_app

SERVER = Path(__file__).parents[1] / "mcp_server.py"
SECRET = "abcdefghijklmnopqrstuvwxyz-0123456789"  # noqa: S105


def chrome(folder: Path, opened: list[str]) -> Chrome:
    made = Chrome(folder, SECRET, lambda: opened.append("Chrome"))
    server = McpServer([sys.executable, str(SERVER), ""], folder, env={"GEMINI_API_KEY": SECRET})
    made._server = server  # pyright: ignore[reportPrivateUsage]
    return made


async def test_chrome_is_opened_once_before_the_server_needs_it(tmp_path: Path) -> None:
    opened: list[str] = []
    browser = chrome(tmp_path, opened)
    answer = json.loads(await browser.act("browser_click", {"target": "e1"}))
    assert (answer["tool"], answer["target"]) == ("browser_click", "e1")
    assert answer["key"] == SECRET  # this server is told its own secret
    await browser.act("browser_snapshot", {})
    assert opened == ["Chrome"]
    with pytest.raises(BrowserError, match="No file"):
        await browser.act("browser_click", {"target": "unknown"})
    await browser.close()


async def test_without_chrome_it_says_so(tmp_path: Path) -> None:
    def fails() -> None:
        raise PcError("Chrome is not installed.")

    with pytest.raises(BrowserError, match="not installed"):
        await Chrome(tmp_path, SECRET, fails).act("browser_snapshot", {})


class Scripted:
    """A server that says what it is told to, and keeps what it was asked."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = [*answers]
        self.asked: list[tuple[str, Mapping[str, Any]]] = []

    async def call(self, tool: str, args: Mapping[str, Any]) -> Answer:
        self.asked.append((tool, args))
        return self.answers.pop(0)

    async def close(self) -> None: ...


def scripted(folder: Path, *answers: Answer) -> tuple[Chrome, Scripted]:
    made, server = Chrome(folder, SECRET, lambda: None), Scripted(*answers)
    made._server = cast("McpServer", server)  # pyright: ignore[reportPrivateUsage]
    return made, server


def _blocked(state: str) -> Answer:
    said = f"### Error\nno\n### Modal state\n- [{state}]: can be handled by browser_x"
    return Answer(said, error=True)


SHOP = Answer("### Page\n- Page URL: https://a.example/\n- Page Title: Shop", error=False)
DONE = Answer("", error=False)


async def test_a_dialog_is_a_page_to_answer(tmp_path: Path) -> None:
    confirm = _blocked('"confirm" dialog with message "Really?"')
    browser, _ = scripted(tmp_path, SHOP, DONE, confirm)
    await browser.page()
    await browser.act("browser_click", {"target": "e1"})
    page = await browser.page()
    assert (page.url, page.dialog, page.things) == ("https://a.example/", "confirm", {})
    assert page.text == "Dialog of the site (confirm): 'Really?'"


async def test_a_tab_that_opens_after_a_question_is_followed_too(tmp_path: Path) -> None:
    opened, there = _tabs(0, "shop", "shoes"), _tabs(1, "shop", "shoes")
    confirm = _blocked('"confirm" dialog with message "Really?"')
    browser, _ = scripted(tmp_path, SHOP, DONE, confirm, DONE, opened, DONE, there)
    await browser.page()
    await browser.act("browser_click", {"target": "e1"})
    await browser.page()
    await browser.act("browser_handle_dialog", {"accept": True})
    assert (await browser.page()).tab == 1


async def test_a_window_that_wants_a_file_is_closed(tmp_path: Path) -> None:
    wants = Answer("### Modal state\n- [File chooser]: can be handled by browser_x", error=False)
    browser, server = scripted(tmp_path, wants, DONE, _blocked("File chooser"), DONE, SHOP)
    with pytest.raises(BrowserError, match="wants a file"):
        await browser.act("browser_click", {"target": "e1"})
    assert (await browser.page()).title == "Shop"  # one that came late is no problem either
    assert [tool for tool, _ in server.asked].count("browser_file_upload") == 2


def _tabs(current: int, *titles: str) -> Answer:
    lines = [
        f"- {n}:{' (current)' if n == current else ''} [{title}](https://{title}.example/)"
        for n, title in enumerate(titles)
    ]
    where = f"### Page\n- Page URL: https://{titles[current]}.example/"
    return Answer("\n".join(["### Open tabs", *lines, where]), error=False)


async def test_a_tab_that_a_click_opened_comes_to_the_front(tmp_path: Path) -> None:
    opened, there = _tabs(0, "shop", "shoes"), _tabs(1, "shop", "shoes")
    browser, server = scripted(tmp_path, SHOP, DONE, opened, DONE, there, DONE, opened)
    await browser.page()
    await browser.act("browser_click", {"target": "e1"})
    page = await browser.page()
    assert (page.url, page.tab, page.tabs) == ("https://shoes.example/", 1, ("shop", "shoes"))
    assert ("browser_tabs", {"action": "select", "index": 1}) in server.asked
    await browser.act("browser_tabs", {"action": "select", "index": 0})
    assert (await browser.page()).tab == 0  # and does not come back by itself


def test_the_token_is_not_on_the_command_line(tmp_path: Path) -> None:
    server = Chrome(tmp_path, SECRET, lambda: None)._server  # pyright: ignore[reportPrivateUsage]
    assert SECRET not in str(server._command)  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("text", [SECRET, f"{TOKEN}={SECRET}\n", f' "{SECRET}" '])
def test_the_token_as_it_is_copied(text: str) -> None:
    assert setup.token_in(text) == SECRET


@pytest.mark.parametrize("text", ["", "hello", "two words that are long enough", "a" * 300])
def test_what_is_not_a_token(text: str) -> None:
    with pytest.raises(setup.SetupError):
        setup.token_in(text)


def test_it_is_only_there_with_server_and_token(tmp_path: Path, monkeypatch: Any) -> None:
    saved: dict[str, str] = {}
    monkeypatch.setattr(chrome_app, "saved_variable", saved.get)
    monkeypatch.setattr(setup.shutil, "which", lambda _: "node")  # pyright: ignore
    assert setup.ready(tmp_path, {TOKEN: SECRET}) is None
    (tmp_path / CLI).parent.mkdir(parents=True)
    (tmp_path / CLI).touch()
    assert setup.ready(tmp_path, {}) is None
    assert setup.ready(tmp_path, {TOKEN: SECRET}) == SECRET
    saved[TOKEN] = SECRET  # after this program's window was opened
    assert setup.ready(tmp_path, {}) == SECRET


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(chrome_app, "show", shown.append)
    monkeypatch.setattr(chrome_app, "has_extension", lambda: len(shown) > 0)
    monkeypatch.setattr(setup, "install", lambda _: shown.append("installed"))  # pyright: ignore
    return shown


def test_setting_it_up(
    tmp_path: Path,
    pages: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    saved: dict[str, str] = {}
    monkeypatch.setattr(chrome_app, "save_variable", saved.__setitem__)
    monkeypatch.setattr(chrome_app, "has_extension", lambda: setup.STORE in pages)
    answers = iter(["", SECRET])
    assert setup.set_up(tmp_path, lambda _: next(answers)) == 0
    assert pages == ["installed", setup.STORE, setup.STATUS]
    assert saved == {TOKEN: SECRET}
    assert SECRET not in capsys.readouterr().out


def test_a_wrong_token_is_not_saved(
    tmp_path: Path, pages: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chrome_app, "save_variable", pytest.fail)
    assert setup.set_up(tmp_path, lambda _: "oops") == 1


def test_the_packages_are_pinned_with_their_hashes() -> None:
    folder = Path(setup.__file__).parent
    wanted = json.loads((folder / "package.json").read_text("utf-8"))["dependencies"]
    locked = json.loads((folder / "package-lock.json").read_text("utf-8"))["packages"]
    assert locked[""]["dependencies"] == wanted
    for name, package in locked.items():
        if name:
            assert package["integrity"].startswith("sha512-"), name
            assert package["resolved"].startswith("https://registry.npmjs.org/"), name
