from __future__ import annotations

import os
from pathlib import Path

import pytest

from jarvis.files import write_whole


def test_the_text_is_on_the_disk_before_the_name_is_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "deep" / "notes.md"
    write_whole(path, "old")
    seen: list[str] = []

    def fsync(_: int) -> None:
        seen.append(path.read_text())

    monkeypatch.setattr(os, "fsync", fsync)
    write_whole(path, "new")
    assert (seen, path.read_text()) == (["old"], "new")


def test_a_failure_leaves_the_old_file_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "notes.md"
    write_whole(path, "old")

    def full(_: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError, match="No space"):
        write_whole(path, "new")
    assert [p.name for p in tmp_path.iterdir()] == ["notes.md"]
    assert path.read_text() == "old"
