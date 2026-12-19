"""The project exactly as somebody else would receive it.

Every way of getting a project ends up as a :class:`Tree`: a list of files with their
content.  Planning reads from it, and a container receives it as one tar stream, so a
stranger's project is never written to this computer as ordinary files.
"""

from __future__ import annotations

import fnmatch
import io
import json
import os
import posixpath
import re
import time
import tomllib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Final

from ..source import (
    SourceSelection,
    files_left_out,
    lf_chunks,
    resolve_link,
    select_source,
)
from . import notebooks
from .envfile import secret_names

if TYPE_CHECKING:
    import tarfile

TEXT_LIMIT: Final[int] = 2 * 1024 * 1024
# A notebook also holds its pictures.
NOTEBOOK_LIMIT: Final[int] = 64 * 1024 * 1024
# The person inside the container.  An unusual number never clashes with an image's own.
CONTAINER_USER: Final[int] = 1234


@dataclass(frozen=True, slots=True)
class Entry:
    """One file somebody else would receive."""

    path: str
    size: int = 0
    executable: bool = False
    link: str | None = None


class Tree:
    """A project's files.  Subclasses say where the content comes from."""

    kind = "folder"
    # The person running this wrote or chose the code, as opposed to a link or a zip.
    own = True

    def __init__(self, name: str, entries: Iterable[Entry]) -> None:
        self.name = name
        self.entries: dict[str, Entry] = {entry.path: entry for entry in entries}
        self.commit: str | None = None
        self.notes: list[str] = []
        # On this computer, but not in git.
        self.left_out: tuple[str, ...] = ()
        # Git submodules that were included, and those a plain clone leaves empty.
        self.submodules: tuple[str, ...] = ()
        self.absent_submodules: tuple[str, ...] = ()
        self._documents: dict[tuple[str, str], Any] = {}
        self._folders: set[str] | None = None

    # --- content -------------------------------------------------------------------

    def read(self, path: str) -> bytes:
        raise NotImplementedError

    def stream(self, path: str) -> tuple[int, IO[bytes]]:
        data = self.read(path)
        return len(data), io.BytesIO(data)

    def git_directory(self) -> Path | None:
        """A clean ``.git`` for tools that read the version from it, or ``None``."""

        return None

    def last_change(self) -> date | None:
        """The day on which somebody last worked on the project, when that is known."""

        return None

    def close(self) -> None:
        """Release temporary files."""

    # --- questions -----------------------------------------------------------------

    @property
    def folders(self) -> set[str]:
        if self._folders is None:
            found: set[str] = set()
            for path in self.entries:
                parent = posixpath.dirname(path)
                while parent and parent not in found:
                    found.add(parent)
                    parent = posixpath.dirname(parent)
            self._folders = found
        return self._folders

    def follow(self, path: str) -> str | None:
        """The real file behind ``path``, following the project's own links."""

        entry = self.entries.get(path)
        if entry is not None and entry.link is None:
            return path
        links = {name: item.link for name, item in self.entries.items() if item.link is not None}
        if not links:
            return None
        target = resolve_link(path, links)
        found = self.entries.get(target) if target else None
        return target if found is not None and found.link is None else None

    def has(self, path: str) -> bool:
        return path in self.entries or path in self.folders

    def text(self, path: str) -> str | None:
        """A text file's content, or ``None`` when absent, huge or binary."""

        key = ("text", path)
        if key not in self._documents:
            self._documents[key] = self._read_text(path, TEXT_LIMIT)
        value = self._documents[key]
        return value if isinstance(value, str) else None

    def notebook(self, path: str) -> notebooks.Notebook | None:
        """The code of a Jupyter notebook, or ``None`` when it is not a valid one."""

        key = ("notebook", path)
        if key not in self._documents:
            try:
                value = notebooks.read(self._read_text(path, NOTEBOOK_LIMIT) or "")
            except (ValueError, KeyError, TypeError, RecursionError):
                value = None
            self._documents[key] = value
        found = self._documents[key]
        return found if isinstance(found, notebooks.Notebook) else None

    def code(self, path: str) -> str | None:
        """What a person wrote in a file: of a notebook, only the code in its cells."""

        if not path.endswith(".ipynb"):
            return self.text(path)
        found = self.notebook(path)
        return found.code if found is not None else None

    def spot(self, path: str, line: int) -> str:
        """A place as people look it up; ``line`` counts in :meth:`code`."""

        found = self.notebook(path) if path.endswith(".ipynb") else None
        if found is not None:
            return f"{path} cell [{found.cell(line)}]"
        return f"{path}:{line}"

    def _read_text(self, path: str, limit: int) -> str | None:
        real = self.follow(path)
        if real is None or self.entries[real].size > limit:
            return None
        try:
            data = self.read(real)
        except OSError:
            return None
        return decode(data)

    def document(self, path: str, parse: Callable[[str], Any], kind: str) -> Any:
        """A parsed file, or ``None`` when it is absent or malformed."""

        key = (kind, path)
        if key not in self._documents:
            text = self.text(path)
            value = None
            if text is not None:
                try:
                    value = parse(text)
                except (ValueError, RecursionError):
                    value = None
            self._documents[key] = value
        return self._documents[key]


