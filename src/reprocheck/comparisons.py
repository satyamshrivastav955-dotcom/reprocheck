"""Bounded explanations of exact artifact differences; never normalize equality."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import stat
import time
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

from .models import JSONValue

if TYPE_CHECKING:
    from .verification.artifacts import ArtifactManifest


def bounded_redact(value: str, max_chars: int = 4000) -> str:
    """Redact lazily: importing the verification package at module load is circular."""

    from .verification.redaction import bounded_redact as redact

    return redact(value, max_chars=max_chars)


MAX_PREVIEW_BYTES = 64 * 1024
MAX_TOTAL_PREVIEW_BYTES = 256 * 1024
MAX_BINARY_BYTES = 4 * 1024 * 1024
MAX_BINARY_STRINGS = 5000
_PRINTABLE_RUN = re.compile(rb"[\x20-\x7e]{8,200}")


def capture_archive_artifacts(workspace: Path, manifest: ArtifactManifest) -> dict[str, JSONValue]:
    from .archives import ARCHIVE_SUFFIXES, MAX_ARCHIVE_INPUT, inspect_archive

    captured: dict[str, JSONValue] = {}
    used = 0
    started = time.monotonic()
    for item in manifest.files:
        if not item.path.lower().endswith(ARCHIVE_SUFFIXES):
            continue
        if len(captured) >= 20 or time.monotonic() - started > 30:
            break
        if item.size_bytes > MAX_ARCHIVE_INPUT or used + item.size_bytes > MAX_ARCHIVE_INPUT:
            captured[item.path] = {"complete": False, "reason": "archive capture byte limit"}
            continue
        candidate = workspace.joinpath(*Path(item.path).parts)
        try:
            candidate.resolve(strict=True).relative_to(workspace.resolve(strict=True))
            if any(
                path.is_symlink() or path.is_junction()
                for path in (candidate, *candidate.parents)
                if path != workspace
            ):
                continue
            descriptor = os.open(
                candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            )
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    continue
                value = stream.read(MAX_ARCHIVE_INPUT + 1)
            used += len(value)
            if hashlib.sha256(value).hexdigest() == item.sha256:
                captured[item.path] = inspect_archive(value, item.path)
        except (OSError, ValueError, RuntimeError):
            continue
    return captured


def capture_text_artifacts(workspace: Path, manifest: ArtifactManifest) -> dict[str, str]:
    """Capture only bounded UTF-8 files whose bytes still match the manifest."""
    previews: dict[str, str] = {}
    used = 0
    for item in manifest.files:
        if item.size_bytes > MAX_PREVIEW_BYTES or used + item.size_bytes > MAX_TOTAL_PREVIEW_BYTES:
            continue
        candidate = workspace.joinpath(*Path(item.path).parts)
        try:
            candidate.resolve(strict=True).relative_to(workspace.resolve(strict=True))
            if any(
                path.is_symlink() or path.is_junction()
                for path in (candidate, *candidate.parents)
                if path != workspace
            ):
                continue
            descriptor = os.open(
                candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            )
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    continue
                value = stream.read(MAX_PREVIEW_BYTES + 1)
        except (OSError, ValueError, RuntimeError):
            continue
        if hashlib.sha256(value).hexdigest() != item.sha256:
            continue
        used += len(value)
        try:
            text = value.decode("utf-8")
        except UnicodeError:
            continue
        if "\x00" not in text:
            previews[item.path] = text
    return previews


def capture_binary_strings(workspace: Path, manifest: ArtifactManifest) -> dict[str, list[str]]:
    """Printable strings of small binary files, to explain a hash difference.

    Text files and archives have their own explanations; this covers executables and
    other binaries, where the readable strings (timestamps, paths, identifiers) are the
    only human-checkable evidence.  Bounded, and kept only while the bytes still match
    the manifest.
    """

    from .archives import ARCHIVE_SUFFIXES

    captured: dict[str, list[str]] = {}
    used = 0
    for item in manifest.files:
        if (
            item.size_bytes > MAX_BINARY_BYTES
            or used + item.size_bytes > 4 * MAX_BINARY_BYTES
            or item.path.lower().endswith(ARCHIVE_SUFFIXES)
        ):
            continue
        candidate = workspace.joinpath(*Path(item.path).parts)
        try:
            candidate.resolve(strict=True).relative_to(workspace.resolve(strict=True))
            if any(
                path.is_symlink() or path.is_junction()
                for path in (candidate, *candidate.parents)
                if path != workspace
            ):
                continue
            descriptor = os.open(
                candidate, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            )
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    continue
                value = stream.read(MAX_BINARY_BYTES + 1)
        except (OSError, ValueError, RuntimeError):
            continue
        if len(value) > MAX_BINARY_BYTES or hashlib.sha256(value).hexdigest() != item.sha256:
            continue
        if b"\x00" not in value:
            try:
                value.decode("utf-8")
                continue  # plain text: the text diff explains it
            except UnicodeError:
                pass
        used += len(value)
        unique: dict[str, None] = {}
        for match in _PRINTABLE_RUN.finditer(value):
            unique.setdefault(match.group(0).decode("ascii"), None)
            if len(unique) >= MAX_BINARY_STRINGS:
                break
        captured[item.path] = list(unique)
    return captured


def _string_diff(left: list[str], right: list[str]) -> dict[str, JSONValue]:
    only_left = [text for text in left if text not in set(right)]
    only_right = [text for text in right if text not in set(left)]
    return {
        "only_in_run_a": [bounded_redact(text, max_chars=160) for text in only_left[:10]],
        "only_in_run_b": [bounded_redact(text, max_chars=160) for text in only_right[:10]],
        "differing_strings": len(only_left) + len(only_right),
        "policy": "printable strings of a binary, bounded and redacted; hashes decide equality",
    }


def _json_changes(first: object, second: object, path: str = "$", depth: int = 0) -> list[str]:
    if depth > 12:
        return [path + " (depth limit)"]
    if isinstance(first, dict) and isinstance(second, dict):
        changes: list[str] = []
        for key in sorted(first.keys() | second.keys(), key=str):
            child = f"{path}.{key}"
            if key not in first or key not in second:
                changes.append(child)
            else:
                changes.extend(_json_changes(first[key], second[key], child, depth + 1))
            if len(changes) >= 20:
                break
        return changes[:20]
    if isinstance(first, list) and isinstance(second, list):
        changes = []
        for index in range(max(len(first), len(second))):
            child = f"{path}[{index}]"
            changes.extend(
                [child]
                if index >= min(len(first), len(second))
                else _json_changes(first[index], second[index], child, depth + 1)
            )
            if len(changes) >= 20:
                break
        return changes[:20]
    if type(first) is type(second) and first == second:
        return []
    return [path]


def explain_text(left: str, right: str, path: str) -> dict[str, JSONValue]:
    left_lines, right_lines = left.splitlines(), right.splitlines()
    diff = ""
    if len(left_lines) <= 2000 and len(right_lines) <= 2000:
        diff = "\n".join(
            islice(
                difflib.unified_diff(
                    left_lines, right_lines, fromfile="Run A", tofile="Run B", n=2, lineterm=""
                ),
                60,
            )
        )
    item: dict[str, JSONValue] = {
        "text_diff": bounded_redact(diff, max_chars=4000),
        "preview_policy": "bounded redacted UTF-8; raw hashes determine equality",
    }
    if left != right and not diff:
        item["explanation_limit"] = (
            "Line endings, final newline, or preview limits hide the byte difference."
        )
    if path.lower().endswith(".json"):
        try:
            fields = _json_changes(json.loads(left), json.loads(right))
            item["changed_fields"] = [bounded_redact(field, max_chars=200) for field in fields]
            if any(
                "timestamp" in field.lower() or "generated_at" in field.lower() for field in fields
            ):
                item["hypothesis"] = "A changing time field may be embedded in the output."
        except (ValueError, RecursionError):
            item["explanation_limit"] = "Invalid or deeply nested JSON; text evidence shown."
    return item


def compare_artifact_details(
    first: ArtifactManifest,
    second: ArtifactManifest,
    first_text: dict[str, str],
    second_text: dict[str, str],
    first_archives: dict[str, JSONValue] | None = None,
    second_archives: dict[str, JSONValue] | None = None,
    first_strings: dict[str, list[str]] | None = None,
    second_strings: dict[str, list[str]] | None = None,
) -> list[JSONValue]:
    before = {item.path: item for item in first.files}
    after = {item.path: item for item in second.files}
    differences: list[JSONValue] = []
    for path in sorted(before.keys() | after.keys()):
        if path in before and path in after and before[path] == after[path]:
            continue
        item: dict[str, JSONValue] = {
            "path": path,
            "kind": "added"
            if path not in before
            else "removed"
            if path not in after
            else "changed",
            "before_sha256": before[path].sha256 if path in before else None,
            "after_sha256": after[path].sha256 if path in after else None,
            "before_size_bytes": before[path].size_bytes if path in before else None,
            "after_size_bytes": after[path].size_bytes if path in after else None,
        }
        if path in first_text and path in second_text:
            item.update(explain_text(first_text[path], second_text[path], path))
        else:
            item["preview_policy"] = "binary, oversized, missing, or unavailable text preview"
        if (
            first_strings is not None
            and second_strings is not None
            and path in first_strings
            and path in second_strings
        ):
            item["string_diff"] = _string_diff(first_strings[path], second_strings[path])
        left_archive = (first_archives or {}).get(path)
        right_archive = (second_archives or {}).get(path)
        if isinstance(left_archive, dict) and isinstance(right_archive, dict):
            from .archives import compare_archives

            item["archive_diff"] = compare_archives(left_archive, right_archive)
        differences.append(item)
        if len(differences) >= 50:
            break
    for path in sorted(set(first.directories) ^ set(second.directories)):
        if len(differences) >= 50:
            break
        differences.append(
            {
                "path": path,
                "entry_type": "directory",
                "kind": "removed" if path in first.directories else "added",
            }
        )
    return differences
