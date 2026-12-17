"""The results of the last checks, kept on this computer for ``log`` and ``fix``."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

_KEPT: Final[int] = 30


def state_folder() -> Path:
    """Where this tool keeps its own files, following the habits of each system."""

    chosen = os.environ.get("WORKSTHERE_HOME")
    if chosen:
        return Path(chosen)
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "worksthere"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "worksthere"
    return Path(os.environ.get("XDG_STATE_HOME") or home / ".local" / "state") / "worksthere"


def cache_folder() -> Path:
    """Downloads kept between runs on this computer without a container."""

    return state_folder() / "cache"


def project_key(argument: str) -> str:
    """A folder name for everything known about one target."""

    path = Path(argument).expanduser()
    if path.exists():
        path = path.resolve()
        name, text = path.name, str(path)
    else:
        name, text = argument.rstrip("/").rsplit("/", 1)[-1], argument.rstrip("/")
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:40] or "project"
    return f"{name}-{hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:10]}"


@dataclass(frozen=True)
class Saved:
    """One stored result."""

    folder: Path

    @property
    def log(self) -> str:
        return (self.folder / "log.txt").read_text(encoding="utf-8")

    @property
    def data(self) -> dict[str, Any]:
        value = json.loads((self.folder / "result.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}


def _checks() -> Path:
    return state_folder() / "checks"


def _newest_first() -> list[Path]:
    try:
        found = [path for path in _checks().iterdir() if (path / "log.txt").is_file()]
        return sorted(found, key=lambda path: (path / "log.txt").stat().st_mtime, reverse=True)
    except OSError:
        return []


def save(argument: str, data: dict[str, Any], log: str, root: Path | None = None) -> None:
    """Keep a result.  A full disk or a missing permission must not spoil the check."""

    with contextlib.suppress(OSError):
        folder = _checks() / project_key(argument)
        # A log can show private output, so only this person may read it.
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = {"root": str(root) if root is not None else "", **data}
        (folder / "result.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        (folder / "log.txt").write_text(log, encoding="utf-8", errors="replace")
        for old in _newest_first()[_KEPT:]:
            shutil.rmtree(old, ignore_errors=True)


def load(argument: str | None = None) -> Saved | None:
    """The stored result of a target; without one, of this folder or the newest."""

    if argument is not None:
        folder = _checks() / project_key(argument)
        return Saved(folder) if (folder / "log.txt").is_file() else None
    here = Path.cwd().resolve()
    for path in (here, *here.parents):
        saved = load(str(path))
        if saved is not None:
            return saved
    newest = _newest_first()
    return Saved(newest[0]) if newest else None


__all__ = ["Saved", "cache_folder", "load", "project_key", "save", "state_folder"]
