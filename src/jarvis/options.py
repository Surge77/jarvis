"""What `jarvis talk` is told to do. Apart from `talk.py`, which takes long to load."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from jarvis.audio.echo_mode import EchoMode
from jarvis.platform.keys import HotkeySpec


class SetupError(RuntimeError):
    """Jarvis cannot start. The message is fit to show the user."""


@dataclass(frozen=True)
class TalkOptions:
    root: Path
    key: HotkeySpec
    approve: HotkeySpec
    deny: HotkeySpec
    look: HotkeySpec
    microphone: str | None = None
    speaker: str | None = None
    echo: EchoMode | None = None  # None: decide from the speaker
    trace: Path | None = None  # write a latency trace here (jarvis.trace)
    display: bool = True  # if its library is installed
    wake: bool = False  # "Jarvis" starts a conversation, like the talk key
    full_access: bool = False  # nothing waits for the approval key
    unlimited: bool = False  # and nothing on the PC is out of reach; needs full_access
    in_pictures: bool = False  # whether pictures and recordings of the screen show the display
