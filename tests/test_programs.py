"""A program is one the user has installed, never one that came with a project."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from jarvis.programs import find_program


def _made(folder: Path, name: str = "tool.bat") -> Path:
    folder.mkdir(exist_ok=True)
    (folder / name).write_text("@echo off\r\n")
    return folder / name


@pytest.fixture(autouse=True)
def _like_a_plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)


@pytest.mark.parametrize("path", ["", ".", ";;", "bin;.;"])
def test_the_current_folder_does_not_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    _made(tmp_path)
    _made(tmp_path / "bin")
    monkeypatch.chdir(tmp_path)
    assert find_program("tool", {"PATH": path}) is None


def test_the_first_one_on_the_path_is_taken(tmp_path: Path) -> None:
    first, second = _made(tmp_path / "a b"), _made(tmp_path / "c")
    path = os.pathsep.join(["", f'"{first.parent}"', str(second.parent)])
    found = find_program("tool", {"PATH": path})
    assert found is not None
    assert Path(found).samefile(first)
