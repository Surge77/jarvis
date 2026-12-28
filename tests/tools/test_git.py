import shutil
import subprocess
from pathlib import Path

import pytest

from jarvis.policy import Policy
from jarvis.tokens import estimate_tokens
from jarvis.tools.git import GitStatus, risky_repo_keys
from jarvis.tools.git_summary import MAX_TOKENS, summarize

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git not installed")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    assert GIT is not None
    subprocess.run([GIT, "init", "-q", "-b", "main"], cwd=tmp_path, check=True)  # noqa: S603
    (tmp_path / "a.py").write_text("x = 1\n")
    return tmp_path


def test_summarize_groups_changes_and_hides_secrets() -> None:
    porcelain = (
        "## main...origin/main [ahead 1]\0"
        " M src/app.py\0"
        "M  src/staged.py\0"
        "?? new.py\0"
        "?? .env\0"
        "R  renamed.py\0old.py\0"
    )
    text = summarize(porcelain)
    assert "branch: main" in text
    assert "modified: src/app.py" in text
    assert "staged: src/staged.py, renamed.py" in text
    assert "untracked: new.py" in text
    assert ".env" not in text
    assert "old.py" not in text


def test_summarize_clean_tree() -> None:
    assert summarize("## main\0") == "branch: main\nworking tree clean"


def test_summarize_repository_with_no_commits() -> None:
    assert summarize("## No commits yet on main\0").startswith("branch: main")


@needs_git
async def test_git_status_on_a_real_repository(repo: Path) -> None:
    result = await GitStatus(Policy(repo)).run({})

    assert not result.error
    assert "branch: main" in result.output
    assert "untracked: a.py" in result.output


@needs_git
async def test_git_status_outside_a_repository_reports_an_error(tmp_path: Path) -> None:
    result = await GitStatus(Policy(tmp_path)).run({})
    assert result.error


def _git(repo: Path, *args: str) -> None:
    assert GIT is not None
    subprocess.run([GIT, *args], cwd=repo, check=True)  # noqa: S603


def _set(repo: Path, key: str, value: str) -> None:
    _git(repo, "config", key, value)


@needs_git
async def test_repo_config_that_runs_a_program_is_refused_and_never_runs(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    marker = tmp_path_factory.mktemp("marker") / "ran"
    hook = repo / "hook.sh"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n")
    _set(repo, "core.fsmonitor", f"sh '{hook.as_posix()}'")

    result = await GitStatus(Policy(repo)).run({})

    assert result.error
    assert "core.fsmonitor" in result.output
    assert not marker.exists()


@needs_git
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("filter.evil.clean", "sh evil.sh"),
        ("filter..clean", "sh evil.sh"),
        ("diff.evil.textconv", "sh evil.sh"),
        ("include.path", "../shared.gitconfig"),
        ("core.pager", "sh evil.sh"),
    ],
)
async def test_other_command_running_keys_are_refused(repo: Path, key: str, value: str) -> None:
    _set(repo, key, value)
    result = await GitStatus(Policy(repo)).run({})
    assert result.error
    assert key in result.output


def test_only_repository_scopes_are_checked() -> None:
    listing = (
        "system\0filter.lfs.clean\0"
        "global\0core.editor\0"
        "local\0core.fsmonitor\0"
        "worktree\0diff.x.textconv\0"
        "local\0user.name\0"
    )
    assert risky_repo_keys(listing) == ["core.fsmonitor", "diff.x.textconv"]


def test_line_separator_characters_cannot_split_a_key() -> None:
    # str.splitlines() would split on U+2028 and hide the key; NUL parsing does not.
    listing = "local\0filter.a\u2028b.clean\0"
    assert risky_repo_keys(listing) == ["filter.a\u2028b.clean"]


@needs_git
async def test_unicode_line_separator_in_a_filter_name_is_still_refused(repo: Path) -> None:
    _set(repo, "filter.a\u2028b.clean", "sh evil.sh")
    result = await GitStatus(Policy(repo)).run({})
    assert result.error


def test_a_file_can_be_staged_and_changed_again() -> None:
    text = summarize("## main\0MM b.py\0")
    assert "staged: b.py" in text
    assert "modified: b.py" in text


@pytest.mark.parametrize("code", ["UU", "AA", "DU"])
def test_a_conflict_is_not_called_staged(code: str) -> None:
    assert summarize(f"## main\0{code} a.py\0") == "branch: main\nin conflict: a.py"


def test_a_file_that_was_a_secret_before_it_was_renamed_stays_hidden() -> None:
    assert summarize("## main\0R  notes.txt\0.env\0") == "branch: main\nworking tree clean"


def test_a_new_project_with_thousands_of_files_does_not_fill_the_conversation() -> None:
    text = summarize("## main\0" + "".join(f"?? src/module{n}.py\0" for n in range(6000)))
    assert "src/module0.py" in text
    assert "and 5980 more" in text
    assert len(text) < 1_000
    long = summarize("## main\0" + "".join(f"?? {'1' * 200}{n}\0" for n in range(6000)))
    assert estimate_tokens(long) < MAX_TOKENS + 50


@needs_git
async def test_names_in_other_scripts_are_readable(repo: Path) -> None:
    (repo / "हिसाब.py").write_text("")
    assert "हिसाब.py" in (await GitStatus(Policy(repo)).run({})).output


@needs_git
async def test_only_the_project_is_listed_not_what_lies_beside_it(repo: Path) -> None:
    project = repo / "apps" / "shop"
    project.mkdir(parents=True)
    (project / "cart.py").write_text("")
    assert "this whole folder" in (await GitStatus(Policy(project)).run({})).output
    _git(repo, "add", "apps")
    output = (await GitStatus(Policy(project)).run({})).output
    assert "staged: cart.py" in output
    assert "a.py" not in output
