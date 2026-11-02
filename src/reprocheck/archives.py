"""Bounded archive inspection without extraction or recursive decompression.

Archive members are explanations, never a replacement for outer-file byte hashes.
All compressed bytes and decompressed bytes remain in bounded memory and are discarded.
"""

from __future__ import annotations

import bz2
import gzip
import io
import lzma
import stat
import tarfile
import time
import zipfile
from hashlib import sha256
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from .models import JSONValue
from .verification.redaction import bounded_redact

MAX_ARCHIVE_INPUT = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 1000
MAX_ARCHIVE_SECONDS = 5.0
ARCHIVE_SUFFIXES = (".zip", ".whl", ".jar", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")


class ArchiveError(ValueError):
    """An archive cannot be completely inspected under the safety policy."""


def _name(value: str) -> str:
    name = value.rstrip("/")
    relative = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or ":" in name
        or relative.is_absolute()
        or PureWindowsPath(name).drive
        or any(part == ".." for part in relative.parts)
    ):
        raise ArchiveError("unsafe archive member path")
    # Common tar writers prefix safe member names with './'.
    return relative.as_posix()


def inspect_archive(data: bytes, name: str) -> dict[str, JSONValue]:
    """Inspect ZIP/wheel/JAR and TAR formats, returning explicit incomplete states."""
    entries: dict[str, JSONValue] = {}
    container: dict[str, JSONValue] = {}
    started = time.monotonic()
    used = 0

    def check() -> None:
        if time.monotonic() - started > MAX_ARCHIVE_SECONDS:
            raise ArchiveError("archive inspection time limit exceeded")
        if len(entries) >= MAX_ARCHIVE_ENTRIES:
            raise ArchiveError("archive entry limit exceeded")

    def add(member: str, kind: str, content: bytes, metadata: JSONValue) -> None:
        nonlocal used
        check()
        path = _name(member)
        if path in entries:
            raise ArchiveError("duplicate archive member path")
        used += len(content)
        if used > MAX_ARCHIVE_BYTES:
            raise ArchiveError("archive decompression byte limit exceeded")
        entry: dict[str, JSONValue] = {
            "kind": kind,
            "size_bytes": len(content),
            "sha256": sha256(content).hexdigest() if kind == "file" else None,
            "metadata": metadata,
        }
        if kind == "file" and len(content) <= 4096:
            try:
                text = content.decode("utf-8")
                if "\x00" not in text:
                    entry["text"] = text
            except UnicodeError:
                pass
        entries[path] = entry

    try:
        if len(data) > MAX_ARCHIVE_INPUT:
            raise ArchiveError("archive input exceeds 8 MiB limit")
        if name.lower().endswith((".zip", ".whl", ".jar")):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if len(archive.infolist()) > MAX_ARCHIVE_ENTRIES:
                    raise ArchiveError("archive entry limit exceeded")
                for member in archive.infolist():
                    check()
                    mode = member.external_attr >> 16
                    if stat.S_ISLNK(mode) or (
                        stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))
                    ):
                        raise ArchiveError("archive contains a link or special entry")
                    _name(member.filename)
                    if member.flag_bits & 1:
                        raise ArchiveError("encrypted archive member is unsupported")
                    if member.file_size + used > MAX_ARCHIVE_BYTES:
                        raise ArchiveError("archive decompression byte limit exceeded")
                    if member.file_size > max(1024 * 1024, member.compress_size * 100):
                        raise ArchiveError("archive compression ratio exceeds policy")
                    with archive.open(member) as stream:
                        content = stream.read(MAX_ARCHIVE_BYTES - used + 1)
                    add(
                        member.filename,
                        "directory" if member.is_dir() else "file",
                        content,
                        {
                            "timestamp": list(member.date_time),
                            "mode": mode,
                            "compression": member.compress_type,
                        },
                    )
        else:
            decompressor: Any = None
            lower = name.lower()
            if lower.endswith((".gz", ".tgz")):
                if len(data) >= 10 and data[:2] == bytes((0x1F, 0x8B)):
                    container["gzip_mtime"] = int.from_bytes(data[4:8], "little")
                decompressor = gzip.GzipFile(fileobj=io.BytesIO(data))
            elif lower.endswith(".bz2"):
                decompressor = bz2.BZ2File(io.BytesIO(data))
            elif lower.endswith(".xz"):
                # Bound LZMA's dictionary allocation as well as its output.
                decoder = lzma.LZMADecompressor(memlimit=32 * 1024 * 1024)
                data = decoder.decompress(data, max_length=MAX_ARCHIVE_BYTES + 1)
                if not decoder.eof:
                    raise ArchiveError("LZMA stream exceeds limits or is incomplete")
            if decompressor is not None:
                with decompressor:
                    data = decompressor.read(MAX_ARCHIVE_BYTES + 1)
            if len(data) > MAX_ARCHIVE_BYTES:
                raise ArchiveError("archive decompression byte limit exceeded")
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar_archive:
                for tar_member in tar_archive:
                    check()
                    _name(tar_member.name)
                    if not (tar_member.isfile() or tar_member.isdir()):
                        raise ArchiveError("archive contains a link or special entry")
                    if tar_member.size + used > MAX_ARCHIVE_BYTES:
                        raise ArchiveError("archive decompression byte limit exceeded")
                    tar_stream = (
                        tar_archive.extractfile(tar_member) if tar_member.isfile() else None
                    )
                    if tar_stream is None:
                        content = b""
                    else:
                        with tar_stream:
                            content = tar_stream.read(MAX_ARCHIVE_BYTES - used + 1)
                    add(
                        tar_member.name,
                        "file" if tar_member.isfile() else "directory",
                        content,
                        {
                            "timestamp": tar_member.mtime,
                            "mode": tar_member.mode,
                        },
                    )
        return {
            "complete": True,
            "entries": entries,
            "container": container,
            "policy": "no extraction; no nested archives",
        }
    except (
        OSError,
        ValueError,
        EOFError,
        RuntimeError,
        tarfile.TarError,
        zipfile.BadZipFile,
        lzma.LZMAError,
    ) as error:
        return {
            "complete": False,
            "entries": {},
            "reason": bounded_redact(str(error), max_chars=500),
        }


