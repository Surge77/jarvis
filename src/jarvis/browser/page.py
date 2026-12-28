"""What the browser server says about a page, taken apart."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

_URL = re.compile(r"^- Page URL: (.*)$", re.MULTILINE)
_TITLE = re.compile(r"^- Page Title: (.*)$", re.MULTILINE)
_TAB = re.compile(r"^- \d+:( \(current\))? \[(.*)\]\(", re.MULTILINE)
# A line of the page is never as far left as these marks, whatever the site writes.
_YAML = re.compile(r"^```yaml\n(.*?)^```$", re.DOTALL | re.MULTILINE)
_NAME = r'"(?:[^"\\\n]|\\.)*"'
# Only the ref that the server gave it: the site can write "[ref=e2]" into its text.
_THING = re.compile(
    rf"^ *- '?([a-z]+)(?: ({_NAME}))?(?: \[[^\]\n]*\])*? \[ref=(\w+)\]", re.MULTILINE
)
_FIELD = re.compile(
    rf"^( *)(- '?textbox ({_NAME})(?: \[[^\]\n]*\])*'?)(:[^\n]*(?:\n\1 +[^\n]*)*)", re.MULTILINE
)
_VALUE = re.compile(r"^: ?\S|^ *- text: ?\S", re.MULTILINE)
_SECRET = re.compile(
    r"passw|passcode|passphrase|kennwort|contrase|mot de passe|\bsenha\b|\bpin\b|\bcv[vc]2?\b|"
    r"card.?(?:number|no\b)|(?:security|verification).?code",
    re.IGNORECASE,
)
_ASKS = re.compile(
    r'^### Modal state\n- \[(?:"(\w+)" dialog with message "(.*)"|.*)\]: can be handled by',
    re.DOTALL | re.MULTILINE,
)


@dataclass(frozen=True)
class Page:
    url: str = ""
    title: str = ""
    text: str = ""  # everything on it, each thing with its ref
    things: Mapping[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])
    tabs: tuple[str, ...] = ()  # their titles, if there are several
    tab: int = 0  # which of them this is
    dialog: str = ""  # alert, confirm, prompt or beforeunload: nothing works before its answer


@dataclass(frozen=True)
class Asks:
    """The page is blocked by a question."""

    dialog: str  # its kind; empty: it wants a file
    message: str = ""


def read_page(answer: str) -> Page:
    url, title, text = _URL.search(answer), _TITLE.search(answer), _YAML.search(answer)
    shown = _FIELD.sub(_without_secret, text[1].rstrip("\n")) if text else ""
    things = {ref: (kind, _plain(name)) for kind, name, ref in _THING.findall(shown)}
    tabs = _TAB.findall(answer.partition("```yaml")[0])
    return Page(
        url[1].strip() if url else "",
        title[1].strip() if title else "",
        shown,
        things,
        tuple(name for _, name in tabs),
        next((number for number, (current, _) in enumerate(tabs) if current), 0),
    )


def asks(answer: str) -> Asks | None:
    """What has to be answered before the page can be used again."""
    found = _ASKS.search(answer)
    return Asks(found[1] or "", found[2] or "") if found else None


def is_secret(name: str) -> bool:
    """Whether what stands in a field of that name is nobody's business."""
    return _SECRET.search(name) is not None


def _without_secret(found: re.Match[str]) -> str:
    """Chrome fills in the passwords it has saved."""
    indent, key, name, value = found.groups()
    if not is_secret(name) or not _VALUE.search(value):
        return found[0]
    return f"{indent}{key}: (filled in, hidden)"


def _plain(name: str) -> str:
    try:
        return str(json.loads(name.replace("''", "'"))) if name else ""
    except ValueError:
        return name.strip('"')
