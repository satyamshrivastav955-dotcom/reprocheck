"""The small commands: ``log``, ``ci``, ``doctor`` and ``clean``."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Final

from .._version import __version__
from ..source import find_tool
from .command import USAGE_ERROR, Refusal
from .gitcopy import GitError, run_git
from .rooms import CACHE_VOLUME, Engine, RoomError, find_engine, leftovers, run_program
from .screen import Screen
from .store import load, state_folder

# The published action.  It runs this same check on GitHub's computers.
ACTION: Final[str] = "satyamshrivastav955-dotcom/worksthere@v1"
WORKFLOW: Final[str] = ".github/workflows/worksthere.yml"


def _only(argv: list[str], command: str, most: int) -> None:
    unknown = next((text for text in argv if text.startswith("-")), None)
    if unknown is not None:
        raise Refusal(f"{command} has no option {unknown}.", "worksthere --help", USAGE_ERROR)
    if len(argv) > most:
        raise Refusal(f"{command} takes no more than {most} name.", code=USAGE_ERROR)


def log(argv: list[str]) -> int:
    """Print what the last check, or the last check of one target, printed."""

    _only(argv, "log", 1)
    saved = load(argv[0] if argv else None)
    if saved is None:
        what = f"{argv[0]} has not been checked yet." if argv else "Nothing has been checked yet."
        raise Refusal(what, "worksthere " + (argv[0] if argv else ""), USAGE_ERROR)
    sys.stdout.write(saved.log)
    return 0


# --- on every push ---------------------------------------------------------------------


def _branch(root: Path) -> str:
    for arguments in (
        ("symbolic-ref", "--short", "refs/remotes/origin/HEAD"),
        ("symbolic-ref", "--short", "HEAD"),
    ):
        try:
            found = run_git("-C", str(root), *arguments).decode("utf-8", "replace").strip()
        except GitError:
            continue
        if found:
            return found.removeprefix("origin/")
    return "main"


def _repository(root: Path) -> str | None:
    """``owner/name`` on GitHub, when the project has a remote there."""

    try:
        address = run_git("-C", str(root), "remote", "get-url", "origin").decode().strip()
    except (GitError, UnicodeDecodeError):
        return None
    match = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", address)
    return match[1] if match else None


def workflow_text(branch: str) -> str:
    return f"""\
# Checks that this project works for somebody who has just cloned it.
name: works there

on:
  push:
    branches: [{branch}]
  pull_request:

