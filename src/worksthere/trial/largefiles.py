"""Files that a project keeps in Git LFS.

Git itself stores only a few lines that name such a file.  Everybody who clones with
Git LFS gets the content, so a check without it would blame the project for nothing.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final

# More than this is left out, starting with the largest files.
MOST: Final[int] = 300 * 1024 * 1024
_BATCH: Final[int] = 100
_KIND: Final = "application/vnd.git-lfs+json"
_POINTER: Final = re.compile(
    rb"version https://git-lfs\.github\.com/spec/v1\r?\n(?:ext-[^\n]*\n)*"
    rb"oid sha256:([0-9a-f]{64})\r?\nsize (\d+)\r?\n"
)


def pointer(data: bytes) -> tuple[str, int] | None:
    """The checksum and the size of the real file, when ``data`` only stands for it."""

    match = _POINTER.match(data)
    return (match[1].decode("ascii"), int(match[2])) if match else None


def download(url: str, wanted: Mapping[str, int], folder: Path) -> dict[str, Path]:
    """Fetch files by checksum from the server of a repository; what fails is left out."""

    if not url.startswith("https://"):
        return {}
    chosen: list[tuple[str, int]] = []
    total = 0
    for name, size in sorted(wanted.items(), key=lambda item: (item[1], item[0])):
        total += size
        if total > MOST:
            break
        chosen.append((name, size))
    places: list[tuple[str, int, str, dict[str, str]]] = []
    for start in range(0, len(chosen), _BATCH):
        places += _places(url, chosen[start : start + _BATCH])
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        done = pool.map(lambda place: _fetch(place, folder), places)
    return {path.name: path for path in done if path is not None}


def _places(url: str, files: list[tuple[str, int]]) -> list[tuple[str, int, str, dict[str, str]]]:
    base = url.rstrip("/")
    address = f"{base if base.endswith('.git') else base + '.git'}/info/lfs/objects/batch"
    question = {
        "operation": "download",
        "transfers": ["basic"],
        "objects": [{"oid": name, "size": size} for name, size in files],
    }
    request = urllib.request.Request(
        address,
        json.dumps(question).encode("utf-8"),
        {"Accept": _KIND, "Content-Type": _KIND, "User-Agent": "worksthere"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            answer: Any = json.loads(reply.read(20_000_000))
        found = []
        for item in answer["objects"]:
            action = item.get("actions", {}).get("download")
            if action and str(action["href"]).startswith("https://"):
                found.append((item["oid"], item["size"], action["href"], action.get("header", {})))
        return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def _fetch(place: tuple[str, int, str, dict[str, str]], folder: Path) -> Path | None:
    name, size, address, headers = place
    if not re.fullmatch(r"[0-9a-f]{64}", name):
        return None
    target = folder / name
    request = urllib.request.Request(address, headers={"User-Agent": "worksthere", **headers})
    checksum, received = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(request, timeout=60) as reply, target.open("wb") as output:
            while chunk := reply.read(1 << 20):
                received += len(chunk)
                if received > size:
                    break
                checksum.update(chunk)
                output.write(chunk)
    except (OSError, ValueError):
        received = -1
    if received == size and checksum.hexdigest() == name:
        return target
    target.unlink(missing_ok=True)
    return None


__all__ = ["MOST", "download", "pointer"]
