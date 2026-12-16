"""Which language version does this project ask for?

A clean room with the wrong runtime reports failures nobody else would see.  Each
function reads the project's own version files, never runs anything, and returns the
matching container image together with the file that decided it.

The version lists name image tags that were checked to exist on 2026-12-24.  A version
outside a list falls back to the nearest listed one and the plan says so.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ..models import Ecosystem
from .planner import ProfileError
from .profiles._helpers import read_text, read_toml

DEFAULT_PYTHON: Final[int] = 12
DEFAULT_NODE: Final[int] = 22
DEFAULT_GO: Final[int] = 27
DEFAULT_JAVA: Final[int] = 21
PYTHON_MINORS: Final[tuple[int, ...]] = (8, 9, 10, 11, 12, 13, 14, 15)
NODE_MAJORS: Final[tuple[int, ...]] = (16, 18, 20, 22, 23, 24, 25, 26)
GO_MINORS: Final[tuple[int, ...]] = (20, 21, 22, 23, 24, 25, 26, 27)
JAVA_MAJORS: Final[tuple[int, ...]] = (8, 11, 17, 21, 25)

_NODE_LTS_NAMES: Final[dict[str, int]] = {
    "gallium": 16,
    "hydrogen": 18,
    "iron": 20,
    "jod": 22,
    "krypton": 24,
}
# Oldest Gradle that can run on each JDK (docs.gradle.org compatibility matrix).
_GRADLE_FOR_JDK: Final[tuple[tuple[tuple[int, int], int], ...]] = (
    ((9, 1), 25),
    ((8, 5), 21),
    ((7, 3), 17),
    ((5, 0), 11),
)

Version = tuple[int, ...]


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


def _numbers(text: str) -> Version:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3])


def _nearest(wanted: Iterable[int], default: int) -> int | None:
    """The allowed version closest to the default, preferring the newer of two."""

    choices = sorted(wanted, key=lambda value: (abs(value - default), -value))
    return choices[0] if choices else None


def _available(version: int, known: tuple[int, ...]) -> int:
    """The version itself, else the next newer known one, else the newest."""

    return next((item for item in known if item >= version), known[-1])


def _text(root: Path, name: str) -> str | None:
    try:
        return read_text(root, name)
    except ProfileError:
        return None


def _first_line(root: Path, name: str) -> str | None:
    for line in (_text(root, name) or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            return line
    return None


def _tool_version(root: Path, *tools: str) -> str | None:
    """A version from asdf's ``.tool-versions``."""

    for line in (_text(root, ".tool-versions") or "").splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2 and parts[0] in tools:
            return parts[1]
    return None


def _first(candidates: Iterable[tuple[str, str | None]]) -> tuple[str, str] | None:
    return next(((name, value) for name, value in candidates if value), None)


# --- version ranges --------------------------------------------------------------------


def _compare(candidate: Version, operator: str, bound: Version) -> bool:
    """Compare a release line, such as ``(3, 11)``, with a bound.

    The line stands for its newest patch, so ``>=3.11.4`` accepts 3.11 and ``<3.12``
    accepts 3.11 but not 3.12.
    """

    depth = len(candidate)
    line, rest = bound[:depth], bound[depth:]
    line = line + (0,) * (depth - len(line))
    if operator in {"==", "="}:
        return candidate[: len(bound[:depth])] == bound[:depth]
    if operator == "!=":
        return bool(rest) or candidate[: len(bound[:depth])] != bound[:depth]
    if operator == ">=":
        return candidate >= line
    if operator == ">":
        return candidate >= line if rest else candidate > line
    if operator == "<":
        return candidate <= line if any(rest) else candidate < line
    return candidate <= line


def _python_allows(specifier: str) -> Callable[[Version], bool]:
    rules: list[tuple[str, Version]] = []
    for part in specifier.split(","):
        match = re.fullmatch(r"\s*(~=|===?|!=|<=|>=|<|>|\^|~)?\s*(\d+(?:\.\d+)*)(\.\*)?\s*", part)
        if match is None:
            continue
        operator, bound = match.group(1) or "==", _numbers(match.group(2))
        if operator == "===":
            operator = "=="
        if operator in {"~=", "^", "~"}:
            rules.append((">=", bound))
            fixed = len(bound) - 1 if operator == "~=" else (1 if operator == "^" else 2)
            rules.append(("==", bound[: max(1, fixed)]))
        else:
            rules.append((operator, bound))
    return lambda version: all(_compare(version, operator, bound) for operator, bound in rules)