def decode(data: bytes) -> str | None:
    """Text in the encodings project files really use, or ``None`` for binary data."""

    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        # PowerShell writes UTF-16 when somebody runs "pip freeze > requirements.txt".
        encoding = "utf-16"
    elif b"\x00" in data[:8192]:
        return None
    else:
        encoding = "utf-8-sig"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        return data.decode("latin-1")


class Folder:
    """One folder of a tree; names are relative to it."""

    def __init__(self, tree: Tree, path: str = ".") -> None:
        self.tree = tree
        self.path = path
        self._prefix = "" if path == "." else path + "/"
        self._files: list[str] | None = None

    @property
    def name(self) -> str:
        return self.tree.name if self.path == "." else posixpath.basename(self.path)

    def full(self, name: str) -> str:
        return posixpath.normpath(self._prefix + name)

    def has(self, name: str) -> bool:
        return self.tree.has(self.full(name))

    def first(self, *names: str) -> str | None:
        return next((name for name in names if self.full(name) in self.tree.entries), None)

    def text(self, name: str) -> str | None:
        return self.tree.text(self.full(name))

    def json(self, name: str) -> dict[str, Any]:
        value = self.tree.document(self.full(name), json.loads, "json")
        return value if isinstance(value, dict) else {}

    def toml(self, name: str) -> dict[str, Any]:
        value = self.tree.document(self.full(name), tomllib.loads, "toml")
        return value if isinstance(value, dict) else {}

    def yaml(self, name: str) -> Any:
        from .yamlread import parse_yaml

        return self.tree.document(self.full(name), parse_yaml, "yaml")

    @property
    def files(self) -> list[str]:
        """Every file below this folder, relative to it."""

        if self._files is None:
            size = len(self._prefix)
            self._files = [path[size:] for path in self.tree.entries if self._inside(path)]
        return self._files

    def _inside(self, path: str) -> bool:
        return path.startswith(self._prefix)

    def match(self, *patterns: str) -> list[str]:
        """Files whose name (or path, when the pattern has a slash) fits a pattern."""

        found = []
        for path in self.files:
            name = posixpath.basename(path)
            if any(fnmatch.fnmatchcase(path if "/" in p else name, p) for p in patterns):
                found.append(path)
        return found

    def top(self, *patterns: str) -> list[str]:
        """Like :meth:`match`, for files directly in this folder."""

        return [
            path
            for path in self.files
            if "/" not in path and any(fnmatch.fnmatchcase(path, p) for p in patterns)
        ]


# --- a folder on this computer ---------------------------------------------------------


