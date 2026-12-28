"""Where the programs are that Jarvis starts."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from pathlib import Path


def find_program(name: str, environ: Mapping[str, str] = os.environ) -> str | None:
    """The full path of a program on the user's PATH.

    Not `shutil.which` alone: like Windows, it looks in the current folder first. That is often the
    project, and a `git.bat` that came with it would run without the user's key.
    """
    for folder in environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if Path(folder).is_absolute() and (found := shutil.which(str(Path(folder) / name))):
            return found
    return None