def _node_allows(expression: str) -> Callable[[Version], bool]:
    alternatives: list[list[tuple[str, Version]]] = []
    for alternative in expression.split("||"):
        rules: list[tuple[str, Version]] = []
        text = re.sub(r"(\S+)\s+-\s+(\S+)", r">=\1 <=\2", alternative)
        for operator, raw in re.findall(
            r"(\^|~|<=|>=|<|>|=)?\s*v?(\d+(?:\.(?:\d+|x|X|\*))*)", text
        ):
            bound = _numbers(raw)
            if operator in {"^", "~", "", "="}:
                rules.append(("==", bound[:1]))
            else:
                rules.append((operator, bound))
        alternatives.append(rules)
    return lambda version: any(
        all(_compare(version, operator, bound) for operator, bound in rules)
        for rules in alternatives
    )


# --- languages -------------------------------------------------------------------------


def _python_image(minor: int) -> str:
    # uv publishes Python 3.15 on Debian trixie only.
    base = "bookworm" if minor <= 14 else "trixie"
    return f"ghcr.io/astral-sh/uv:python3.{minor}-{base}-slim"


def python_runtime(root: Path) -> Runtime | None:
    pin = _first(
        (
            (".python-version", _first_line(root, ".python-version")),
            ("runtime.txt", _first_line(root, "runtime.txt")),
            (".tool-versions", _tool_version(root, "python")),
        ),
    )
    if pin is not None:
        match = re.search(r"(?:^|[-@])3\.(\d+)(\.\d+)?", pin[1])
        if match is not None and "pypy" not in pin[1].lower():
            asked = int(match.group(1))
            minor = _available(asked, PYTHON_MINORS)
            return Runtime(
                f"Python 3.{minor}",
                _python_image(minor),
                pin[0],
                note=None
                if minor == asked
                else f"{pin[0]} asks for Python 3.{asked}, which has no known image; "
                f"3.{minor} is used.",
                patch_pinned=match.group(2) is not None,
                version=f"3.{minor}",
            )
    specifier = _requires_python(root)
    if specifier is None:
        return None
    allows = _python_allows(specifier)
    chosen = _nearest((m for m in PYTHON_MINORS if allows((3, m))), DEFAULT_PYTHON)
    if chosen is None:
        return None
    return Runtime(
        f"Python 3.{chosen}", _python_image(chosen), "requires-python", version=f"3.{chosen}"
    )


def _requires_python(root: Path) -> str | None:
    try:
        data = read_toml(root, "pyproject.toml") or {}
    except ProfileError:
        return None
    project = data.get("project")
    if isinstance(project, dict) and isinstance(project.get("requires-python"), str):
        return str(project["requires-python"])
    poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
    dependencies = poetry.get("dependencies") if isinstance(poetry, dict) else None
    if isinstance(dependencies, dict) and isinstance(dependencies.get("python"), str):
        return str(dependencies["python"])
    match = re.search(
        r"^\s*python_requires\s*=\s*([^\s#].*)$", _text(root, "setup.cfg") or "", re.MULTILINE
    )
    return match.group(1).strip() if match else None


def node_runtime(root: Path) -> Runtime | None:
    try:
        package = json.loads(_text(root, "package.json") or "{}")
    except ValueError:
        package = {}
    package = package if isinstance(package, dict) else {}

    def field(table: str) -> str | None:
        value = package.get(table)
        version = value.get("node") if isinstance(value, dict) else None
        return version if isinstance(version, str) else None

    pin = _first(
        (
            (".nvmrc", _first_line(root, ".nvmrc")),
            (".node-version", _first_line(root, ".node-version")),
            (".tool-versions", _tool_version(root, "nodejs", "node")),
            ("package.json volta.node", field("volta")),
        ),
    )
    if pin is not None:
        asked = _NODE_LTS_NAMES.get(pin[1].lower().removeprefix("lts/"))
        if asked is None:
            match = re.match(r"v?(\d+)", pin[1])
            asked = int(match.group(1)) if match else None
        if asked is not None:
            major = _available(asked, NODE_MAJORS)
            return Runtime(
                f"Node {major}",
                f"node:{major}-slim",
                pin[0],
                note=None
                if major == asked
                else f"{pin[0]} asks for Node {asked}, which has no known image; {major} is used.",
                version=str(major),
            )
        return None
    engines = field("engines")
    if engines is None:
        return None
    allows = _node_allows(engines)
    # Odd majors are short-lived releases; use one only when nothing else fits.
    fitting = [major for major in NODE_MAJORS if allows((major,))]
    chosen = _nearest([major for major in fitting if major % 2 == 0] or fitting, DEFAULT_NODE)
    if chosen is None:
        return None
    return Runtime(
        f"Node {chosen}", f"node:{chosen}-slim", "package.json engines", version=str(chosen)
    )


