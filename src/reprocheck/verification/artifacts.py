"""Safe, deterministic hashing of explicitly selected verification artifacts."""

from __future__ import annotations

import fnmatch
import os
import stat
import time
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath, PureWindowsPath

from ..discovery import adopt_descriptor
from ..models import JSONValue

ARTIFACT_FINGERPRINT_ALGORITHM = "artifacts-v2"
MAX_ARTIFACT_ENTRIES = 10000
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
MAX_ARTIFACT_SECONDS = 30.0


@dataclass
class _ArtifactBudget:
    entries: int = 0
    bytes_read: int = 0
    started: float = 0.0

    def check(self) -> None:
        if self.entries > MAX_ARTIFACT_ENTRIES:
            raise ArtifactError("selected artifacts exceed the 10000-entry limit")
        if self.bytes_read > MAX_ARTIFACT_BYTES:
            raise ArtifactError("selected artifacts exceed the 256 MiB read limit")
        if time.monotonic() - self.started > MAX_ARTIFACT_SECONDS:
            raise ArtifactError("selected artifacts exceed the 30-second collection limit")


class ArtifactError(ValueError):
    """Raised when an artifact selection is unsafe or cannot be inspected."""


@dataclass(frozen=True)
class ArtifactFile:
    """One regular file included in an artifact manifest."""

    path: str
    size_bytes: int
    sha256: str

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "path": self.path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ArtifactManifest:
    """A bounded, timestamp-free manifest for selected workspace output."""

    algorithm: str
    requested_paths: tuple[str, ...]
    files: tuple[ArtifactFile, ...]
    missing: tuple[str, ...]
    complete: bool
    digest: str | None
    directories: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, JSONValue]:
        return {
            "algorithm": self.algorithm,
            "requested_paths": list(self.requested_paths),
            "files": [item.to_dict() for item in self.files],
            "missing": list(self.missing),
            "complete": self.complete,
            "digest": self.digest,
            "directories": list(self.directories),
            "errors": list(self.errors),
            "comparison_policy": (
                "relative paths, directory membership, file sizes and SHA-256; "
                "no timestamps or permissions"
            ),
        }


def _relative_path(value: str) -> PurePosixPath:
    if not isinstance(value, str):
        raise ArtifactError("artifact path must be a string")
    normalized = value.replace("\\", "/")
    relative = PurePosixPath(normalized)
    windows = PureWindowsPath(value)
    if (
        not normalized
        or "\x00" in normalized
        or relative.is_absolute()
        or windows.is_absolute()
        or bool(windows.drive)
        or relative == PurePosixPath(".")
        or relative.as_posix() != normalized
        or any(part in {"", ".", ".."} for part in relative.parts)
        or any(":" in part for part in relative.parts)
    ):
        raise ArtifactError(f"artifact path must be workspace-relative: {value!r}")
    return relative


