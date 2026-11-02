"""Atomic local evidence writes in a reserved, source-excluded directory."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def validate_output_paths(
    repository: Path, *outputs: str | None, artifacts: tuple[str, ...] = ()
) -> None:
    """Reject generated files in captured inputs and redirected destinations."""
    root = repository.expanduser().resolve(strict=True)
    resolved: list[Path] = []
    for output in outputs:
        if output is None:
            continue
        path = Path(output).expanduser().absolute()
        for component in (path, *path.parents):
            if component.is_symlink() or component.is_junction():
                raise ValueError("output paths cannot contain symlinks or junctions")
        path = path.resolve(strict=False)
        if path in resolved:
            raise ValueError("report and receipt outputs must use distinct files")
        resolved.append(path)
        if path == root or root in path.parents:
            relative = path.relative_to(root)
            if not relative.parts or relative.parts[0] != ".reprocheck":
                raise ValueError(
                    "output inside source must be under .reprocheck; choose an external destination"
                )
            if len(relative.parts) == 1:
                raise ValueError("output must name a file under .reprocheck")
            for artifact in artifacts:
                selected = root.joinpath(*artifact.replace("\\", "/").split("/"))
                if path == selected or selected in path.parents or path in selected.parents:
                    raise ValueError("output destination overlaps a selected artifact")


def atomic_write(path: Path, value: str) -> None:
    path = path.expanduser().absolute()
    for component in (path, *path.parents):
        if component.is_symlink() or component.is_junction():
            raise ValueError("evidence output cannot contain a symlink or junction")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".reprocheck-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException as error:
        try:
            Path(temporary).unlink(missing_ok=True)
        except OSError as cleanup_error:
            error.add_note(f"Temporary output cleanup failed: {cleanup_error}")
        raise


def evidence_directory(repository: Path) -> Path:
    directory = repository.resolve() / ".reprocheck"
    if directory.is_symlink() or directory.is_junction():
        raise ValueError(".reprocheck must be a regular directory, not a symlink")
    directory.mkdir(exist_ok=True)
    return directory


def evidence_path(repository: Path, *parts: str) -> Path:
    """Resolve tool-owned storage without following redirected directories."""
    root = evidence_directory(repository)
    path = root
    for part in parts:
        if not part or Path(part).name != part or part in {".", ".."}:
            raise ValueError("invalid evidence path component")
        path = path / part
        if path.is_symlink() or path.is_junction():
            raise ValueError("tool-owned evidence paths cannot be redirected")
    path.resolve(strict=False).relative_to(root.resolve())
    return path
