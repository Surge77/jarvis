from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from fake_pc import FakePc
from jarvis.policy import Policy
from jarvis.tools.base import ToolError
from jarvis.tools.delete import DeleteFiles


@pytest.fixture
def project(tmp_path: Path) -> Path:
    project = tmp_path / "shop"
    project.mkdir()
    for name in ("a.log", "b.log", "keep.txt"):
        (project / name).touch()
    return project


def make(project: Path, *own: Path) -> tuple[DeleteFiles, FakePc]:
    pc = FakePc(project.parent)
    return DeleteFiles(Policy(project, unlimited=True), pc, print, off_limits=own), pc


async def test_inside_and_outside_the_project(project: Path) -> None:
    (project.parent / "old").mkdir()
    tool, pc = make(project)
    done = await tool.run({"paths": ["*.log", "a.log", str(project.parent / "old")]})
    assert pc.did == ["recycle ['a.log', 'b.log', 'old']"]
    assert done.output == "In the Recycle Bin: a.log, b.log, old."
    assert str(project / "a.log") in tool.preview({"paths": ["a.log"]})


@pytest.mark.parametrize(
    ("paths", "says"),
    [
        (None, "list of paths"),
        ([], "list of paths"),
        ([" "], "list of paths"),
        (["gone.txt"], "no 'gone.txt'"),
        (["*.gone"], "no "),
        (["C:\\"], "never deletes"),
        (["\\\\server\\share\\x"], "not on this PC"),
    ],
)
async def test_what_is_not_deleted(project: Path, paths: Any, says: str) -> None:
    tool, pc = make(project)
    with pytest.raises(ToolError, match=says):
        await tool.run({"paths": paths})
    assert pc.did == []


async def test_its_own_files_stay(project: Path) -> None:
    tool, _ = make(project, project / "notes" / "me.md")
    (project / "notes").mkdir()
    with pytest.raises(ToolError, match="own files"):
        await tool.run({"paths": ["notes"]})


async def test_two_stars_are_not_the_folder_itself(project: Path) -> None:
    (project / "sub" / "deep").mkdir(parents=True)
    tool, pc = make(project)
    await tool.run({"paths": ["**"]})
    assert pc.did == ["recycle ['a.log', 'b.log', 'keep.txt', 'sub']"]


async def test_brackets_are_part_of_a_name(project: Path) -> None:
    for name in ("film [1].mkv", "film [2].mkv", "film 1.mkv"):
        (project / name).touch()
    tool, pc = make(project)
    await tool.run({"paths": ["film [1]*"]})
    assert pc.did == ["recycle ['film [1].mkv']"]


async def test_all_of_a_folder_can_be_too_much(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, pc = make(project)
    monkeypatch.setenv("USERPROFILE", str(project))
    for path in ("*", "*.*", "**", "..\\shop\\*", "$env:USERPROFILE\\*", "~\\*"):
        with pytest.raises(ToolError, match="too much"):
            await tool.run({"paths": [path]})
    assert pc.did == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("path", ["C:\\Windows.", "C:\\PROGRA~1", "C:\\Windows\\.\\System32 "])
async def test_no_other_way_to_write_it_helps(project: Path, path: str) -> None:
    tool, pc = make(project)
    with pytest.raises(ToolError, match=r"never deletes|There is no"):
        await tool.run({"paths": [path]})
    assert pc.did == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
async def test_the_link_goes_and_not_what_it_leads_to(project: Path) -> None:
    import _winapi

    (project.parent / "films").mkdir()
    _winapi.CreateJunction(str(project.parent / "films"), str(project / "link"))
    tool, _ = make(project)
    assert str(project / "link") in tool.preview({"paths": ["link"]})


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_puts_it_into_the_bin(project: Path) -> None:
    from jarvis.platform.recycle import recycle

    recycle([project / "a.log", project / "b.log"])
    assert [path.name for path in project.iterdir()] == ["keep.txt"]
