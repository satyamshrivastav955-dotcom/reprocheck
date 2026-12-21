"""What every language recipe shares."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from ..plan import Part, Step
from ..tree import Folder

HOME = "/home/dev"
# A program that is still running after so many seconds has started.
START_SECONDS = 15.0
# Checked by hand against the registries on 2026-12-25.  Ubuntu 24.04 is also what
# "runs-on: ubuntu-latest" means, so it has the compilers that most projects are built with.
BASE_IMAGE = "buildpack-deps:noble"


@dataclass(frozen=True)
class Language:
    """How to recognise a language and what its projects need."""

    name: str
    title: str
    # Files that make a folder a project of this language, most telling first.
    manifests: tuple[str, ...]
    # Source file endings, to compare languages when several have a manifest.
    suffixes: tuple[str, ...]
    # Build the default plan for a folder; the text is a version named by a workflow.
    recipe: Callable[[Folder, str], Part | None]
    # Loose source files without any manifest are enough.
    loose: bool = False


def forced(hint: str) -> str | None:
    """A version that the check itself insists on, because another one failed."""

    return hint.removeprefix("=") if hint.startswith("=") else None


def readme_version(folder: Folder, name: str, number: str) -> str | None:
    """The version of a runtime that the README asks for, such as ``Python 3.9``."""

    text = None
    for place in dict.fromkeys((folder.path, ".")):
        here = Folder(folder.tree, place)
        readme = here.first("README.md", "README.rst", "README.txt", "README", "readme.md")
        text = here.text(readme) if readme else None
        if text and re.search(rf"\b(?:{name})\b", text, re.IGNORECASE):
            break
    match = re.search(
        rf"\b(?:{name})(?:\s+versions?)?\s*[:=]?\s*\(?\s*(>=|≥|>)?(?:==?|~)?\s*v?({number})\b"
        r"(\s*\+|\s*(?:or|and)\s+(?:higher|above|newer|later|up)|[ \t]*[-–][ \t]*v?\d|"  # noqa: RUF001
        r"[ \t]*(?:/|,|and|or|to)[ \t]*v?\d)?",
        text or "",
        re.IGNORECASE,
    )
    # "3.9 or newer" and "3.8 to 3.11" leave the choice open.
    return match[2] if match and not match[1] and not match[3] else None


def start(command: str, source: str, shown: str = "", *, advisory: bool = False) -> Step:
    """Start a program and see whether it stays up or ends well.

    A compiler has already accepted an ``advisory`` one.  When it ends with an error that
    nothing explains, it may only have wanted arguments, so that decides nothing.
    """

    return Step(
        "start",
        command,
        source,
        shown=shown,
        limit=START_SECONDS,
        stays_up=True,
        advisory=advisory,
    )


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def listed(words: list[str]) -> str:
    """``a``, ``a and b`` or ``a, b and c``."""

    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def make_targets(folder: Folder) -> list[str]:
    """The targets of a Makefile that a person can ask for."""

    text = folder.text("Makefile") or folder.text("makefile") or folder.text("GNUmakefile") or ""
    return re.findall(r"^([A-Za-z][\w.-]*)\s*:(?![=:])", text, re.MULTILINE)


__all__ = [
    "BASE_IMAGE",
    "HOME",
    "Language",
    "START_SECONDS",
    "forced",
    "listed",
    "make_targets",
    "plural",
    "readme_version",
    "start",
]