class FolderTree(Tree):
    """A project folder: what git tracks, or the folder minus junk and secrets."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve(strict=True)
        self._normalize: set[str] = set()
        self._holder: Any = None
        self._git: Path | None = None
        selection = select_source(self.root)
        super().__init__(self.root.name or "project", self._entries(selection, ""))
        self.kind = "git" if selection.mode == "git" else "folder"
        self.reason = selection.reason
        self.deleted = selection.deleted
        # Committed ".env" files with real secrets in them, and the names of these.
        self.exposed: dict[str, list[str]] = {}
        for path in selection.private if self.kind == "git" else ():
            self._add_env(path)
        self.left_out = files_left_out(self.root)
        self._add_submodules(selection.submodules)

    def _entries(self, selection: SourceSelection, prefix: str) -> Iterator[Entry]:
        for item in selection.copied:
            path = prefix + item.path
            if item.link_target is not None:
                yield Entry(path, link=item.link_target)
                continue
            location = self.root / path
            executable = item.executable
            if os.name == "nt" and selection.mode != "git":
                # Windows cannot say; a file that starts with "#!" is meant to be run.
                executable = _starts_as_script(location)
            if item.normalize_eol:
                self._normalize.add(path)
            yield Entry(path, location.stat().st_size, executable)

    def _add_env(self, path: str) -> None:
        """Include a committed ``.env``, as others receive it, unless it holds secrets."""

        location = self.root / path
        if location.is_symlink() or not location.is_file():
            return
        secrets = secret_names(decode(location.read_bytes()) or "")
        if secrets:
            self.exposed[path] = secrets
        else:
            self.entries[path] = Entry(path, location.stat().st_size)

    def _add_submodules(self, paths: tuple[str, ...]) -> None:
        """Include submodules only when the project tells people to fetch them."""

        self.absent_submodules = paths
        if not paths or not mentions_submodules(self):
            return
        for path in paths:
            location = self.root / path
            if location.is_dir() and any(location.iterdir()):
                for entry in self._entries(select_source(location), path + "/"):
                    self.entries[entry.path] = entry
                self.submodules += (path,)
        self.absent_submodules = tuple(path for path in paths if path not in self.submodules)
        self._folders = None

    def changed(self) -> int:
        """How many tracked files differ from the last commit."""

        from .gitcopy import GitError, run_git

        if self.kind != "git":
            return 0
        try:
            output = run_git(
                "-C", str(self.root), "status", "--porcelain", "-z", "--untracked-files=no"
            )
        except GitError:
            return 0
        return sum(bool(re.match(rb"[ MADRCTU]{2} ", item)) for item in output.split(b"\0"))

    def last_change(self) -> date | None:
        from .gitcopy import commit_day

        if self.kind == "git":
            return commit_day(self.root, "HEAD")
        times = [
            (self.root / path).stat().st_mtime
            for path, entry in self.entries.items()
            if entry.link is None and (self.root / path).is_file()
        ]
        return datetime.fromtimestamp(max(times)).date() if times else None

    def read(self, path: str) -> bytes:
        with (self.root / path).open("rb") as stream:
            return b"".join(lf_chunks(stream, path in self._normalize))

    def stream(self, path: str) -> tuple[int, IO[bytes]]:
        if path in self._normalize:
            return super().stream(path)
        stream = (self.root / path).open("rb")
        return os.fstat(stream.fileno()).st_size, stream

    def git_directory(self) -> Path | None:
        if self.kind != "git" or not (self.root / ".git").exists():
            return None
        if self._git is None:
            import tempfile

            from .gitcopy import clean_copy

            self._holder = tempfile.TemporaryDirectory(
                prefix="worksthere-git-", ignore_cleanup_errors=True
            )
            self._git = clean_copy(
                self.root, Path(self._holder.name) / "git", history=needs_history(self)
            )
        return self._git

    def close(self) -> None:
        if self._holder is not None:
            self._holder.cleanup()
            self._holder = None


def _starts_as_script(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return stream.read(2) == b"#!"
    except OSError:
        return False


# Tools that work out a project's version number from its git tags.
_VERSION_TOOLS = re.compile(
    r"setuptools[_-]scm|hatch[_-]vcs|versioneer|versioningit|dunamai|dynamic-versioning|"
    r"vcs[_-]versioning|\bpbr\b|flit[_-]scm|miniver|git\s+describe|GitVersion|"
    r"Nerdbank\.GitVersioning|MinVer|axion-release|git-version|nebula\.release|jgitver|"
    r"reckon|gitflow|git-commit-id|semver-from-git",
    re.IGNORECASE,
)
_VERSION_FILES = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "pom.xml",
    "Directory.Build.props",
    "Directory.Packages.props",
    "version.json",
    "Makefile",
    "CMakeLists.txt",
    "meson.build",
    "package.json",
    "configure.ac",
)


# They read git's files themselves, and stop when an old version of a file is not there.
_OWN_READERS = re.compile(
    r"GitVersion|Nerdbank\.GitVersioning|axion-release|nebula\.release|jgitver|reckon",
    re.IGNORECASE,
)


def _version_texts(tree: Tree) -> Iterator[str]:
    ends = (".props", ".csproj", ".fsproj", ".targets")
    projects = sorted(
        (p for p in tree.entries if p.endswith(ends)),
        key=lambda p: ends.index("." + p.rsplit(".", 1)[1]),
    )
    return (tree.text(name) or "" for name in [*_VERSION_FILES, *projects[:50]])


def needs_history(tree: Tree) -> bool:
    """Whether the build reads git tags, which a copy of the newest commit lacks."""

    return any(_VERSION_TOOLS.search(text) for text in _version_texts(tree))


def reads_old_files(tree: Tree) -> bool:
    """Whether the history has to come with the old versions of all files."""

    return any(_OWN_READERS.search(text) for text in _version_texts(tree))


def mentions_submodules(tree: Tree) -> bool:
    """Whether the project's documents or workflows say to fetch submodules."""

    for path in tree.entries:
        name = posixpath.basename(path).lower()
        documents = path.count("/") <= 1 and name.endswith((".md", ".rst", ".txt", ".adoc"))
        workflow = path.startswith(".github/workflows/") and name.endswith((".yml", ".yaml"))
        script = "/" not in path and name in {"makefile", "cmakelists.txt", "bootstrap", "readme"}
        if (documents or workflow or script) and re.search(
            r"submodule|--recursive|--recurse", tree.text(path) or "", re.IGNORECASE
        ):
            return True
    return False


