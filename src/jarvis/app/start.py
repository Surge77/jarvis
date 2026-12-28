"""Starts `jarvis talk`, with the display if its library is there."""

from __future__ import annotations

import asyncio

from jarvis.options import TalkOptions
from jarvis.talk import talk

_MISSING = "No display: its library is not installed (uv sync --extra hud). Everything else works."


def start(options: TalkOptions) -> None:
    """Until Jarvis ends. Raises SetupError if it cannot start, and KeyboardInterrupt on Ctrl+C."""
    if options.display:
        try:
            from jarvis.app import shell  # Qt takes a moment to load, and may not be there
        except ImportError:
            print(_MISSING)
        else:
            shell.run(lambda eyes: talk(options, eyes), in_pictures=options.in_pictures)
            return
    asyncio.run(talk(options))