def normalize_artifact_paths(paths: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Validate and sort explicit artifact paths once before execution."""

    return tuple(sorted({_relative_path(value).as_posix() for value in paths}))


def _contained_path(root: Path, relative: PurePosixPath) -> Path:
    candidate = root.joinpath(*relative.parts)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise ArtifactError(f"artifact path is redirected: {relative.as_posix()!r}")
    try:
        candidate.resolve(strict=False).relative_to(root.resolve(strict=True))
    except (OSError, RuntimeError, ValueError) as error:
        raise ArtifactError(f"artifact path escapes workspace: {relative.as_posix()!r}") from error
    return candidate


def _file_digest(path: Path, budget: _ArtifactBudget) -> tuple[int, str]:
    digest = sha256()
    size = 0
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
    except OSError as error:
        raise ArtifactError(f"cannot open artifact safely: {path}") from error
    with adopt_descriptor(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ArtifactError("artifact changed to a non-regular file")
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            budget.bytes_read += len(chunk)
            budget.check()
            digest.update(chunk)
    return size, digest.hexdigest()


def _regular_files(
    root: Path,
    relative: PurePosixPath,
    budget: _ArtifactBudget,
    directories: set[str],
) -> tuple[PurePosixPath, ...]:
    candidate = _contained_path(root, relative)
    if candidate.is_symlink():
        raise ArtifactError(f"artifact path is a symlink: {relative.as_posix()!r}")
    if candidate.is_file():
        return (relative,)
    if not candidate.is_dir():
        raise ArtifactError(
            f"artifact path is not a regular file or directory: {relative.as_posix()!r}"
        )

    files: list[PurePosixPath] = []
    pending = [relative]
    while pending:
        directory = pending.pop()
        directories.add(directory.as_posix())
        with os.scandir(_contained_path(root, directory)) as entries:
            for entry in entries:
                budget.entries += 1
                budget.check()
                child = directory / entry.name
                if entry.is_symlink() or Path(entry.path).is_junction():
                    raise ArtifactError(f"artifact contains a symlink: {child.as_posix()!r}")
                if entry.is_dir(follow_symlinks=False):
                    pending.append(child)
                elif entry.is_file(follow_symlinks=False):
                    files.append(child)
                else:
                    raise ArtifactError(
                        f"artifact contains a non-regular entry: {child.as_posix()!r}"
                    )
    return tuple(files)


def _aggregate_digest(
    files: tuple[ArtifactFile, ...],
    directories: tuple[str, ...] = (),
    *,
    algorithm: str = "artifacts-v2",
) -> str:
    digest = sha256()
    if algorithm == "artifacts-v2":
        digest.update(b"artifacts-v2\x00")
        for directory in directories:
            value = directory.encode("utf-8")
            digest.update(b"D" + len(value).to_bytes(8, "big") + value)
    for item in files:
        path_bytes = item.path.encode("utf-8")
        digest.update(len(path_bytes).to_bytes(8, "big"))
        digest.update(path_bytes)
        digest.update(item.size_bytes.to_bytes(8, "big"))
        digest.update(bytes.fromhex(item.sha256))
    return digest.hexdigest()


_GLOB_CHARACTERS = frozenset("*?[")
# Directories that hold tool caches or VCS data, never deliverables.
_GLOB_PRUNED = frozenset({".reprocheck-cache", ".reprocheck-python", ".git", "node_modules"})
MAX_GLOB_MATCHES = 2000


def is_glob(value: str) -> bool:
    return any(character in _GLOB_CHARACTERS for character in value)


def _expand_glob(root: Path, pattern: str, budget: _ArtifactBudget) -> list[str]:
    """Expand a workspace-relative glob without following symlinks.

    ``*``/``?``/``[]`` match within one path segment and ``**`` matches any number of
    directories.  A matched symlink is an error, like any other selected symlink.
    """

    segments = PurePosixPath(pattern).parts
    matches: list[str] = []

    def walk(directory: PurePosixPath, remaining: tuple[str, ...]) -> None:
        if not remaining:
            return
        head, rest = remaining[0], remaining[1:]
        if head == "**":
            walk(directory, rest)  # zero directories
            for entry in _scan(directory):
                if entry.is_dir(follow_symlinks=False) and entry.name not in _GLOB_PRUNED:
                    walk(directory / entry.name, remaining)
            return
        for entry in _scan(directory):
            if not fnmatch.fnmatchcase(entry.name, head):
                continue
            child = directory / entry.name
            if entry.is_symlink() or Path(entry.path).is_junction():
                raise ArtifactError(f"artifact selection matches a symlink: {child.as_posix()!r}")
            if rest:
                if entry.is_dir(follow_symlinks=False) and entry.name not in _GLOB_PRUNED:
                    walk(child, rest)
            else:
                matches.append(child.as_posix())
                if len(matches) > MAX_GLOB_MATCHES:
                    raise ArtifactError(f"artifact glob {pattern!r} matches too many paths")

    def _scan(directory: PurePosixPath) -> list[os.DirEntry[str]]:
        target = root.joinpath(*directory.parts) if directory.parts else root
        try:
            with os.scandir(target) as entries:
                found = sorted(entries, key=lambda item: item.name)
        except (FileNotFoundError, NotADirectoryError):
            return []
        budget.entries += len(found)
        budget.check()
        return found

    walk(PurePosixPath(), segments)
    return sorted(set(matches))


def collect_artifacts(workspace: Path, paths: tuple[str, ...] | list[str]) -> ArtifactManifest:
    """Collect an explicit artifact selection without following symlinks."""

    normalized = normalize_artifact_paths(paths)
    if not normalized:
        return ArtifactManifest(ARTIFACT_FINGERPRINT_ALGORITHM, (), (), (), False, None)

    files_by_path: dict[str, Path] = {}
    directories: set[str] = set()
    missing: list[str] = []
    root = workspace.resolve(strict=True)
    budget = _ArtifactBudget(started=time.monotonic())
    expanded: list[str] = []
    for value in normalized:
        if is_glob(value):
            found = _expand_glob(root, value, budget)
            if found:
                expanded.extend(found)
            else:
                missing.append(value)
        else:
            expanded.append(value)
    for value in sorted(set(expanded)):
        relative = PurePosixPath(value)
        candidate = _contained_path(root, relative)
        if candidate.is_symlink():
            raise ArtifactError(f"artifact path is a symlink: {value!r}")
        if not candidate.exists():
            missing.append(value)
            continue
        budget.entries += 1
        budget.check()
        for file_relative in _regular_files(root, relative, budget, directories):
            files_by_path[file_relative.as_posix()] = _contained_path(root, file_relative)

    artifact_files: list[ArtifactFile] = []
    for value in sorted(files_by_path):
        budget.check()
        size, file_hash = _file_digest(files_by_path[value], budget)
        artifact_files.append(ArtifactFile(value, size, file_hash))
    collected = tuple(artifact_files)
    complete = not missing and bool(collected)
    return ArtifactManifest(
        algorithm=ARTIFACT_FINGERPRINT_ALGORITHM,
        requested_paths=normalized,
        files=collected,
        missing=tuple(missing),
        complete=complete,
        digest=_aggregate_digest(collected, tuple(sorted(directories))) if complete else None,
        directories=tuple(sorted(directories)),
    )


def empty_artifact_manifest(
    paths: tuple[str, ...] | list[str], *, error: str | None = None
) -> ArtifactManifest:
    """Return an incomplete manifest when a run never reached workspace observation."""

    normalized = normalize_artifact_paths(paths)
    return ArtifactManifest(
        ARTIFACT_FINGERPRINT_ALGORITHM,
        normalized,
        (),
        (),
        False,
        None,
        errors=(error,) if error else (),
    )


def artifacts_match(first: ArtifactManifest, second: ArtifactManifest) -> bool:
    """Return whether two complete, explicitly selected manifests match."""

    return (
        first.complete
        and second.complete
        and first.algorithm == second.algorithm
        and first.requested_paths == second.requested_paths
        and first.digest is not None
        and first.digest == second.digest
    )


__all__ = [
    "ARTIFACT_FINGERPRINT_ALGORITHM",
    "ArtifactError",
    "ArtifactFile",
    "ArtifactManifest",
    "artifacts_match",
    "collect_artifacts",
    "empty_artifact_manifest",
    "is_glob",
    "normalize_artifact_paths",
]