permissions:
  contents: read

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: {ACTION}
"""


def ci(argv: list[str]) -> int:
    """Write a workflow that runs the check, and print the badge for the README."""

    _only(argv, "ci", 0)
    here = Path.cwd().resolve()
    root = next((path for path in (here, *here.parents) if (path / ".git").exists()), None)
    if root is None:
        raise Refusal("This folder is not in a git repository.", "git init", USAGE_ERROR)
    screen = Screen()
    target = root / WORKFLOW
    if target.exists():
        screen.print(f"{WORKFLOW} is already there.")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(workflow_text(_branch(root)), encoding="utf-8", newline="\n")
        screen.print(f"  {screen.mark('ok')} {WORKFLOW}")
        screen.print()
        screen.print("  Commit and push this file. GitHub then checks every push.")
        screen.field("Next", f"git add {WORKFLOW}", "accent")
    name = _repository(root)
    if name is not None:
        address = f"https://github.com/{name}/actions/workflows/worksthere.yml"
        screen.print()
        screen.print("  A badge for the README:")
        screen.print()
        screen.print(f"[![works there]({address}/badge.svg)]({address})")
    return 0


# --- what is installed -----------------------------------------------------------------

_PROGRAMS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("python", ("--version",)),
    ("node", ("--version",)),
    ("go", ("version",)),
    ("cargo", ("--version",)),
    ("java", ("-version",)),
    ("dotnet", ("--version",)),
    ("php", ("--version",)),
    ("ruby", ("--version",)),
    ("cmake", ("--version",)),
)


def _version(name: str, arguments: tuple[str, ...]) -> str | None:
    """The version of a program on this computer, or ``None``."""

    path = find_tool(name) or (find_tool("python3") if name == "python" else None)
    if path is None:
        return None
    try:
        done = subprocess.run(
            [path, *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(rb"\d+(?:\.\d+)+", done.stdout)
    return match[0].decode() if match and done.returncode == 0 else None


def _size(folder: Path) -> int:
    total = 0
    for directory, _, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                continue
    return total


def _amount(size: float) -> str:
    for unit in ("bytes", "KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"


def doctor(argv: list[str]) -> int:
    """What this computer has, and what that allows."""

    _only(argv, "doctor", 0)
    screen = Screen()
    title = f"worksthere {__version__}"
    system = f"{platform.system()} {platform.release()}"
    screen.print(f"{screen.paint(title, 'bold')}, Python {platform.python_version()}, {system}")
    screen.print()
    engine: Engine | None = None
    problem: RoomError | None = None
    with ThreadPoolExecutor(12) as pool:
        searching = pool.submit(find_engine)
        found = dict(
            zip(
                [name for name, _ in _PROGRAMS] + ["git"],
                pool.map(lambda item: _version(*item), [*_PROGRAMS, ("git", ("--version",))]),
                strict=True,
            )
        )
        try:
            engine = searching.result()
        except RoomError as error:
            problem = error

    def row(good: bool, name: str, text: str) -> None:
        screen.print(f"  {screen.mark('ok' if good else 'skipped')} {name.ljust(12)} {text}")

    row(found["git"] is not None, "git", found["git"] or "not installed")
    if engine is not None:
        memory = f"{engine.memory / 1024**3:.1f} GB of memory" if engine.memory else "ready"
        row(engine.linux, engine.title, memory if engine.linux else "set to Windows containers")
    elif problem is not None:
        row(False, "container", str(problem))
    else:
        row(False, "container", "neither Docker nor Podman is installed")
    ready = [f"{name} {version}" for name, version in found.items() if version and name != "git"]
    row(bool(ready), "languages", ", ".join(ready) or "none installed")
    folder = state_folder()
    row(True, "storage", f"{folder}  {_amount(_size(folder))}")
    screen.print()
    if engine is not None and engine.linux:
        screen.print("  Ready. worksthere checks the project in this folder.")
    elif problem is not None:
        screen.field("Try", problem.hint)
    else:
        screen.paragraph(
            "Your own projects can run on this computer with worksthere --local. "
            "The full check, and somebody else's projects, need a container.",
        )
        screen.field("Get", "https://docs.docker.com/get-docker or https://podman.io")
    return 0


# --- cleaning up -----------------------------------------------------------------------


def _delete(engine: Engine) -> Iterator[str]:
    names = leftovers(engine)
    if names:
        run_program([engine.program, "rm", "--force", "--volumes", *names], limit=120)
        yield (
            "1 container that was left behind"
            if len(names) == 1
            else f"{len(names)} containers that were left behind"
        )
    volume = [engine.program, "volume", "rm", CACHE_VOLUME]
    if run_program(volume, limit=120).ok:
        yield f"the downloads kept in {engine.title}"


def clean(argv: list[str]) -> int:
    """Delete everything this tool keeps, and nothing else."""

    _only(argv, "clean", 0)
    screen = Screen()
    removed: list[str] = []
    try:
        engine = find_engine()
    except RoomError as error:
        engine = None
        screen.print(f"{error} Its downloads were not deleted.")
    if engine is not None:
        removed += _delete(engine)
    for name, text in (("cache", "downloads"), ("checks", "stored results")):
        folder = state_folder() / name
        if folder.is_dir():
            size = _amount(_size(folder))
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(f"{text} ({size})")
    if not removed:
        screen.print("There was nothing to delete.")
    for text in removed:
        screen.print(f"  {screen.mark('ok')} Deleted {text}")
    return 0


__all__ = ["ACTION", "WORKFLOW", "ci", "clean", "doctor", "log", "workflow_text"]
