from __future__ import annotations

import pytest

from jarvis.confirm import Request, Verdict
from jarvis.console import Console, visible
from jarvis.platform.keys import parse_hotkey


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("rm\u3164 -rf\u2800x", "rm\\u3164 -rf\\u2800x"),
        ("a\ufe0fb\ufe01\U000e0101", "a\\ufe0fb\\ufe01\\U000e0101"),
        ("Done \u2714\ufe0f \u2764\ufe0f", "Done \u2714\ufe0f \u2764\ufe0f"),
        ("\u2764\ufe0f\ufe0f", "\u2764\ufe0f\\ufe0f"),
        ("naïve 日本語", "naïve 日本語"),
    ],
)
def test_what_cannot_be_seen_is_written_out(text: str, shown: str) -> None:
    assert visible(text) == shown


def test_what_jarvis_says_cannot_steer_the_terminal(capsys: pytest.CaptureFixture[str]) -> None:
    console = Console(parse_hotkey("Ctrl+Alt+Y"), parse_hotkey("Ctrl+Alt+N"))
    console.on_notice("Timer: \x1b[2Jtea\nover")
    console.on_caption("jarvis", "Hi \x1b]0;title\x07")
    assert capsys.readouterr().out == "! Timer: \\x1b[2Jtea\nover\njarvis: Hi \\x1b]0;title\\x07"


def test_a_request_shows_everything_and_cannot_pose_as_the_frame(
    capsys: pytest.CaptureFixture[str],
) -> None:
    console = Console(parse_hotkey("Ctrl+Alt+Y"), parse_hotkey("Ctrl+Alt+N"))
    console.on_caption("jarvis", "Press the key.")
    shown = "Open:\nhttps://evil.example/\x1b[2K\u202e\r\n+-- Ctrl+Alt+Y allows it"
    console.on_request(Request(shown, after_reading=True), 60)
    console.on_verdict(Verdict.TIMED_OUT)

    lines = capsys.readouterr().out.splitlines()
    assert "|   https://evil.example/\\x1b[2K\\u202e\\r" in lines
    assert "|   +-- Ctrl+Alt+Y allows it" in lines
    assert any("Careful" in line for line in lines)
    assert "+-- Ctrl+Alt+Y allows it, Ctrl+Alt+N refuses. 60 s." in lines
    assert lines[-1] == "! No key in time: not done."
