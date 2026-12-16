"""Small static-inspection helpers shared by profile modules.

Everything here reads bounded files from the repository and never executes them.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from ..planner import ProfileError, _regular_file

READ_LIMIT = 1024 * 1024
CACHE_DIR = "/workspace/.worksthere-cache"
# Workspace-relative twin of CACHE_DIR, for tools that take a relative path.
RELATIVE_CACHE_DIR = ".worksthere-cache"


def has_file(root: Path, relative: str) -> bool:
    """Whether ``relative`` is a regular, non-symlink file inside ``root``."""

    try:
        return _regular_file(root, relative) is not None
    except ProfileError:
        return False


def read_text(root: Path, relative: str, *, limit: int = READ_LIMIT) -> str | None:
    """Read a bounded UTF-8 file, or ``None`` when it is absent."""

    path = _regular_file(root, relative)
    if path is None:
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError as error:
        raise ProfileError(f"cannot read {relative} safely: {error}") from error
    if len(data) > limit:
        raise ProfileError(f"{relative} exceeds the bounded profile read size")
    try:
        return data.decode("utf-8")
    except UnicodeError as error:
        raise ProfileError(f"{relative} is not valid UTF-8: {error}") from error


def read_toml(root: Path, relative: str) -> dict[str, Any] | None:
    text = read_text(root, relative)
    if text is None:
        return None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ProfileError(f"cannot parse {relative}: {error}") from error


__all__ = ["CACHE_DIR", "READ_LIMIT", "RELATIVE_CACHE_DIR", "has_file", "read_text", "read_toml"]
