"""Which files does somebody else receive?

A project that works only because of a file on your computer is the most common
"works on my machine" bug, so the clean room must be built from what a stranger
gets and nothing else.  One function, :func:`select_source`, answers that question
for the scanner, the fingerprint and the workspace copy.

``git``       files tracked by git, with the working tree's current content;
``folder``    everything except known junk and secrets, when git cannot answer;
``snapshot``  a workspace this process created, which is already a selection.

``.env`` is never copied, not even when it is committed: install scripts run with
the network on and must not be able to read it.
"""

from __future__ import annotations

import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Final, Iterator

IGNORED_DIRECTORY_NAMES: Final[frozenset[str]] = frozenset(
    {
        ".git",
        ".venv",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        ".pytest_cache",
        "coverage",
        ".ruff_cache",
        ".mypy_cache",
        ".hypothesis",
        ".tox",
        ".nox",
        ".pytype",
        "htmlcov",
    }
)
# Generated-output directories are skipped only at the project root.  A package
# directory such as ``src/pkg/build/`` is source and must not be dropped silently.
ROOT_ONLY_IGNORED_NAMES: Final[frozenset[str]] = frozenset({"dist", "build", "coverage", "htmlcov"})
# Evidence this tool wrote, under its current and its former name.
TOOL_STATE_NAMES: Final[frozenset[str]] = frozenset({".worksthere", ".reprocheck"})

# Extra names that are junk or secrets in a plain folder, where nothing says which
# files were meant to be shared.  Git answers that question itself.
_FOLDER_JUNK_DIRECTORIES: Final[frozenset[str]] = frozenset({"venv", ".gradle", ".idea", ".vs"})
_FOLDER_ROOT_JUNK: Final[frozenset[str]] = frozenset({"target"})
_FOLDER_SECRET_NAMES: Final[frozenset[str]] = frozenset(
    {
        ".envrc",
        ".git-credentials",
        ".netrc",
        ".pypirc",
        "credentials.json",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_rsa",
    }
)
_ENV_TEMPLATE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {"dist", "default", "defaults", "example", "sample", "template"}
)
_LEFT_OUT_NOISE: Final[frozenset[str]] = (
    IGNORED_DIRECTORY_NAMES
    | TOOL_STATE_NAMES
    | _FOLDER_JUNK_DIRECTORIES
    | _FOLDER_ROOT_JUNK
    | {".DS_Store", "Thumbs.db"}
)

_GIT_TIMEOUT_SECONDS: Final[float] = 60.0
_LINK_TARGET_LIMIT: Final[int] = 4096
_MAX_LINK_HOPS: Final[int] = 40


@dataclass(frozen=True)
class SourceEntry:
    """One file or symlink that belongs to the project."""

    path: str
    link_target: str | None = None
    # The commit stores LF but this checkout holds CRLF, so a clone elsewhere gets LF.
    normalize_eol: bool = False
    private: bool = False
    executable: bool = False

    @property
    def is_symlink(self) -> bool:
        return self.link_target is not None


@dataclass(frozen=True)
class SourceSelection:
    """The project's files, and what this selection could not include."""

    mode: str
    entries: tuple[SourceEntry, ...]
    # Why git did not decide, when it did not.
    reason: str | None = None
    submodules: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    skipped: int = 0

    @property
    def copied(self) -> tuple[SourceEntry, ...]:
        return tuple(entry for entry in self.entries if not entry.private)

    @property
    def private(self) -> tuple[str, ...]:
        return tuple(entry.path for entry in self.entries if entry.private)

    @property
    def links(self) -> dict[str, str]:
        return {
            entry.path: entry.link_target
            for entry in self.entries
            if entry.link_target is not None and not entry.private
        }

    def notes(self) -> tuple[str, ...]:
        """Plain statements about how the source was chosen, for the evidence."""

        notes: list[str] = []
        if self.mode == "folder":
            notes.append(
                "Files were taken from the folder, not from git"
                + (f" ({self.reason})" if self.reason else "")
                + ", so a file that was never committed cannot be detected."
            )
        if self.private:
            notes.append("Private files were not copied: " + _listing(self.private) + ".")
        if self.submodules:
            notes.append(
                "Git submodules were not copied; a plain clone does not fetch them: "
                + _listing(self.submodules)
                + "."
            )
        if self.deleted:
            notes.append(
                "Files tracked by git but missing from this checkout were not copied: "
                + _listing(self.deleted)
                + "."
            )
        return tuple(notes)


