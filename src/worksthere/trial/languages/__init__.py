"""Every language this tool knows, and how to tell which one a folder is written in."""

from __future__ import annotations

import posixpath
import re
from collections import Counter
from typing import Final

from ..tree import Folder
from . import node, python
from .base import Language
from .compiled import DOTNET, GO, JAVA, RUST, C
from .other import OTHER
from .web import PAGES, PHP, RUBY

LANGUAGES: Final[tuple[Language, ...]] = (
    python.LANGUAGE,
    node.LANGUAGE,
    GO,
    RUST,
    JAVA,
    DOTNET,
    PHP,
    RUBY,
    C,
    *OTHER,
    PAGES,
)
BY_NAME: Final[dict[str, Language]] = {language.name: language for language in LANGUAGES}
# Other people's code, generated code and texts say little about the project itself.
_FOREIGN: Final = re.compile(
    r"(?:^|/)(?:vendor|third_party|thirdparty|external|extern|deps|node_modules|bower_components|"
    r"docs?|website|examples?|samples?|fixtures?|testdata|static|public|assets|dist|build|out|"
    r"target|\.\w[^/]*)/|\.min\.js$|\.d\.ts$"
)


def _manifest(folder: Folder, language: Language) -> str | None:
    named = folder.first(*(name for name in language.manifests if "*" not in name))
    if named:
        return named
    patterns = [name for name in language.manifests if "*" in name]
    return next(iter(folder.top(*patterns)), None) if patterns else None


def ranked(folder: Folder) -> list[tuple[Language, str | None]]:
    """The languages of a folder with the file that shows it, most likely first."""

    suffixes: Counter[str] = Counter()
    for path in folder.files:
        if not _FOREIGN.search(path):
            suffixes[posixpath.splitext(path)[1].lower()] += 1
    found: list[tuple[float, int, Language, str | None]] = []
    for order, language in enumerate(LANGUAGES):
        count = sum(suffixes[suffix] for suffix in language.suffixes)
        manifest = _manifest(folder, language)
        if manifest is not None:
            # A package.json next to another language often only holds tools.
            score = 10.0 + count
            if language.name == "node" and not _is_program(folder):
                score = 5.0
        elif language.loose and count:
            score = min(count, 50) / 100
            if language.name == "pages":
                score = 0.005
            elif language.name == "node":
                if folder.match("*.html", "*.htm"):
                    # Scripts for a browser do not run in Node.
                    continue
                score = 0.006
        else:
            continue
        found.append((score, -order, language, manifest))
    found.sort(key=lambda item: (-item[0], -item[1]))
    return [(language, manifest) for _, _, language, manifest in found]


def _is_program(folder: Folder) -> bool:
    """Whether ``package.json`` describes a program or library, not only tools."""

    package = folder.json("package.json")
    scripts = package.get("scripts")
    names = set(scripts) if isinstance(scripts, dict) else set()
    keys = {"dependencies", "main", "module", "exports", "bin", "workspaces", "types"}
    return bool(names & {"build", "start", "test", "dev"} or keys & set(package)) or bool(
        folder.first("deno.json", "deno.jsonc")
    )


def is_project(folder: Folder) -> bool:
    """Whether the folder has a file that describes a project."""

    return any(_manifest(folder, language) for language in LANGUAGES) or bool(
        folder.first("Makefile", "makefile", "GNUmakefile", "Dockerfile")
    )


def holds_program(folder: Folder) -> bool:
    """Whether a folder without such a file still is a program, such as ``backend/app.py``."""

    return bool(folder.first(*python.ENTRY_POINTS)) and not folder.first("__init__.py")


__all__ = ["BY_NAME", "LANGUAGES", "Language", "holds_program", "is_project", "ranked"]
