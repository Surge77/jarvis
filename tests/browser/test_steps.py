"""What a page looks like to the model, and which steps get a second look."""

from __future__ import annotations

from typing import Any

import pytest

from jarvis.browser.chrome import BrowserError
from jarvis.browser.page import Page, read_page
from jarvis.browser.steps import TOOLS, step_for

SNAPSHOT = """### Page
- Page URL: https://shop.example/basket
- Page Title: Your basket
### Snapshot r3
```yaml
- generic [active] [ref=e1]:
  - link "Skip to content" [ref=e2] [cursor=pointer]:
    - /url: "#content"
  - 'link "Shop: home" [ref=e3] [cursor=pointer]':
    - /url: /
  - textbox "Notes" [ref=e4]
  - searchbox "Find" [ref=e5]
  - button "Pay \\"now\\"" [ref=e6] [cursor=pointer]
  - button "Next page" [ref=e7]
  - button [ref=e8]
  - link "Delete my account" [ref=e9]
  - checkbox "Gift wrap" [ref=e10]
  - checkbox "I agree" [ref=e11]
  - button "Close account" [ref=e12]
  - button "Close" [ref=e13]
  - button "Reject all cookies" [ref=e14]
  - link "Cancel my subscription" [ref=e15]
  - link "Partner" [ref=e16]:
    - /url: https://partner.example/a/b?c=1
```
"""
PAGE = read_page(SNAPSHOT)


def test_a_page_is_read_with_the_names_of_its_things() -> None:
    assert (PAGE.url, PAGE.title) == ("https://shop.example/basket", "Your basket")
    assert PAGE.things["e3"] == ("link", "Shop: home")
    assert PAGE.things["e6"][0] == "button"
    assert PAGE.things["e8"] == ("button", "")
    assert PAGE.text.startswith("- generic") and "```" not in PAGE.text


def test_an_empty_tab_is_an_empty_page() -> None:
    assert read_page("### Page\n- Page URL: about:blank\n") == Page("about:blank")


@pytest.mark.parametrize(
    ("name", "args", "careful"),
    [
        ("click", {"ref": "e6"}, True),  # pays
        ("click", {"ref": "e8"}, True),  # nobody knows what it does
        ("click", {"ref": "e9"}, True),  # a link, but a dangerous one
        ("click", {"ref": "e2"}, False),
        ("click", {"ref": "e10"}, False),
        ("click", {"ref": "e11"}, True),
        ("click", {"ref": "e7"}, False),
        ("click", {"ref": "e12"}, True),  # not a window on the page
        ("click", {"ref": "e13"}, False),
        ("click", {"ref": "e14"}, False),
        ("click", {"ref": "e15"}, True),
        ("type", {"ref": "e4", "text": "hi"}, False),
        ("type", {"ref": "e4", "text": "hi", "enter": True}, True),
        ("type", {"ref": "e5", "text": "hi", "enter": True}, False),
        ("press", {"key": "Enter"}, True),
        ("press", {"key": "PageDown"}, False),
        ("press", {"key": "Escape"}, False),
        ("press", {"key": "Space"}, True),  # presses the button that has the focus
        ("press", {"key": "#"}, True),  # deletes, in Gmail
        ("press", {"key": "Control+a"}, True),
        ("go_to", {"url": "https://shop.example/find?q=shoes"}, False),
        ("go_to", {"url": "https://other.example/"}, False),
        ("go_to", {"url": "https://mail.other.example"}, False),
        ("go_to", {"url": "https://www.other.co.uk/"}, False),
        ("go_to", {"url": "https://what-stood-here.other.example"}, True),
        ("go_to", {"url": "https://4111111111111111.other.example"}, True),
        ("go_to", {"url": "https://other.example/?q=what+stood+here"}, True),
        ("new_tab", {"url": "https://other.example/#what-stood-here"}, True),
        ("go_to", {"url": "https://other.example/what/stood/here"}, True),
        ("go_to", {"url": "https://what-stood-here@other.example/"}, True),
        ("go_to", {"url": "https://partner.example/a/b?c=1"}, False),  # it stands on the page
        ("back", {}, False),
    ],
)
def test_steps_with_an_effect_are_looked_at_twice(
    name: str, args: dict[str, Any], careful: bool
) -> None:
    assert step_for(name, args, PAGE).careful is careful


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("click", {"ref": "e99"}),
        ("click", {}),
        ("answer_dialog", {"accept": True}),  # there is none
        ("go_to", {"url": "file:///C:/Users"}),
        ("go_to", {"url": "chrome://settings"}),
        ("go_to", {"url": "javascript://x/%0aalert(1)"}),
        ("go_to", {"url": "https://["}),
        ("go_to", {}),
        ("run_code", {"code": "1"}),
    ],
)
def test_steps_that_make_no_sense_are_refused(name: str, args: dict[str, Any]) -> None:
    with pytest.raises(BrowserError):
        step_for(name, args, PAGE)


def test_nothing_can_be_carried_away_from_an_empty_tab() -> None:
    address = {"url": "https://shop.example/find?q=shoes"}
    assert not step_for("go_to", address, Page("about:blank")).careful


def test_an_address_may_be_short() -> None:
    assert step_for("go_to", {"url": "example.com"}, Page()).args == {"url": "https://example.com"}


def _asks(dialog: str) -> Page:
    return Page("https://a.example/", "", "Really?", dialog=dialog)


@pytest.mark.parametrize(
    ("dialog", "args", "given", "careful"),
    [
        ("alert", {"accept": True}, {"accept": True}, False),
        ("confirm", {"accept": True, "text": "x"}, {"accept": True}, True),
        ("confirm", {"accept": False}, {"accept": False}, False),
        ("confirm", {}, {"accept": False}, False),
        ("prompt", {"accept": True, "text": "x"}, {"accept": True, "promptText": "x"}, True),
        ("beforeunload", {"accept": True}, {"accept": True}, True),
    ],
)
def test_a_dialog_is_answered(
    dialog: str, args: dict[str, Any], given: dict[str, Any], careful: bool
) -> None:
    step = step_for("answer_dialog", args, _asks(dialog))
    assert (step.tool, step.args, step.careful) == ("browser_handle_dialog", given, careful)
    assert "Really?" in step.shown


def test_a_long_answer_does_not_hide_the_question() -> None:
    step = step_for("answer_dialog", {"accept": True, "text": "x" * 900}, _asks("prompt"))
    assert "Really?" in step.shown[:500] and len(step.shown) < 500


def test_a_password_is_typed_but_not_told() -> None:
    page = Page(things={"e1": ("textbox", "Your password"), "e2": ("textbox", "Shipping")})
    step = step_for("type", {"ref": "e1", "text": "hunter2"}, page)
    assert step.args["text"] == "hunter2" and "hunter2" not in step.shown
    assert "'Oslo'" in step_for("type", {"ref": "e2", "text": "Oslo"}, page).shown


def test_every_tool_but_two_is_a_step() -> None:
    args = {"ref": "e4", "url": "a.example", "text": "x", "option": "x", "key": "End", "number": 1}
    for tool in TOOLS:
        if tool["name"] not in ("read_on", "finish"):
            page = _asks("confirm") if tool["name"] == "answer_dialog" else PAGE
            assert step_for(tool["name"], args, page).tool.startswith("browser_")