def _listing(names: tuple[str, ...], limit: int = 5) -> str:
    shown = ", ".join(names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


# --- workspaces created by this process ------------------------------------------------

# Workspace path -> its symlinks.  A workspace is already a selection, so every file in
# it counts, including a committed ``dist/``.  Links are remembered here because on
# Windows they are materialized as copies.
_SNAPSHOTS: dict[str, dict[str, str]] = {}


def register_snapshot(root: Path, links: dict[str, str]) -> None:
    _SNAPSHOTS[str(root)] = dict(links)


def forget_snapshot(root: Path) -> None:
    _SNAPSHOTS.pop(str(root), None)


# --- symlinks --------------------------------------------------------------------------


def resolve_link(path: str, links: dict[str, str]) -> str | None:
    """Follow ``path`` through the project's own links without touching the disk.

    Returns the final project-relative path (``"."`` for the root), or ``None`` when
    the link is absolute, leaves the project or loops.
    """

    pending = list(PurePosixPath(path).parts)
    resolved: list[str] = []
    hops = 0
    while pending:
        part = pending.pop(0)
        if part in {"", "."}:
            continue
        if part == "..":
            if not resolved:
                return None
            resolved.pop()
            continue
        resolved.append(part)
        target = links.get("/".join(resolved))
        if target is None:
            continue
        hops += 1
        if hops > _MAX_LINK_HOPS or _is_absolute(target):
            return None
        resolved.pop()
        pending = list(PurePosixPath(target).parts) + pending
    return "/".join(resolved) or "."


def _is_absolute(target: str) -> bool:
    return target.startswith(("/", "\\")) or (len(target) > 1 and target[1] == ":")


def _read_link(path: Path) -> str:
    target = os.readlink(path)
    if os.name == "nt":
        target = target.removeprefix("\\\\?\\").replace("\\", "/")
    return target


# --- reading files ---------------------------------------------------------------------


def lf_chunks(stream: IO[bytes], normalize: bool, size: int = 1024 * 1024) -> Iterator[bytes]:
    """Yield file content, turning CRLF into LF when ``normalize`` is set."""

    held = b""
    while True:
        chunk = stream.read(size)
        if not chunk:
            break
        if not normalize:
            yield chunk
            continue
        chunk = held + chunk
        held = b"\r" if chunk.endswith(b"\r") else b""
        yield (chunk[:-1] if held else chunk).replace(b"\r\n", b"\n")
    if held:
        yield held


# --- private files ---------------------------------------------------------------------


def _is_env_file(name: str) -> bool:
    lowered = name.lower()
    if lowered == ".env":
        return True
    return lowered.startswith(".env.") and lowered.rsplit(".", 1)[-1] not in _ENV_TEMPLATE_SUFFIXES


def _private_in_git(path: str) -> bool:
    return PurePosixPath(path).name.lower() == ".env"


def _private_in_folder(path: str) -> bool:
    name = PurePosixPath(path).name
    return _is_env_file(name) or name.lower() in _FOLDER_SECRET_NAMES


# --- git -------------------------------------------------------------------------------


def find_tool(name: str) -> str | None:
    """Find a program on ``PATH``, never in the current directory.

    Windows normally looks in the current directory first, and this tool is meant to
    be run inside folders it does not trust.
    """

    filename = name + ".exe" if os.name == "nt" and not name.lower().endswith(".exe") else name
    for directory in os.environ.get("PATH", os.defpath).split(os.pathsep):
        directory = directory.strip('"')
        if not directory or not os.path.isabs(directory):
            continue
        candidate = os.path.join(directory, filename)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _in_git_worktree(root: Path) -> bool:
    return any((parent / ".git").exists() for parent in (root, *root.parents))


class _GitUnavailable(RuntimeError):
    """Git cannot say which files belong to the project."""


def _git(root: Path, *arguments: str) -> bytes:
    executable = find_tool("git")
    if executable is None:
        raise _GitUnavailable("git is not installed")
    # GIT_* variables inherited from a hook would point git at another repository.
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    try:
        completed = subprocess.run(
            # A repository's own config may name a program as core.fsmonitor; git would
            # run it while listing files.  The command line overrides that setting.
            [executable, "-c", "core.fsmonitor=false", "-C", str(root), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise _GitUnavailable(f"git could not be run: {type(error).__name__}") from error
    if completed.returncode != 0:
        message = completed.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise _GitUnavailable("git refused: " + (message[0][:160] if message else "unknown error"))
    return completed.stdout


def _git_names(output: bytes) -> list[str]:
    try:
        return [name.decode("utf-8") for name in output.split(b"\0") if name]
    except UnicodeDecodeError as error:
        raise ValueError("a file name in this repository is not valid UTF-8") from error


def _autocrlf(root: Path) -> bool:
    try:
        value = _git(root, "config", "--get", "core.autocrlf")
    except _GitUnavailable:
        return False
    return value.strip().lower() in {b"true", b"input", b"1", b"yes", b"on"}


def _git_selection(root: Path) -> SourceSelection:
    # "<mode> <object> <stage>\ti/<eol> w/<eol> attr/<attributes>\t<path>"
    records = _git_names(_git(root, "ls-files", "-z", "--stage", "--eol"))
    if not records:
        raise _GitUnavailable("nothing in this folder is tracked by git yet")
    entries: dict[str, SourceEntry] = {}
    submodules: list[str] = []
    deleted: list[str] = []
    linked_parents: dict[PurePosixPath, bool] = {}
    autocrlf: bool | None = None

    def under_link(path: PurePosixPath) -> bool:
        if path == PurePosixPath("."):
            return False
        if path not in linked_parents:
            linked_parents[path] = under_link(path.parent) or _is_link(root / path)
        return linked_parents[path]

    for record in records:
        stage, eol, path = record.split("\t", 2)
        mode = stage.split(" ", 1)[0]
        if path in entries:
            continue
        if mode == "160000":
            submodules.append(path)
            continue
        pure = PurePosixPath(path)
        location = root / pure
        try:
            status = location.lstat()
        except OSError:
            status = None
        if status is None or under_link(pure.parent):
            deleted.append(path)
            continue
        private = _private_in_git(path)
        if stat.S_ISLNK(status.st_mode):
            entries[path] = SourceEntry(path, link_target=_read_link(location), private=private)
            continue
        if not stat.S_ISREG(status.st_mode):
            deleted.append(path)
            continue
        if mode == "120000" and status.st_size <= _LINK_TARGET_LIMIT:
            # Git for Windows may store a symlink as a small file holding its target.
            target = location.read_bytes().decode("utf-8", errors="replace").strip()
            entries[path] = SourceEntry(path, link_target=target, private=private)
            continue
        normalize = False
        index_eol, worktree_eol, *attributes = eol.split()
        if index_eol == "i/lf" and worktree_eol == "w/crlf" and "eol=crlf" not in attributes:
            if attributes and attributes[0].startswith("attr/text"):
                normalize = True
            else:
                autocrlf = _autocrlf(root) if autocrlf is None else autocrlf
                normalize = autocrlf
        entries[path] = SourceEntry(
            path,
            normalize_eol=normalize,
            private=private,
            # Windows has no executable bit, so there only the commit knows.
            executable=mode == "100755" if os.name == "nt" else bool(status.st_mode & 0o100),
        )
    return SourceSelection(
        mode="git",
        entries=tuple(entries[path] for path in sorted(entries)),
        submodules=tuple(submodules),
        deleted=tuple(deleted),
    )


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def files_left_out(root: Path) -> tuple[str, ...]:
    """Files present here that git does not track, without the usual build output.

    These are the files that make a project work on one computer only.  A wholly
    untracked directory is reported once, with a trailing slash.
    """

    if str(root) in _SNAPSHOTS or not _in_git_worktree(root):
        return ()
    try:
        names = _git_names(
            _git(root, "ls-files", "-z", "--others", "--directory", "--no-empty-directory")
        )
    except (_GitUnavailable, ValueError):
        return ()
    return tuple(
        sorted(
            name
            for name in names
            if not _LEFT_OUT_NOISE.intersection(PurePosixPath(name).parts)
            and not name.endswith((".pyc", ".egg-info/"))
        )
    )


# --- plain folders and snapshots -------------------------------------------------------


def _walk(
    root: Path, *, everything: bool, skip: frozenset[str] = frozenset()
) -> tuple[list[SourceEntry], int]:
    entries: list[SourceEntry] = []
    skipped = 0
    pending = [root]
    while pending:
        directory = pending.pop()
        at_root = directory == root
        with os.scandir(directory) as found:
            for item in found:
                path = Path(item.path).relative_to(root).as_posix()
                if path in skip:
                    continue
                if item.is_symlink():
                    entries.append(SourceEntry(path, link_target=_read_link(Path(item.path))))
                elif item.is_junction():
                    skipped += 1
                elif item.is_dir(follow_symlinks=False):
                    if everything or not _is_junk_directory(item.name, at_root=at_root):
                        pending.append(Path(item.path))
                elif item.is_file(follow_symlinks=False):
                    private = not everything and _private_in_folder(path)
                    executable = os.name != "nt" and bool(item.stat().st_mode & 0o100)
                    entries.append(SourceEntry(path, private=private, executable=executable))
                else:
                    # Sockets, devices and pipes are ignored without opening them.
                    skipped += 1
    entries.sort(key=lambda entry: entry.path)
    return entries, skipped


def _is_junk_directory(name: str, *, at_root: bool) -> bool:
    if at_root and (name in TOOL_STATE_NAMES or name in _FOLDER_ROOT_JUNK):
        return True
    if name in _FOLDER_JUNK_DIRECTORIES:
        return True
    return name in IGNORED_DIRECTORY_NAMES and (at_root or name not in ROOT_ONLY_IGNORED_NAMES)


def select_source(root: Path) -> SourceSelection:
    """Choose the project's files.  ``root`` must already be resolved."""

    links = _SNAPSHOTS.get(str(root))
    if links is not None:
        entries, skipped = _walk(root, everything=True, skip=frozenset(links))
        entries += [SourceEntry(path, link_target=target) for path, target in links.items()]
        entries.sort(key=lambda entry: entry.path)
        return SourceSelection("snapshot", tuple(entries), skipped=skipped)

    reason = None
    if _in_git_worktree(root):
        try:
            return _git_selection(root)
        except _GitUnavailable as error:
            reason = str(error)
    entries, skipped = _walk(root, everything=False)
    return SourceSelection("folder", tuple(entries), reason=reason, skipped=skipped)


__all__ = [
    "IGNORED_DIRECTORY_NAMES",
    "ROOT_ONLY_IGNORED_NAMES",
    "SourceEntry",
    "SourceSelection",
    "TOOL_STATE_NAMES",
    "files_left_out",
    "find_tool",
    "forget_snapshot",
    "lf_chunks",
    "register_snapshot",
    "resolve_link",
    "select_source",
]