def compare_archives(
    first: dict[str, JSONValue], second: dict[str, JSONValue]
) -> dict[str, JSONValue]:
    if not first.get("complete") or not second.get("complete"):
        return {
            "complete": False,
            "reason": "archive inspection unavailable or incomplete",
            "before_reason": first.get("reason"),
            "after_reason": second.get("reason"),
        }
    before, after = first.get("entries"), second.get("entries")
    assert isinstance(before, dict) and isinstance(after, dict)
    changes: list[JSONValue] = []
    count = 0
    counts = {
        "added": 0,
        "removed": 0,
        "content_changed": 0,
        "metadata_only": 0,
        "timestamp_only": 0,
        "mode_changed": 0,
    }
    for path in sorted(before.keys() | after.keys()):
        left, right = before.get(path), after.get(path)
        if left == right:
            continue
        count += 1
        change: dict[str, JSONValue] = {
            "path": path,
            "kind": "added" if left is None else "removed" if right is None else "changed",
        }
        if left is None:
            counts["added"] += 1
        elif right is None:
            counts["removed"] += 1
        if isinstance(left, dict) and isinstance(right, dict):
            content_changed = (left.get("sha256"), left.get("kind")) != (
                right.get("sha256"),
                right.get("kind"),
            )
            metadata_changed = left.get("metadata") != right.get("metadata")
            change["content_changed"] = content_changed
            change["metadata_changed"] = metadata_changed
            change["before_sha256"], change["after_sha256"] = (
                left.get("sha256"),
                right.get("sha256"),
            )
            left_meta, right_meta = left.get("metadata"), right.get("metadata")
            if content_changed:
                counts["content_changed"] += 1
            elif metadata_changed:
                counts["metadata_only"] += 1
                if isinstance(left_meta, dict) and isinstance(right_meta, dict):
                    others = {k for k in left_meta.keys() | right_meta.keys() if k != "timestamp"}
                    if left_meta.get("timestamp") != right_meta.get("timestamp") and all(
                        left_meta.get(k) == right_meta.get(k) for k in others
                    ):
                        counts["timestamp_only"] += 1
            if isinstance(left_meta, dict) and isinstance(right_meta, dict):
                if left_meta.get("mode") != right_meta.get("mode"):
                    counts["mode_changed"] += 1
            if len(changes) < 50:
                from .comparisons import explain_text

                if isinstance(left.get("text"), str) and isinstance(right.get("text"), str):
                    change.update(explain_text(str(left["text"]), str(right["text"]), path))
        if len(changes) < 50:
            changes.append(change)
    shared_before = [path for path in before if path in after]
    shared_after = [path for path in after if path in before]
    order_changed = shared_before != shared_after
    left_container, right_container = first.get("container"), second.get("container")
    container_changed = (left_container or {}) != (right_container or {})
    summary: dict[str, JSONValue] = {
        "entries_before": len(before),
        "entries_after": len(after),
        **counts,
        "order_changed": order_changed,
        "container_changed": container_changed,
    }
    inferred: list[JSONValue] = []
    nothing_else = (
        counts["content_changed"] == 0 and counts["added"] == 0 and counts["removed"] == 0
    )
    if counts["timestamp_only"] and nothing_else and counts["timestamp_only"] == count:
        inferred.append(
            {
                "rule": "timestamp-only",
                "text": (
                    "Only entry timestamps differ; build backends often stamp entries with the "
                    "build time unless SOURCE_DATE_EPOCH (or the backend's equivalent) is set."
                ),
            }
        )
    if order_changed and nothing_else and counts["metadata_only"] == 0:
        inferred.append(
            {
                "rule": "entry-order",
                "text": "Entries are stored in a different order; file ordering is not stable.",
            }
        )
    if container_changed and count == 0:
        inferred.append(
            {
                "rule": "container-header",
                "text": (
                    "Only the gzip header differs (its timestamp); the tar entries are identical."
                ),
            }
        )
    return {
        "complete": True,
        "entry_changes": changes,
        "summary": summary,
        "inferred": inferred,
        "total_changes": count,
        "truncated": count > len(changes),
        "note": "Outer archive bytes determine equality; metadata changes are explanatory.",
    }
