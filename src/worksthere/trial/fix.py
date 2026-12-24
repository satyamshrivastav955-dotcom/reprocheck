"""``worksthere fix``: make the changes that the last check suggested.

Only the person's own files change, only after they were shown, and nothing is
committed.  Everything a program cannot decide is listed for the person to do.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .causes import COMMANDS, ECHO, Edit
from .command import USAGE_ERROR, Parser, Refusal
from .screen import Screen
from .store import load


@dataclass
class Change:
    """Everything that one suggestion asks for."""

    reason: str
    root: Path
    # Where commands of the project's own tools run.
    folder: Path
    edits: list[Edit] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    # Left for the person.
    by_hand: list[str] = field(default_factory=list)

    @property
    def possible(self) -> bool:
        return bool(self.edits or self.commands)


def read_change(cause: dict[str, Any], root: Path, folder: str) -> Change:
    """Turn a stored suggestion into something that can be done."""

    change = Change(str(cause.get("message", "")), root, root / folder)
    for item in cause.get("edits") or ():
        change.edits.append(
            Edit(item["action"], item["file"], item["text"], item["line"], item["old"])
        )
    if change.edits:
        return change
    for text in cause.get("fix") or ():
        echo = ECHO.match(text)
        if echo:
            path = echo["file"]
            if folder != "." and not (root / path).exists():
                path = f"{folder}/{path}"
            action = "append" if echo["how"] == ">>" else "write"
            change.edits.append(Edit(action, path, echo["text"].strip("\"'")))
        elif COMMANDS.match(text):
            change.commands.append(text)
        else:
            change.by_hand.append(text)
    return change


def describe(edit: Edit) -> str:
    if edit.action == "replace":
        return f"{edit.file}:{edit.line}  {edit.old} -> {edit.text}"
    if edit.action == "delete":
        return f"{edit.file}:{edit.line}  delete {edit.old}"
    if edit.action == "write":
        return f"{edit.file}  {edit.text}"
    return f"{edit.file}  + {edit.text}"


# --- changing files --------------------------------------------------------------------


class NotChanged(Exception):
    """The file is not as it was when it was checked."""


def _inside(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise NotChanged(f"{name} is outside the project")
    return path


def apply_edit(root: Path, edit: Edit) -> None:
    """Change one file, keeping its line endings and everything else in it."""

    path = _inside(root, edit.file)
    if edit.action == "write":
        path.write_text(edit.text + "\n", encoding="utf-8", newline="\n")
        return
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    ending = "\r\n" if "\r\n" in old else "\n"
    if edit.action == "append":
        if edit.text in old.splitlines():
            raise NotChanged(f"{edit.file} already has it")
        gap = "" if not old or old.endswith("\n") else ending
        new = old + gap + edit.text + ending
    elif edit.action == "dependency":
        new = add_dependency(old, edit.text, ending)
    else:
        lines = old.splitlines(keepends=True)
        if not 0 < edit.line <= len(lines) or edit.old not in lines[edit.line - 1]:
            raise NotChanged(f"{edit.file} was changed after the check")
        line = lines[edit.line - 1]
        lines[edit.line - 1] = "" if edit.action == "delete" else line.replace(edit.old, edit.text)
        new = "".join(lines)
    path.write_bytes(new.encode("utf-8"))


def add_dependency(text: str, package: str, ending: str = "\n") -> str:
    """Add a package to ``dependencies`` in the ``[project]`` table of a pyproject.toml."""

    table = re.search(r"^\[project\][^\n]*\n(?P<body>(?:(?!^\[)[^\n]*\n?)*)", text, re.MULTILINE)
    if table is None:
        raise NotChanged("pyproject.toml has no [project] table")
    found = re.search(r"^dependencies\s*=\s*\[", table["body"], re.MULTILINE)
    if found is None:
        position = table.start("body")
        return text[:position] + f'dependencies = ["{package}"]{ending}' + text[position:]
    start = table.start("body") + found.end()
    end = _closing(text, start)
    inner = text[start:end]
    if "\n" in inner:
        kept = inner.rstrip()
        comma = "" if not kept or kept.endswith(",") else ","
        return f'{text[:start]}{kept}{comma}{ending}    "{package}",{ending}{text[end:]}'
    comma = ", " if inner.strip().rstrip(",") else ""
    return f'{text[:start]}{inner.strip().rstrip(",")}{comma}"{package}"{text[end:]}'


def _closing(text: str, position: int) -> int:
    """The end of a TOML array; brackets inside strings and comments do not count."""

    for match in re.compile(r"\"[^\"\n]*\"|'[^'\n]*'|#[^\n]*|\]").finditer(text, position):
        if match[0] == "]":
            return match.start()
    raise NotChanged("pyproject.toml could not be read")


def _run(command: str, folder: Path) -> str:
    """Run a command of the project's own tools; return why it failed, or nothing."""

    words = shlex.split(command)
    program = shutil.which(words[0])
    if program is None:
        return f"{words[0]} is not installed"
    done = subprocess.run(
        [program, *words[1:]],
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if done.returncode == 0:
        return ""
    lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
    return lines[-1][:200] if lines else f"it ended with code {done.returncode}"


# --- the command -----------------------------------------------------------------------


def _changes(argument: str | None) -> tuple[Path, list[Change]]:
    saved = load(argument)
    if saved is None:
        raise Refusal("There is no check to take suggestions from.", "worksthere", USAGE_ERROR)
    data = saved.data
    root = Path(str(data.get("root") or ""))
    if not data.get("root") or not root.is_dir():
        raise Refusal(
            "The last check was not about a folder on this computer.",
            "Run worksthere in your own project first.",
            USAGE_ERROR,
        )
    changes = []
    for project in data.get("projects", ()):
        for part in project.get("parts", ()):
            for cause in part.get("causes", ()):
                changes.append(read_change(cause, root, part.get("folder") or "."))
    return root, changes


def _show(screen: Screen, changes: list[Change]) -> None:
    for number, change in enumerate(changes, 1):
        screen.paragraph(change.reason, f"  {number}  ")
        for edit in change.edits:
            screen.print("     " + screen.paint(describe(edit), "accent"))
        for command in change.commands:
            screen.print("     " + screen.paint(command, "accent"))
        for text in change.by_hand:
            screen.paragraph(f"By hand: {text}", "     ", "quiet")
        screen.print()


def fix(argv: list[str]) -> int:
    parser = Parser(prog="worksthere fix", add_help=False, allow_abbrev=False)
    parser.add_argument("target", nargs="?")
    parser.add_argument("--yes", "-y", action="store_true")
    arguments = parser.parse_args(argv)
    root, changes = _changes(arguments.target)
    screen = Screen()
    if not changes:
        screen.print("The last check found nothing to fix.")
        return 0
    _show(screen, changes)
    possible = [change for change in changes if change.possible]
    if not possible:
        screen.print("  These changes need a person.")
        return 0
    if not arguments.yes:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise Refusal("Nothing was changed.", "Add --yes to make these changes.", USAGE_ERROR)
        what = "this change" if len(possible) == 1 else "these changes"
        if input(f"  Make {what}? [Y/n] ").strip().lower() not in {"", "y", "yes"}:
            screen.print("  Nothing was changed.")
            return 0
        screen.print()
    failed = False
    for change in possible:
        for edit in change.edits:
            try:
                apply_edit(root, edit)
                screen.print(f"  {screen.mark('ok')} {describe(edit)}")
            except (NotChanged, OSError, UnicodeDecodeError) as error:
                failed = True
                screen.print(f"  {screen.mark('skipped')} {describe(edit)}   {error}")
        for command in change.commands:
            folder = root if command.startswith("git ") else change.folder
            problem = _run(command, folder)
            failed = failed or bool(problem)
            mark = screen.mark("failed" if problem else "ok")
            screen.print(f"  {mark} {command}" + (f"   {problem}" if problem else ""))
    screen.print()
    screen.print("  Nothing was committed. Look at the changes, then check again.")
    screen.field("Next", "worksthere", "accent")
    return 1 if failed else 0


__all__ = ["Change", "NotChanged", "add_dependency", "apply_edit", "describe", "fix", "read_change"]
