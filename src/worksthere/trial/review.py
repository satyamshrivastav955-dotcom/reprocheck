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

from .causes import HOME_PATH, Cause, Evidence, absent_file, case_edits, own_path
from .facts import Facts
from .languages.base import make_targets
from .missing import Miss, candidates
from .plan import Part, Step
from .rooms import Outcome
from .tree import Folder

_MAX_FILES: Final[int] = 2500
_MAX_SIZE: Final[int] = 300_000
_CODE: Final = re.compile(
    r"\.(?:py|ipynb|[cm]?[jt]sx?|vue|svelte|go|rs|java|kt|rb|php|cs|c|h|cc|cpp|cxx|hpp|R|r|jl)$"
)
_SCRIPT: Final = re.compile(r"\.(?:[cm]?[jt]sx?|vue|svelte)$")
_NATIVE: Final = re.compile(r"\.(?:c|h|cc|cpp|cxx|hpp)$")
_ELSEWHERE: Final = re.compile(
    r"(?:^|/)(?:testdata|test_data|fixtures?|__mocks__|docs?|examples?|samples?|templates?|"
    r"node_modules|vendor|third_party|dist|build|\.\w+)/|\.d\.ts$|\.min\.js$"
)
_TESTS: Final = re.compile(
    r"(?:^|/)(?:tests?|__tests__|specs?|e2e)/|(?:^|/)(?:test_[^/]*|conftest\.py|"
    r"[^/]*[._-](?:test|spec|tests)\.\w+)$"
)
_COMMENT: Final = re.compile(r"^\s*(?:#(?!include|import)|//|\*|/\*|<!--|--|%|;)")
# A notebook uses "%" for its own commands, such as "%cd folder".
_PYTHON_COMMENT: Final = re.compile(r"^\s*#")
_IMPORT: Final = re.compile(
    r"(?:\bfrom|\bimport|\brequire\s*\(|\bimport\s*\()\s*['\"]((?:\.{1,2}|@)/[^'\"\n?]+)[^'\"\n]*['\"]"
)
_INCLUDE: Final = re.compile(r"^\s*#\s*include\s*\"([^\"\n]+)\"")
_FILE_NAME: Final = re.compile(
    r"['\"]((?:\./)?[\w./ -]{1,120}\.(?:csv|tsv|json|txt|xlsx?|png|jpe?g|gif|svg|ico|db|sqlite3?|"
    r"ya?ml|toml|html|css|pkl|pickle|pth?|h5|npy|npz|parquet|wav|mp3|ttf|ini|cfg|xml|sql))['\"]"
)
_USUAL: Final[frozenset[str]] = frozenset(
    "HOME PATH USER TEMP TMP TMPDIR SHELL LANG TERM DISPLAY APPDATA LOCALAPPDATA USERPROFILE "
    "PROGRAMFILES SYSTEMROOT VIRTUAL_ENV CONDA_PREFIX PWD HOSTNAME".split()
)
# A call that reads the file it names; one that may write it says nothing about others.
_READS: Final = re.compile(
    r"(?:\bopen|\bread_\w+|\bloadtxt|\bgenfromtxt|\bimread|\bimage\.load|\bImage\.open|\breadFile|"
    r"\breadFileSync|\bcreateReadStream|\bfopen|\bfile_get_contents|\bifstream\s*\w*|"
    r"\bFileReader|\bFile\.read|\bread\.csv|\breadRDS)\s*[({]\s*(?:pathlib\.)?(?:Path\(\s*)?"
    r"[rRbBuU]{0,2}(?P<quote>['\"])(?P<name>[^'\"\n]{1,200})(?P=quote)\s*"
    r"(?:\)|\}|,\s*(?:['\"](?:r[bt]?|utf-?8)['\"]|\w+\s*=|[({]))"
)
_WRITES: Final = re.compile(
    r"['\"][wax][bt+]?['\"]|\bwrite|\bsave|\bdump|\bto_\w+\(|\bexists|\bis_file|\bisfile|\bcreate",
    re.IGNORECASE,
)

