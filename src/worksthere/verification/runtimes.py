"""The container image that serves the language version a project asks for.

:mod:`worksthere.versions` reads the project's version files; this module names the
slim image each request maps to for the two-build experiment.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import versions
from ..models import Ecosystem
from .planner import ProfileError
from .profiles._helpers import read_text


@dataclass(frozen=True)
class Runtime:
    """A runtime request, the image that serves it, and where it was found."""

    name: str
    image: str
    source: str
    # Set when the image cannot serve the request exactly.
    note: str | None = None
    # An exact patch release was pinned; the image has the newest patch instead.
    patch_pinned: bool = False
    version: str = ""

    def describe(self) -> str:
        return f"{self.name}, from {self.source}"


class _OnDisk:
    """Bounded reads of a project folder; an unreadable file counts as absent."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def text(self, name: str) -> str | None:
        try:
            return read_text(self.root, name)
        except ProfileError:
            return None


def _runtime(request: versions.Request | None, image: str) -> Runtime | None:
    if request is None:
        return None
    return Runtime(
        request.name,
        image.format(request.version),
        request.source,
        request.note,
        request.patch_pinned,
        request.version,
    )


def python_runtime(root: Path) -> Runtime | None:
    request = versions.python_version(_OnDisk(root))
    # uv publishes Python 3.15 on Debian trixie only.
    base = "trixie" if request is not None and request.version == "3.15" else "bookworm"
    return _runtime(request, f"ghcr.io/astral-sh/uv:python{{}}-{base}-slim")


def node_runtime(root: Path) -> Runtime | None:
    return _runtime(versions.node_version(_OnDisk(root)), "node:{}-slim")


def go_runtime(root: Path) -> Runtime | None:
    return _runtime(versions.go_version(_OnDisk(root)), "golang:{}-bookworm")


def rust_runtime(root: Path) -> Runtime | None:
    from .profiles.native import RUST_IMAGE

    # rustup installs a pinned toolchain inside the default image.
    return _runtime(versions.rust_version(_OnDisk(root)), RUST_IMAGE)


def maven_runtime(root: Path) -> Runtime | None:
    return _runtime(versions.maven_version(_OnDisk(root)), "maven:3.9-eclipse-temurin-{}")


def gradle_runtime(root: Path) -> Runtime | None:
    return _runtime(versions.gradle_version(_OnDisk(root)), "gradle:jdk{}")


def runtime_for(profile: str, ecosystem: Ecosystem, root: Path) -> Runtime | None:
    """The runtime the project asks for, or ``None`` to keep the profile's default."""

    if ecosystem is Ecosystem.PYTHON:
        return python_runtime(root)
    if ecosystem is Ecosystem.NODE:
        return node_runtime(root)
    if ecosystem is Ecosystem.GO:
        return go_runtime(root)
    if ecosystem is Ecosystem.RUST:
        return rust_runtime(root)
    if profile == "maven":
        return maven_runtime(root)
    if profile == "gradle":
        return gradle_runtime(root)
    return None


__all__ = [
    "Runtime",
    "go_runtime",
    "gradle_runtime",
    "maven_runtime",
    "node_runtime",
    "python_runtime",
    "runtime_for",
    "rust_runtime",
]
