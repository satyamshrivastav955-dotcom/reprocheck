"""Deterministic filesystem content fingerprints for WorksThere."""

from __future__ import annotations

import os
import stat
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Protocol

from .discovery import (
    _open_regular_file,
    adopt_descriptor,
    legacy_files,
    resolve_repository_root,
)
from .models import ContentFingerprint
from .source import lf_chunks, select_source

FILESYSTEM_FINGERPRINT_ALGORITHM = "filesystem-v3"
_LEGACY_ALGORITHMS = frozenset({"filesystem-v1", "filesystem-v2"})


class _Digest(Protocol):
    def update(self, data: bytes, /) -> None:
        """Add bytes to a digest."""


def _safe_file_path(root: Path, path: str) -> Path:
    """Resolve a discovered relative path while rejecting path escapes."""

    relative = PurePosixPath(path)
    if (
        not path
        or relative.is_absolute()
        or relative == PurePosixPath(".")
        or any(part in {"", ".", ".."} for part in relative.parts)
        or relative.as_posix() != path
    ):
        raise ValueError(f"invalid repository-relative path: {path!r}")

    candidate = root.joinpath(*relative.parts)
    try:
        resolved_candidate = candidate.resolve(strict=False)
        resolved_candidate.relative_to(root)
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError(f"path escapes repository root: {path!r}") from error
    return candidate


def _update_file_record(digest: _Digest, name: str, path: Path) -> None:
    """Add one path-and-bytes record using the filesystem-v1 framing."""

    path_bytes = name.encode("utf-8")
    file_descriptor = _open_regular_file(path)
    with adopt_descriptor(file_descriptor, "rb") as stream:
        file_status = os.fstat(stream.fileno())
        if not stat.S_ISREG(file_status.st_mode):
            raise OSError(f"repository entry is not a regular file: {path}")

        digest.update(len(path_bytes).to_bytes(8, "big"))
        digest.update(path_bytes)
        digest.update(file_status.st_size.to_bytes(8, "big"))

        bytes_read = 0
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            bytes_read += len(chunk)
            digest.update(chunk)
        if bytes_read != file_status.st_size:
            raise OSError(f"repository file changed while reading: {path}")


def _update_normalized_record(digest: _Digest, name: str, path: Path) -> None:
    """The same record for a file whose committed content uses LF line endings."""

    with adopt_descriptor(_open_regular_file(path), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError(f"repository entry is not a regular file: {path}")
        content = b"".join(lf_chunks(stream, True))
    path_bytes = name.encode("utf-8")
    digest.update(len(path_bytes).to_bytes(8, "big"))
    digest.update(path_bytes)
    digest.update(len(content).to_bytes(8, "big"))
    digest.update(content)


def _legacy_fingerprint(root: Path, algorithm: str) -> ContentFingerprint:
    digest = sha256()
    file_count = 0
    for repo_file in legacy_files(root, include_tool_state=algorithm == "filesystem-v1"):
        if repo_file.is_symlink:
            continue
        _update_file_record(digest, repo_file.path, _safe_file_path(root, repo_file.path))
        file_count += 1
    return ContentFingerprint(algorithm, digest.hexdigest(), file_count)


def fingerprint_repository(
    repository: Path, *, algorithm: str = FILESYSTEM_FINGERPRINT_ALGORITHM
) -> ContentFingerprint:
    """Return a deterministic SHA-256 fingerprint of the project's shared content.

    ``filesystem-v3`` covers exactly the files a workspace receives: the ones git
    tracks (or the folder without junk), never private files, with symlinks recorded
    as path and target.  ``filesystem-v1`` and ``-v2`` reproduce the selection of
    older receipts.  Every version sorts paths and hashes a file as a length-prefixed
    path, a length-prefixed byte count, and the bytes.  Each generated path is
    validated again before it is opened so a substitution cannot escape the root.
    """

    root = resolve_repository_root(repository)
    if algorithm in _LEGACY_ALGORITHMS:
        return _legacy_fingerprint(root, algorithm)
    if algorithm != FILESYSTEM_FINGERPRINT_ALGORITHM:
        raise ValueError(f"unsupported source fingerprint algorithm: {algorithm}")
    entries = select_source(root).copied
    digest = sha256()
    for entry in entries:
        if entry.link_target is not None:
            for text in ("symlink", entry.path, entry.link_target):
                data = text.encode("utf-8", errors="surrogateescape")
                digest.update(len(data).to_bytes(8, "big"))
                digest.update(data)
            continue
        record = _update_normalized_record if entry.normalize_eol else _update_file_record
        record(digest, entry.path, _safe_file_path(root, entry.path))
    return ContentFingerprint(algorithm, digest.hexdigest(), len(entries))


def filesystem_fingerprint(repository: Path) -> ContentFingerprint:
    """Alias for :func:`fingerprint_repository`."""

    return fingerprint_repository(repository)


def compute_content_fingerprint(repository: Path) -> ContentFingerprint:
    """Alias for :func:`fingerprint_repository`."""

    return fingerprint_repository(repository)


__all__ = [
    "FILESYSTEM_FINGERPRINT_ALGORITHM",
    "compute_content_fingerprint",
    "filesystem_fingerprint",
    "fingerprint_repository",
]
