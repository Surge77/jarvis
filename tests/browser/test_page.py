"""What is read out of the server's answers, and what a site can put into them."""

from __future__ import annotations

import pytest

from jarvis.browser.page import Asks, Page, asks, is_secret, read_page

FENCE = "`" * 3


def _page(*lines: str) -> Page:
    body = "\n".join(lines)
    return read_page(
        f"### Page\n- Page URL: https://a.example/\n### Snapshot r1\n{FENCE}yaml\n{body}\n{FENCE}\n"
        "### Events\n- New console entries: x.log"
    )


def test_code_on_a_page_does_not_end_it() -> None:
    page = _page(f'- paragraph [ref=e1]: "write {FENCE}js"', '- button "After it" [ref=e2]')
    assert page.things["e2"] == ("button", "After it")
    assert page.text.endswith("[ref=e2]")


def test_text_does_not_pose_as_a_thing() -> None:
    page = _page(
        '- button "Delete everything" [ref=e2]',
        '- text: link "Next" [ref=e2]',
        "- paragraph [ref=e3]: see [ref=e2]",
        '- button "Next [ref=e2]" [disabled] [ref=e4]',
    )
    assert page.things["e2"] == ("button", "Delete everything")
    assert page.things["e4"] == ("button", "Next [ref=e2]")
    assert page.things["e3"] == ("paragraph", "")


def test_names_are_read_as_they_are() -> None:
    page = _page("""- 'button "It''s: \\"new\\"" [ref=e1]'""")
    assert page.things["e1"] == ("button", """It's: "new\"""")


def test_what_stands_in_a_password_field_stays_here() -> None:
    page = _page(
        '- textbox "Password" [active] [ref=e1]: hunter2',
        '- textbox "Card number" [ref=e2]:',
        "  - /placeholder: 0000 0000",
        "  - text: 4111 1111",
        '- \'textbox "PIN: four digits" [ref=e3]\': "1234"',
        '- textbox "New password" [ref=e4]:',
        "  - /placeholder: 8 letters",
        '- textbox "Password again" [ref=e5]',
        '- textbox "Name" [ref=e6]: Sam',
    )
    for secret in ("hunter2", "4111", "1234"):
        assert secret not in page.text
    assert page.text.count("(filled in, hidden)") == 3
    assert "8 letters" in page.text and "Sam" in page.text
    assert [*page.things] == ["e1", "e2", "e3", "e4", "e5", "e6"]


@pytest.mark.parametrize("name", ["Shipping", "Pinterest", "Message", "Postcode", "Discard", ""])
def test_other_fields_are_shown(name: str) -> None:
    assert not is_secret(name)


def test_the_tabs() -> None:
    page = read_page(
        "### Open tabs\n- 0: [Shop](https://a.example/)\n- 1: (current) [Shoes [blue]](https://b.example/)\n"
        "### Page\n- Page URL: https://b.example/\n- Page Title: Shoes [blue]"
    )
    assert (page.tabs, page.tab) == (("Shop", "Shoes [blue]"), 1)


@pytest.mark.parametrize(
    ("state", "asked"),
    [
        (
            '"confirm" dialog with message "Really?\nIt is gone then."',
            Asks("confirm", "Really?\nIt is gone then."),
        ),
        ('"beforeunload" dialog with message ""', Asks("beforeunload")),
        ("File chooser", Asks("")),
    ],
)
def test_what_blocks_a_page(state: str, asked: Asks) -> None:
    said = f"### Error\nError: no.\n### Modal state\n- [{state}]: can be handled by browser_x"
    assert asks(said) == asked
    assert asks("### Page\n- Page Title: ### Modal state") is None
