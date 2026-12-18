"""A project inside a ``.zip`` or ``.tar`` file, read without unpacking it to disk."""

from __future__ import annotations

import posixpath
import re
import stat
import tarfile
import time
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Final

from ..source import IGNORED_DIRECTORY_NAMES
from .tree import Entry, Tree

_MAX_TOTAL: Final[int] = 4 * 1024**3
_MAX_FILES: Final[int] = 200_000
_JUNK_FOLDERS: Final[frozenset[str]] = (
    IGNORED_DIRECTORY_NAMES - {"dist", "build", "coverage", "htmlcov"}
) | {"__MACOSX", "venv", ".gradle", ".idea", ".vs"}
_JUNK_FILES: Final[frozenset[str]] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
SUFFIXES: Final[tuple[str, ...]] = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")


class ArchiveError(ValueError):
    """The file cannot be read as an archive."""


def _safe(name: str) -> str | None:
    """A path inside the project, or ``None`` when it points anywhere else."""

    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"[A-Za-z]:", name) or "\0" in name:
        return None
    path = posixpath.normpath(name)
    return None if path in {".", ".."} or path.startswith("../") else path


class ArchiveTree(Tree):
    """The files of an archive, without junk and without a single outer folder."""

    kind = "zip"
    own = False

    def __init__(self, location: Path) -> None:
        self._read: dict[str, Callable[[], bytes]] = {}
        self._newest: date | None = None
        self._archive: zipfile.ZipFile | tarfile.TarFile
        found: dict[str, Entry] = {}
        try:
            if zipfile.is_zipfile(location):
                self._archive = zipfile.ZipFile(location)
                self._from_zip(self._archive, found)
            else:
                self._archive = tarfile.open(location, "r:*")
                self._from_tar(self._archive, found)
        except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as error:
            raise ArchiveError(f"{location.name} is damaged or is not an archive.") from error
        if sum(entry.size for entry in found.values()) > _MAX_TOTAL:
            raise ArchiveError(f"{location.name} unpacks to more than 4 GB.")
        found = {path: entry for path, entry in found.items() if not _is_junk(path)}
        prefix = _outer_folder(found)
        kept = {}
        for path, entry in found.items():
            short = path[len(prefix) :]
            kept[short] = Entry(short, entry.size, entry.executable, entry.link)
        self._prefix = prefix
        name = re.sub(r"\.(?:zip|tar|tgz)(?:\.\w+)?$", "", location.name, flags=re.IGNORECASE)
        super().__init__(name or "project", kept.values())

    def last_change(self) -> date | None:
        return self._newest

    def _seen(self, year: int, month: int, day: int) -> None:
        """Remember the newest date of a file; archives made by programs may have none."""

        try:
            found = date(year, month, day)
        except ValueError:
            return
        if date(2000, 1, 1) < found <= date.today():
            self._newest = max(found, self._newest or found)

    def _add(self, found: dict[str, Entry], entry: Entry, read: Callable[[], bytes]) -> None:
        if len(found) >= _MAX_FILES:
            raise ArchiveError(f"The archive holds more than {_MAX_FILES:,} files.")
        found[entry.path] = entry
        self._read[entry.path] = read

    def _from_zip(self, archive: zipfile.ZipFile, found: dict[str, Entry]) -> None:
        for info in archive.infolist():
            path = _safe(info.filename)
            if path is None or info.is_dir():
                continue
            if info.flag_bits & 0x1:
                raise ArchiveError("The archive is protected by a password.")
            mode = info.external_attr >> 16
            self._seen(*info.date_time[:3])

            def read(info: zipfile.ZipInfo = info) -> bytes:
                return archive.read(info)

            if stat.S_ISLNK(mode):
                link = read().decode("utf-8", "replace")
                self._add(found, Entry(path, link=link), read)
                continue
            made_on_unix = info.create_system == 3 and mode
            executable = bool(mode & 0o100) if made_on_unix else _is_script(archive, info)
            self._add(found, Entry(path, info.file_size, executable), read)

    def _from_tar(self, archive: tarfile.TarFile, found: dict[str, Entry]) -> None:
        for info in archive:
            path = _safe(info.name)
            if path is None:
                continue
            changed = time.gmtime(max(0, int(info.mtime)))
            self._seen(changed.tm_year, changed.tm_mon, changed.tm_mday)
            if info.issym():
                self._add(found, Entry(path, link=info.linkname), lambda: b"")
            elif info.isfile() or info.islnk():

                def read(info: tarfile.TarInfo = info) -> bytes:
                    stream = archive.extractfile(info)
                    return stream.read() if stream is not None else b""

                self._add(found, Entry(path, info.size, bool(info.mode & 0o100)), read)

    def read(self, path: str) -> bytes:
        try:
            return self._read[self._prefix + path]()
        except (tarfile.TarError, zipfile.BadZipFile, NotImplementedError) as error:
            raise OSError(f"{path} is damaged inside the archive") from error

    def close(self) -> None:
        self._archive.close()


def _is_script(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bool:
    if info.file_size > 1024 * 1024 or "." in posixpath.basename(info.filename).strip("."):
        name = posixpath.basename(info.filename)
        if not name.endswith((".sh", ".bash")):
            return False
    with archive.open(info) as stream:
        return stream.read(2) == b"#!"


def _is_junk(path: str) -> bool:
    """Files that programs and systems add, which nobody meant to share."""

    *folders, name = path.split("/")
    return bool(_JUNK_FOLDERS.intersection(folders)) or name in _JUNK_FILES


def _outer_folder(found: dict[str, Entry]) -> str:
    """The folder that wraps everything, as in archives made from one folder."""

    prefix = ""
    while True:
        tops = {path[len(prefix) :].split("/", 1)[0] for path in found}
        only = next(iter(tops)) if len(tops) == 1 else None
        if only is None or prefix + only in found:
            return prefix
        prefix += only + "/"


__all__ = ["SUFFIXES", "ArchiveError", "ArchiveTree"]
