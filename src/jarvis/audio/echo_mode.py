"""The ways to ignore Jarvis's own voice. Apart from `echo.py`, which takes long to load."""

from __future__ import annotations

from enum import StrEnum


class EchoMode(StrEnum):
    OFF = "off"
    CANCEL = "cancel"
    HALF_DUPLEX = "half-duplex"
