"""What `git status` says, in a few lines that fit into a conversation."""

from __future__ import annotations

from pathlib import PurePosixPath

from jarvis.policy import is_sensitive
from jarvis.tokens import estimate_tokens

MAX_TOKENS = 1_500  # billed again with every turn (ADR-0017); a new project can have 1000s of files
_NAMES_SHOWN = 20  # of each kind
_CONFLICTS = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
_MOVED = "RC"  # renamed or copied: the old name follows


def summarize(porcelain: str, *, inside: str = "") -> str:
    """Turn `git status --porcelain=v1 -z --branch` into short lines; hide sensitive paths.

    `inside`: what the project's paths begin with, if it is a folder of a larger repository.
    """
    branch = "unknown"
    kinds = ("in conflict", "staged", "modified", "untracked", "other")
    groups: dict[str, list[str]] = {kind: [] for kind in kinds}
    entries = iter(porcelain.split("\0"))
    for entry in entries:
        if entry.startswith("## "):
            branch = entry[3:].split("...")[0].removeprefix("No commits yet on ")
            continue
        code, path = entry[:2], entry[3:].removeprefix(inside)
        old = next(entries, "") if any(c in _MOVED for c in code) else ""
        if not entry or any(is_sensitive(PurePosixPath(name)) for name in (path, old)):
            continue
        name = path if path.isprintable() else repr(path)
        if inside.startswith(entry[3:]):  # git names only the folder in which all is new
            name = "this whole folder"
        if code == "??":
            groups["untracked"].append(name)
        elif code in _CONFLICTS:
            groups["in conflict"].append(name)
        else:  # it can be both: staged, and changed again since
            if code[0] != " ":
                groups["staged"].append(name)
            if code[1] == "M":
                groups["modified"].append(name)
            elif code[1] != " ":
                groups["other"].append(f"{code[1]} {name}")
    room = MAX_TOKENS
    out = [f"branch: {branch}"]
    for kind, names in groups.items():
        shown: list[str] = []
        for name in names[:_NAMES_SHOWN]:
            room -= estimate_tokens(name) + 1
            if room < 0:
                break
            shown.append(name)
        if names:
            rest = len(names) - len(shown)
            more = [f"and {rest} more"] if rest else []
            out.append(f"{kind}: {', '.join(shown + more)}")
    if len(out) == 1:
        out.append("working tree clean")
    return "\n".join(out)
