"""Which programs of this computer stand in for the ones in a container."""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Final

from ..source import find_tool
from .plan import Part

# How to ask for a version, and how many of its numbers matter.
_ASK: Final[dict[str, tuple[tuple[str, ...], int]]] = {
    "Go": (("go", "version"), 2),
    "Java": (("java", "-version"), 1),
    "Node": (("node", "--version"), 1),
    "PHP": (("php", "--version"), 2),
    "Python": (("python", "--version"), 2),
    "Ruby": (("ruby", "--version"), 2),
    "Rust": (("rustc", "--version"), 2),
    ".NET": (("dotnet", "--version"), 1),
}


def _output(*command: str) -> str:
    """What a program prints, or nothing when it does not work."""

    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""


def python_for(version: str) -> str | None:
    """The Python on this computer that fits best, preferring the wanted version."""

    uv = find_tool("uv")
    for wanted in (version, "") if uv is not None else ():
        find = [str(uv), "python", "find", "--no-project", "--no-python-downloads"]
        found = _output(*find, *([wanted] if wanted else []))
        path = found.strip().splitlines()[-1:] or [""]
        if path[0] and Path(path[0]).is_file():
            return path[0]
    for name in (f"python{version}", "python3", "python"):
        program = find_tool(name)
        # Windows has a "python3" that only opens the Microsoft Store.
        if program is not None and "Python" in _output(program, "--version"):
            return program
    # The Python that runs this tool, unless the tool is a single program.
    return None if getattr(sys, "frozen", False) else sys.executable


def settle(part: Part) -> Part:
    """The same plan, described by the versions that this computer really has."""

    title, _, wanted = part.runtime.partition(" ")
    if title not in _ASK:
        return part
    (name, argument), numbers = _ASK[title]
    program = python_for(wanted) if title == "Python" else find_tool(name)
    if program is None:
        # The room says what is missing.
        return part
    match = re.search(r"\d+(?:\.\d+)*", _output(program, argument))
    actual = ".".join(match[0].split(".")[:numbers]) if match else wanted
    if title == "Java" and match and match[0].startswith("1."):
        actual = match[0].split(".")[1]
    interpreter = program if title == "Python" else ""
    return _described(part, title, wanted, actual, interpreter)


def _described(part: Part, title: str, wanted: str, actual: str, interpreter: str) -> Part:
    notes = list(part.notes)
    if actual != wanted and wanted[:1].isdigit():
        notes.append(
            f"This computer has {title} {actual}. In a container it would be {title} {wanted}."
        )
    other = part.alternative
    if other is not None:
        other = _described(other, title, other.runtime.partition(" ")[2], actual, interpreter)
    runtime = f"{title} {actual}"
    return replace(part, runtime=runtime, notes=notes, interpreter=interpreter, alternative=other)


__all__ = ["python_for", "settle"]