def go_runtime(root: Path) -> Runtime | None:
    module = _text(root, "go.mod") or ""
    match = re.search(r"^toolchain\s+go1\.(\d+)", module, re.MULTILINE) or re.search(
        r"^go\s+1\.(\d+)", module, re.MULTILINE
    )
    if match is None:
        return None
    asked = int(match.group(1))
    if asked < GO_MINORS[0]:
        # The go line is a minimum, and Go keeps building older modules.
        return None
    minor = _available(asked, GO_MINORS)
    return Runtime(
        f"Go 1.{minor}",
        f"golang:1.{minor}-bookworm",
        "go.mod",
        note=None
        if minor == asked
        else f"go.mod asks for Go 1.{asked}, which has no known image; Go downloads it.",
        version=f"1.{minor}",
    )


def rust_runtime(root: Path) -> Runtime | None:
    """Report a pinned toolchain.  rustup installs it inside the default image."""

    from .profiles.native import RUST_IMAGE

    for name in ("rust-toolchain.toml", "rust-toolchain"):
        text = _text(root, name)
        if text is None:
            continue
        match = re.search(r"channel\s*=\s*[\"']([^\"']+)", text)
        channel = match.group(1) if match else (_first_line(root, name) or "")
        if re.fullmatch(r"[\w.-]{1,40}", channel):
            return Runtime(f"Rust {channel}", RUST_IMAGE, name, version=channel)
    return None


def _java_number(value: str) -> int | None:
    match = re.search(r"(?:^|[-_=])(?:1\.)?(\d+)", value.strip())
    return int(match.group(1)) if match else None


def _java_pin(root: Path) -> tuple[str, int] | None:
    sdkman = re.search(r"^java=(\S+)", _text(root, ".sdkmanrc") or "", re.MULTILINE)
    pin = _first(
        (
            (".java-version", _first_line(root, ".java-version")),
            (".sdkmanrc", sdkman.group(1) if sdkman else None),
            (".tool-versions", _tool_version(root, "java")),
        ),
    )
    number = _java_number(pin[1]) if pin is not None else None
    return (pin[0], number) if pin is not None and number is not None else None


def _pom_level(root: Path) -> int | None:
    text = _text(root, "pom.xml")
    if text is None or "<!ENTITY" in text:
        return None
    try:
        project = ElementTree.fromstring(text)  # noqa: S314 - entities rejected above
    except ElementTree.ParseError:
        return None
    levels: list[int] = []
    for node in project.iter():
        if node.tag.rsplit("}", 1)[-1] in {
            "java.version",
            "maven.compiler.release",
            "maven.compiler.source",
            "maven.compiler.target",
        }:
            value = (node.text or "").strip()
            if re.fullmatch(r"(?:1\.)?\d+", value):
                levels.append(int(value.removeprefix("1.")))
    return max(levels) if levels else None


def maven_runtime(root: Path) -> Runtime | None:
    pin = _java_pin(root)
    if pin is not None:
        source, asked = pin
    else:
        level = _pom_level(root)
        if level is None:
            return None
        # A newer JDK compiles for older targets down to 8, so the level is a minimum.
        source, asked = "pom.xml", 11 if level < 8 else max(level, DEFAULT_JAVA)
    major = _available(asked, JAVA_MAJORS)
    return Runtime(
        f"Java {major}", f"maven:3.9-eclipse-temurin-{major}", source, version=str(major)
    )


def gradle_runtime(root: Path) -> Runtime | None:
    pin = _java_pin(root)
    if pin is None:
        for name in ("build.gradle.kts", "build.gradle"):
            match = re.search(
                r"(?:JavaLanguageVersion\.of|jvmToolchain)\s*\(\s*[\"']?(\d+)",
                _text(root, name) or "",
            )
            if match:
                pin = (name, int(match.group(1)))
                break
    wrapper = re.search(
        r"^distributionUrl=.*gradle-(\d+)\.(\d+)",
        _text(root, "gradle/wrapper/gradle-wrapper.properties") or "",
        re.MULTILINE,
    )
    newest = JAVA_MAJORS[-1]
    if wrapper is not None:
        version = (int(wrapper.group(1)), int(wrapper.group(2)))
        newest = next((jdk for oldest, jdk in _GRADLE_FOR_JDK if version >= oldest), 8)
    if pin is None and wrapper is None:
        return None
    asked = _available(pin[1], JAVA_MAJORS) if pin is not None else DEFAULT_JAVA
    major = min(asked, newest)
    note = None
    if pin is not None and wrapper is not None and major != asked:
        note = (
            f"{pin[0]} asks for Java {pin[1]}, but the project's Gradle "
            f"{wrapper.group(1)}.{wrapper.group(2)} cannot run on it; Java {major} runs Gradle."
        )
    source = pin[0] if pin is not None and major == asked else "the Gradle wrapper version"
    return Runtime(f"Java {major}", f"gradle:jdk{major}", source, note, version=str(major))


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