# --- sending a tree --------------------------------------------------------------------


def write_tar(tree: Tree, output: IO[bytes]) -> int:
    """Write the project as a tar stream; return how many of its files were sent.

    All names are relative to the project.  An entry for a folder above it would make
    ``tar`` change a folder that belongs to somebody else, and fail.
    """

    import tarfile

    # Equal times keep "make" from rebuilding generated files, as after a git clone.
    moment = int(time.time()) - 10
    made: set[str] = set()

    def header(path: str) -> tarfile.TarInfo:
        info = tarfile.TarInfo(path)
        info.uid = info.gid = CONTAINER_USER
        info.uname = info.gname = ""
        info.mtime = moment
        return info

    with tarfile.open(fileobj=output, mode="w|", format=tarfile.GNU_FORMAT) as archive:

        def folder(path: str) -> None:
            missing = []
            while path and path not in made:
                missing.append(path)
                path = posixpath.dirname(path)
            for name in reversed(missing):
                made.add(name)
                info = header(name)
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)

        def add(path: str, size: int, stream: IO[bytes], mode: int) -> None:
            folder(posixpath.dirname(path))
            info = header(path)
            info.size, info.mode = size, mode
            archive.addfile(info, stream)

        for path in sorted(tree.entries):
            entry = tree.entries[path]
            if entry.link is not None:
                folder(posixpath.dirname(path))
                info = header(path)
                info.type, info.linkname = tarfile.SYMTYPE, entry.link
                archive.addfile(info)
                continue
            size, stream = tree.stream(path)
            with stream:
                add(path, size, stream, 0o755 if entry.executable else 0o644)
        git = tree.git_directory()
        if git is not None:
            for location in _files_below(git):
                name = location.relative_to(git).as_posix()
                with location.open("rb") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    add(f".git/{name}", size, stream, 0o644)
            for name in ("refs/heads", "refs/tags", "objects/info", "objects/pack"):
                folder(f".git/{name}")
    return len(tree.entries)


def _files_below(root: Path) -> Iterator[Path]:
    for directory, names, files in os.walk(root):
        names.sort()
        for name in sorted(files):
            yield Path(directory) / name


__all__ = [
    "CONTAINER_USER",
    "Entry",
    "Folder",
    "FolderTree",
    "Tree",
    "decode",
    "mentions_submodules",
    "needs_history",
    "reads_old_files",
    "write_tar",
]