# Names that git refuses to create on Windows.
_NOT_ON_WINDOWS: Final = re.compile(
    r"[<>:\"|?*\\\x00-\x1f]|[ .](?:/|$)|(?:^|/)(?:con|prn|aux|nul|com\d|lpt\d)(?:\.[^/]*)?(?:/|$)",
    re.IGNORECASE,
)
# Windows allows 260 characters, and the folder of the person needs some of them.
_LONG_PATH: Final[int] = 215


class Review:
    """The findings for one folder of the person's own project."""

    def __init__(self, facts: Facts) -> None:
        self.facts = facts

    @cached_property
    def _sources(self) -> list[str]:
        """The project's own programs, without its tests."""

        return [path for path in self._code if not _TESTS.search(path)]

    @cached_property
    def _code(self) -> list[str]:
        found = []
        for path in self.facts.here.files:
            if _CODE.search(path) and not _ELSEWHERE.search(path):
                full = self.facts.here.full(path)
                entry = self.facts.tree.entries[full]
                if entry.link is None and (entry.size <= _MAX_SIZE or path.endswith(".ipynb")):
                    found.append(full)
            if len(found) >= _MAX_FILES:
                break
        return found

    def _lines(self, path: str) -> Iterator[tuple[int, str]]:
        comment = _PYTHON_COMMENT if path.endswith(".ipynb") else _COMMENT
        for number, line in enumerate((self.facts.tree.code(path) or "").splitlines(), 1):
            if len(line) < 1000 and not comment.match(line):
                yield number, line

    def _spot(self, path: str, line: int) -> str:
        return self.facts.tree.spot(path, line)

    # --- letter case -------------------------------------------------------------------

    @cached_property
    def _names(self) -> set[str]:
        return {posixpath.basename(path) for path in self.facts.tree.entries}

    def imports(self) -> list[Cause]:
        """Imports whose file is spelled with other capital letters."""

        found: dict[str, Cause] = {}
        for path in self._code:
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

    def names_elsewhere(self) -> list[str]:
        """Names that other systems cannot store, which no run on Linux notices."""

        found = []
        inside = "" if self.facts.folder == "." else f"{self.facts.folder}/"
        paths = sorted(path for path in self.facts.tree.entries if path.startswith(inside))
        strange = [path for path in paths if _NOT_ON_WINDOWS.search(path)]
        long = [path for path in paths if len(path) > _LONG_PATH]
        if strange:
            found.append(
                f"Windows does not allow the name {_and_more(strange)}, so git clone fails there."
            )
        if long:
            found.append(
                f"The path {_and_more(long)} is too long for Windows, so git clone fails there."
            )
        folders = {folder for path in paths for folder in _folders(path)}
        first: dict[str, str] = {folder.lower(): f"{folder}/" for folder in sorted(folders)}
        for path in paths:
            other = first.setdefault(path.lower(), path)
            if other != path:
                found.append(
                    f"{other} and {path} differ only in capital letters. Windows and macOS keep "
                    "one of the two."
                )
                break
        return found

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

    # --- files that only this computer has ---------------------------------------------

    def files(self, part: Part) -> list[Cause]:
        """Files that the program reads and that other people do not have."""

        if not self.facts.tree.left_out:
            return []
        outcome = Outcome(1, 0.0, "")
        evidence = Evidence(self.facts, part, Step("start", ""), outcome, "/")
        found: dict[str, Cause] = {}
        written: set[str] = set()
        for path in self._sources:
            for number, line in self._lines(path):
                if _WRITES.search(line):
                    written.update(re.findall(r"['\"]([^'\"\n]+)['\"]", line))
                    continue
                for match in _READS.finditer(line):
                    name = match["name"].replace("\\\\", "\\")
                    miss = Miss("file", name.replace("\\", "/"), 0, path, number)
                    places = candidates(miss, self.facts.folder, "/")
                    if any(self.facts.left_out(place) for place in places):
                        cause = absent_file(evidence, miss)
                        if cause is not None and cause.fault == "project":
                            found.setdefault(name, cause)
        kept: dict[str, Cause] = {}
        for name, cause in found.items():
            if name not in written:
                kept.setdefault(cause.subject, cause)
        return list(kept.values())

    # --- one person's computer ---------------------------------------------------------

    def opened_paths(self) -> list[Cause]:
        """Reads of a file in the home folder of one person."""

        found: dict[str, Cause] = {}
        for path in self._sources:
            for number, line in self._lines(path):
                for match in _READS.finditer(line):
                    if HOME_PATH.match(match["name"]):
                        found.setdefault(path, own_path(self._spot(path, number), match["name"]))
        return list(found.values())

    def own_paths(self) -> list[str]:
        found: dict[str, str] = {}
        for path in self._sources:
            text = self.facts.tree.code(path) or ""
            if not re.search(r"sers|/home/|/content/drive/", text):
                continue
            for number, line in self._lines(path):
                match = HOME_PATH.search(line)
                if match:
                    shown = match[0].rstrip(".,;:)]").replace("\\\\", "\\")
                    found.setdefault(path, own_path(self._spot(path, number), shown[:80]).headline)
        return list(found.values())

    def variables(self) -> list[str]:
        """Settings that Python code cannot do without and that nothing explains."""

        found: dict[str, str] = {}
        for path in self._sources:
            if not path.endswith((".py", ".ipynb")):
                continue
            text = self.facts.tree.code(path) or ""
            given = set(
                re.findall(r"environ\[['\"](\w+)['\"]\]\s*=[^=]|setdefault\(['\"](\w+)", text)
            )
            ready = {name for pair in given for name in pair}
            for number, line in self._lines(path):
                for name in re.findall(r"\benviron\[\s*['\"]([A-Z][A-Z0-9_]+)['\"]\s*\]", line):
                    if name in ready or name in _USUAL or self.facts.variable_documented(name):
                        continue
                    found.setdefault(
                        name,
                        f"{self._spot(path, number)} needs the variable {name}, and nothing tells "
                        "people to set it.",
                    )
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
        found = self._workflow_scripts()
        name = next((n for n in here.top("*") if re.match(r"readme(?:\.\w+)?$", n, re.I)), None)
        text = here.text(name) if name else None
        if not name or not text:
            return list(found.values())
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

    def _workflow_scripts(self) -> dict[str, str]:
        """Scripts that a GitHub workflow runs and no package.json has."""

        found: dict[str, str] = {}
        tree = self.facts.tree
        for path in tree.entries if self._scripts else ():
            if not re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
                continue
            for number, line in enumerate((tree.text(path) or "").splitlines(), 1):
                match = re.search(r"\b(?:npm|yarn|pnpm) run ([a-z][\w:.-]*\w)(?![\w$}{])", line)
                if match is None or "--if-present" in line or line.lstrip().startswith("#"):
                    continue
                if match[1] not in self._scripts:
                    found[match[1]] = (
                        f"{path} line {number} says {match[0]}, but there is no script named "
                        f"{match[1]}."
                    )
        return found

    def _other_makefiles(self) -> bool:
        here = self.facts.here
        text = here.text("Makefile") or ""
        others = [p for p in here.match("Makefile", "*.mk", "GNUmakefile") if p != "Makefile"]
        return bool(others) or bool(re.search(r"^-?include |^%|^\$\(", text, re.MULTILINE))

    # --- everything together -----------------------------------------------------------

    def warnings(self, part: Part, known: Iterable[Cause] = ()) -> list[str]:
        """At most a handful of things worth fixing that decide nothing."""

        said = {cause.subject for cause in known}
        seen = [*self.imports(), *self.files(part)[:3]]
        found = [cause.headline for cause in seen if cause.subject not in said]
        found += self.names_elsewhere()
        found += self.file_names()[:2]
        found += self.own_paths()[:2]
        found += self.variables()[:2]
        found += self.instructions()[:3]
        pointers = self.facts.large_file_pointers
        if pointers:
            more = f" and {len(pointers) - 1} more" if len(pointers) > 1 else ""
            found.append(
                f"{pointers[0]}{more} would arrive empty: people need Git LFS to receive them."
            )
        return found[:5]


def _and_more(paths: list[str]) -> str:
    return paths[0] + (f" (and {len(paths) - 1} more)" if len(paths) > 1 else "")


def _folders(path: str) -> Iterator[str]:
    while path := posixpath.dirname(path):
        yield path


def ignores_case(folder: Path) -> bool:
    """Whether this computer treats ``a`` and ``A`` in file names as the same."""

    swapped = str(folder).swapcase()
    return swapped != str(folder) and os.path.exists(swapped)


__all__ = ["Review", "ignores_case"]
