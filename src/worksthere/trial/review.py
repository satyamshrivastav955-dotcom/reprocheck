"""Problems that can be seen without running anything.

A run on this computer cannot notice that a name differs only in letter case, and no
run reads the README.  These findings are warnings, with one exception: an import that
works only where ``a`` and ``A`` are the same fails on every Linux computer.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Iterable, Iterator
from functools import cached_property
from pathlib import Path
from typing import Final

from .causes import HOME_PATH, Cause, case_edits
from .facts import Facts
from .languages.base import make_targets
from .missing import Miss, candidates
from .tree import Folder

_MAX_FILES: Final[int] = 2500
_MAX_SIZE: Final[int] = 300_000
_CODE: Final = re.compile(
    r"\.(?:py|ipynb|[cm]?[jt]sx?|vue|svelte|go|rs|java|kt|rb|php|cs|c|h|cc|cpp|cxx|hpp|R|r|jl)$"
)
_SCRIPT: Final = re.compile(r"\.(?:[cm]?[jt]sx?|vue|svelte)$")
_NATIVE: Final = re.compile(r"\.(?:c|h|cc|cpp|cxx|hpp)$")
_ELSEWHERE: Final = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|specs|e2e|testdata|fixtures?|docs?|examples?|samples?|"
    r"node_modules|vendor|third_party|dist|build|\.\w+)/|(?:^|/)(?:test_[^/]*|conftest\.py|"
    r"[^/]*[._-](?:test|spec|tests)\.\w+)$|\.d\.ts$|\.min\.js$"
)
_COMMENT: Final = re.compile(r"^\s*(?:#(?!include|import)|//|\*|/\*|<!--|--|%|;)")
_IMPORT: Final = re.compile(
    r"(?:\bfrom|\bimport|\brequire\s*\(|\bimport\s*\()\s*['\"]((?:\.{1,2}|@)/[^'\"\n?]+)[^'\"\n]*['\"]"
)
_INCLUDE: Final = re.compile(r"^\s*#\s*include\s*\"([^\"\n]+)\"")
_FILE_NAME: Final = re.compile(
    r"['\"]((?:\./)?[\w./ -]{1,120}\.(?:csv|tsv|json|txt|xlsx?|png|jpe?g|gif|svg|ico|db|sqlite3?|"
    r"ya?ml|toml|html|css|pkl|pickle|pth?|h5|npy|npz|parquet|wav|mp3|ttf|ini|cfg|xml|sql))['\"]"
)


class Review:
    """The findings for one folder of the person's own project."""

    def __init__(self, facts: Facts) -> None:
        self.facts = facts

    @cached_property
    def _sources(self) -> list[str]:
        found = []
        for path in self.facts.here.files:
            if _CODE.search(path) and not _ELSEWHERE.search(path):
                full = self.facts.here.full(path)
                entry = self.facts.tree.entries[full]
                if entry.link is None and entry.size <= _MAX_SIZE:
                    found.append(full)
            if len(found) >= _MAX_FILES:
                break
        return found

    def _lines(self, path: str) -> Iterator[tuple[int, str]]:
        for number, line in enumerate((self.facts.tree.text(path) or "").splitlines(), 1):
            if len(line) < 1000 and not _COMMENT.match(line):
                yield number, line

    # --- letter case -------------------------------------------------------------------

    @cached_property
    def _names(self) -> set[str]:
        return {posixpath.basename(path) for path in self.facts.tree.entries}

    def imports(self) -> list[Cause]:
        """Imports whose file is spelled with other capital letters."""

        found: dict[str, Cause] = {}
        for path in self._sources:
            pattern = (
                _IMPORT if _SCRIPT.search(path) else _INCLUDE if _NATIVE.search(path) else None
            )
            if pattern is None:
                continue
            kind = "node" if pattern is _IMPORT else "header"
            for number, line in self._lines(path):
                for match in pattern.finditer(line):
                    name = match[1]
                    if kind == "header" and posixpath.basename(name) in self._names:
                        continue
                    cause = self._other_case(Miss(kind, name, 0, path, number))
                    if cause is not None:
                        found.setdefault(cause.subject, cause)
        return list(found.values())

    def _other_case(self, miss: Miss) -> Cause | None:
        absent = self.facts.other_case(candidates(miss, self.facts.folder, "/"))
        if absent is None:
            return None
        actual = posixpath.basename(absent.actual)
        same = actual.lower() == posixpath.basename(absent.path).lower()
        shown = f"named {actual}" if same and actual != posixpath.basename(absent.path) else ""
        return Cause(
            "letter-case",
            f"{miss.user}:{miss.line} uses {miss.name}, but the file is "
            f"{shown or 'in ' + absent.actual}.",
            details=("Windows and macOS ignore the difference between a and A. Linux does not.",),
            fix=(f"Write the name exactly as the file has it: {absent.actual}",),
            where=f"{miss.user}:{miss.line}",
            subject=absent.path,
            edits=case_edits(f"{miss.user}:{miss.line}", miss.name, absent.actual),
        )

    def _somewhere(self, name: str) -> bool:
        """Whether a file with exactly this path exists below any folder."""

        return any(path.endswith("/" + name) for path in self.facts.tree.entries)

    def file_names(self) -> list[str]:
        """Names in quotes that fit a file only when capital letters are ignored."""

        found: dict[str, str] = {}
        for path in self._sources:
            for number, line in self._lines(path):
                for match in _FILE_NAME.finditer(line):
                    name = match[1].removeprefix("./")
                    cause = self._other_case(Miss("file", name, 0, path, number))
                    if cause is not None and not self._somewhere(name):
                        found.setdefault(
                            cause.subject, f"{cause.headline} Linux tells the two apart."
                        )
        return list(found.values())

    # --- one person's computer ---------------------------------------------------------

    def own_paths(self) -> list[str]:
        found: dict[str, str] = {}
        for path in self._sources:
            text = self.facts.tree.text(path) or ""
            if "sers" not in text and "/home/" not in text:
                continue
            for number, line in self._lines(path):
                match = HOME_PATH.search(line)
                if match:
                    shown = match[0].rstrip(".,;:)]").replace("\\\\", "\\")
                    text_ = f"{path}:{number} uses {shown[:80]}, a folder on one person's computer."
                    found.setdefault(path, text_)
        return list(found.values())

    # --- the README --------------------------------------------------------------------

    @cached_property
    def _scripts(self) -> set[str]:
        """The scripts of every package.json in the project."""

        names: set[str] = set()
        for path in self.facts.tree.entries:
            if posixpath.basename(path) == "package.json" and "node_modules/" not in path:
                folder = Folder(self.facts.tree, posixpath.dirname(path) or ".")
                scripts = folder.json("package.json").get("scripts")
                names.update(scripts if isinstance(scripts, dict) else ())
        return names

    def instructions(self) -> list[str]:
        """Commands in the README that cannot work."""

        here = self.facts.here
        name = next((n for n in here.top("*") if re.match(r"readme(?:\.\w+)?$", n, re.I)), None)
        text = here.text(name) if name else None
        if not name or not text:
            return []
        found: dict[str, str] = {}
        shown = here.full(name)
        manifest = here.first("package.json")
        targets = make_targets(here) if here.first("Makefile") else set()
        built = here.first("CMakeLists.txt", "configure", "configure.ac", "meson.build")
        fenced = False
        for number, line in enumerate(text.splitlines(), 1):
            if re.match(r"\s*(?:```|~~~)", line):
                fenced = not fenced
                continue
            for match in re.finditer(r"\b(?:npm|yarn|pnpm|bun) run ([a-z][\w:.-]*\w)", line):
                script = match[1]
                if manifest and self._scripts and script not in self._scripts:
                    found[script] = (
                        f"{shown} line {number} says {match[0]}, but there is no script "
                        f"named {script}."
                    )
            for match in re.finditer(r"pip3? install (?:-\w+ )*-r[ =]([\w./-]+\.txt)", line):
                if posixpath.basename(match[1]) not in self._names:
                    found[match[1]] = (
                        f"{shown} line {number} uses {match[1]}, which is not in the project."
                    )
            command = re.match(r"\s*(?:\$ |> )?make ([a-z][\w-]*)\s*$", line)
            if fenced and command and targets and not built and command[1] not in targets:
                if not self._other_makefiles():
                    found[command[1]] = (
                        f"{shown} line {number} says make {command[1]}, but the Makefile has no "
                        f"target named {command[1]}."
                    )
        return list(found.values())

    def _other_makefiles(self) -> bool:
        here = self.facts.here
        text = here.text("Makefile") or ""
        others = [p for p in here.match("Makefile", "*.mk", "GNUmakefile") if p != "Makefile"]
        return bool(others) or bool(re.search(r"^-?include |^%|^\$\(", text, re.MULTILINE))

    # --- everything together -----------------------------------------------------------

    def warnings(self, known: Iterable[Cause] = ()) -> list[str]:
        """At most a handful of things worth fixing that decide nothing."""

        said = {cause.subject for cause in known}
        found = [cause.headline for cause in self.imports() if cause.subject not in said]
        found += self.file_names()[:2]
        found += self.own_paths()[:2]
        found += self.instructions()[:3]
        pointers = self.facts.large_file_pointers
        if pointers:
            more = f" and {len(pointers) - 1} more" if len(pointers) > 1 else ""
            found.append(
                f"{pointers[0]}{more} would arrive empty: people need Git LFS to receive them."
            )
        return found[:5]


def ignores_case(folder: Path) -> bool:
    """Whether this computer treats ``a`` and ``A`` in file names as the same."""

    swapped = str(folder).swapcase()
    return swapped != str(folder) and os.path.exists(swapped)


__all__ = ["Review", "ignores_case"]
