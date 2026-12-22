"""Which language version does this project ask for?

A clean room with the wrong runtime reports failures nobody else would see.  Each
function reads the project's own version files and never runs anything.  The version
lists name container image tags that were checked to exist on 2026-12-24; a version
outside a list falls back to the nearest listed one, and the result says so.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Final, Protocol

DEFAULT_PYTHON: Final[int] = 12
DEFAULT_NODE: Final[int] = 22
DEFAULT_GO: Final[int] = 27
DEFAULT_JAVA: Final[int] = 21
DEFAULT_RUBY: Final[str] = "3.4"
DEFAULT_PHP: Final[str] = "8.4"
DEFAULT_DOTNET: Final[int] = 10
PYTHON_MINORS: Final[tuple[int, ...]] = (8, 9, 10, 11, 12, 13, 14, 15)
NODE_MAJORS: Final[tuple[int, ...]] = (14, 16, 18, 20, 22, 23, 24, 25, 26)
GO_MINORS: Final[tuple[int, ...]] = (20, 21, 22, 23, 24, 25, 26, 27)
JAVA_MAJORS: Final[tuple[int, ...]] = (8, 11, 17, 21, 25)
RUBY_VERSIONS: Final[tuple[str, ...]] = ("3.1", "3.2", "3.3", "3.4", "4.0")
PHP_VERSIONS: Final[tuple[str, ...]] = ("7.4", "8.0", "8.1", "8.2", "8.3", "8.4", "8.5")
DOTNET_MAJORS: Final[tuple[int, ...]] = (6, 7, 8, 9, 10, 11)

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


class Files(Protocol):
    """Anything that can return a project file's text."""

    def text(self, name: str) -> str | None: ...


@dataclass(frozen=True)
class Request:
    """A language version the project asks for, and the file that says so."""

    language: str
    version: str
    source: str
    # Set when the request cannot be served exactly.
    note: str | None = None
    # An exact patch release was pinned; the newest patch is used instead.
    patch_pinned: bool = False

    @property
    def name(self) -> str:
        return f"{self.language} {self.version}"


def _numbers(text: str) -> Version:
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3])


def nearest(wanted: Iterable[int], default: int) -> int | None:
    """The allowed version closest to the default, preferring the newer of two."""

    choices = sorted(wanted, key=lambda value: (abs(value - default), -value))
    return choices[0] if choices else None


def _available(version: int, known: tuple[int, ...]) -> int:
    """The version itself, else the next newer known one, else the newest."""

    return next((item for item in known if item >= version), known[-1])


def _first_line(files: Files, name: str) -> str | None:
    for line in (files.text(name) or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            return line
    return None


def _tool_version(files: Files, *tools: str) -> str | None:
    """A version from asdf's ``.tool-versions`` or from ``mise.toml``."""

    for line in (files.text(".tool-versions") or "").splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2 and parts[0] in tools:
            return parts[1]
    return None


def _toml(files: Files, name: str) -> dict[str, Any]:
    try:
        return tomllib.loads(files.text(name) or "")
    except tomllib.TOMLDecodeError:
        return {}


def _json(files: Files, name: str) -> dict[str, Any]:
    try:
        value = json.loads(files.text(name) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _first(candidates: Iterable[tuple[str, str | None]]) -> tuple[str, str] | None:
    return next(((name, value) for name, value in candidates if value), None)


def _missing(source: str, language: str, asked: str, used: str) -> str:
    return f"{source} asks for {language} {asked}, which has no known image; {used} is used."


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


def python_allows(specifier: str) -> Callable[[Version], bool]:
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


def node_allows(expression: str) -> Callable[[Version], bool]:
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


def nearest_python(allows: Callable[[Version], bool]) -> int | None:
    """The Python 3 minor version closest to the default that ``allows`` accepts."""

    return nearest((minor for minor in PYTHON_MINORS if allows((3, minor))), DEFAULT_PYTHON)


def python_version(files: Files) -> Request | None:
    pin = _first(
        (
            (".python-version", _first_line(files, ".python-version")),
            ("runtime.txt", _first_line(files, "runtime.txt")),
            (".tool-versions", _tool_version(files, "python")),
        ),
    )
    if pin is not None:
        match = re.search(r"(?:^|[-@])3\.(\d+)(\.\d+)?", pin[1])
        if match is not None and "pypy" not in pin[1].lower():
            asked = int(match.group(1))
            minor = _available(asked, PYTHON_MINORS)
            return Request(
                "Python",
                f"3.{minor}",
                pin[0],
                None if minor == asked else _missing(pin[0], "Python", f"3.{asked}", f"3.{minor}"),
                patch_pinned=match.group(2) is not None,
            )
    specifier = requires_python(files)
    if specifier is None:
        return None
    chosen = nearest_python(python_allows(specifier))
    return Request("Python", f"3.{chosen}", "requires-python") if chosen is not None else None


def requires_python(files: Files) -> str | None:
    """The range of Python versions the project declares."""

    data = _toml(files, "pyproject.toml")
    project = data.get("project")
    if isinstance(project, dict) and isinstance(project.get("requires-python"), str):
        return str(project["requires-python"])
    poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
    dependencies = poetry.get("dependencies") if isinstance(poetry, dict) else None
    if isinstance(dependencies, dict) and isinstance(dependencies.get("python"), str):
        return str(dependencies["python"])
    match = re.search(
        r"^\s*python_requires\s*=\s*([^\s#].*)$", files.text("setup.cfg") or "", re.MULTILINE
    ) or re.search(r"python_requires\s*=\s*[\"']([^\"']+)[\"']", files.text("setup.py") or "")
    return match.group(1).strip() if match else None


def node_major(value: str) -> int | None:
    """The major version in ``v20.1``, ``20`` or ``lts/iron``.

    Moving names such as ``lts/*`` and ``latest`` give ``None``: the default serves them.
    """

    value = value.strip().lower()
    match = re.match(r"v?(\d+)", value)
    if match is not None:
        return int(match.group(1))
    return _NODE_LTS_NAMES.get(value.removeprefix("lts/"))


def nearest_node(allows: Callable[[Version], bool]) -> int | None:
    """The Node release line closest to the default that ``allows`` accepts."""

    fitting = [major for major in NODE_MAJORS if allows((major,))]
    # Odd majors are short-lived releases; use one only when nothing else fits.
    return nearest([major for major in fitting if major % 2 == 0] or fitting, DEFAULT_NODE)


def node_version(files: Files) -> Request | None:
    package = _json(files, "package.json")

    def field(table: str) -> str | None:
        value = package.get(table)
        version = value.get("node") if isinstance(value, dict) else None
        return version if isinstance(version, str) else None

    pin = _first(
        (
            (".nvmrc", _first_line(files, ".nvmrc")),
            (".node-version", _first_line(files, ".node-version")),
            (".tool-versions", _tool_version(files, "nodejs", "node")),
            ("package.json volta.node", field("volta")),
        ),
    )
    if pin is not None:
        asked = node_major(pin[1])
        if asked is None:
            return None
        major = _available(asked, NODE_MAJORS)
        note = None if major == asked else _missing(pin[0], "Node", str(asked), str(major))
        return Request("Node", str(major), pin[0], note)
    engines = field("engines")
    chosen = nearest_node(node_allows(engines)) if engines is not None else None
    return Request("Node", str(chosen), "package.json engines") if chosen is not None else None


def go_version(files: Files) -> Request | None:
    module = files.text("go.mod") or ""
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
    note = f"go.mod asks for Go 1.{asked}, which has no known image; Go downloads it."
    return Request("Go", f"1.{minor}", "go.mod", None if minor == asked else note)


def rust_version(files: Files) -> Request | None:
    """A pinned toolchain.  rustup installs it inside the default image."""

    for name in ("rust-toolchain.toml", "rust-toolchain"):
        text = files.text(name)
        if text is None:
            continue
        match = re.search(r"channel\s*=\s*[\"']([^\"']+)", text)
        channel = match.group(1) if match else (_first_line(files, name) or "")
        if re.fullmatch(r"[\w.-]{1,40}", channel):
            return Request("Rust", channel, name)
    return None


def java_number(value: str) -> int | None:
    match = re.search(r"(?:^|[-_=])(?:1\.)?(\d+)", value.strip())
    return int(match.group(1)) if match else None


def _java_pin(files: Files) -> tuple[str, int] | None:
    sdkman = re.search(r"^java=(\S+)", files.text(".sdkmanrc") or "", re.MULTILINE)
    pin = _first(
        (
            (".java-version", _first_line(files, ".java-version")),
            (".sdkmanrc", sdkman.group(1) if sdkman else None),
            (".tool-versions", _tool_version(files, "java")),
        ),
    )
    number = java_number(pin[1]) if pin is not None else None
    return (pin[0], number) if pin is not None and number is not None else None


def _pom_level(files: Files) -> int | None:
    import xml.etree.ElementTree as ElementTree

    text = files.text("pom.xml")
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


def maven_version(files: Files) -> Request | None:
    pin = _java_pin(files)
    if pin is not None:
        source, asked = pin
    else:
        level = _pom_level(files)
        if level is None:
            return None
        # A newer JDK compiles for older targets down to 8, so the level is a minimum.
        source, asked = "pom.xml", 11 if level < 8 else max(level, DEFAULT_JAVA)
    return Request("Java", str(_available(asked, JAVA_MAJORS)), source)


def gradle_version(files: Files) -> Request | None:
    pin = _java_pin(files)
    if pin is None:
        for name in ("build.gradle.kts", "build.gradle"):
            match = re.search(
                r"(?:JavaLanguageVersion\.of|jvmToolchain)\s*\(\s*[\"']?(\d+)",
                files.text(name) or "",
            )
            if match:
                pin = (name, int(match.group(1)))
                break
    wrapper = re.search(
        r"^distributionUrl=.*gradle-(\d+)\.(\d+)",
        files.text("gradle/wrapper/gradle-wrapper.properties") or "",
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
    return Request("Java", str(major), source, note)


def _line(version: str) -> Version:
    return _numbers(version)[:2]


def _known_line(language: str, source: str, asked: str, known: tuple[str, ...]) -> Request:
    """The listed ``major.minor`` line for an exact version such as ``3.2.4``."""

    line = ".".join(map(str, _line(asked)))
    chosen = next((item for item in known if _line(item) >= _line(asked)), known[-1])
    note = None if chosen == line else _missing(source, language, line, chosen)
    return Request(language, chosen, source, note, patch_pinned=len(_numbers(asked)) > 2)


def _best_line(
    allows: Callable[[Version], bool], known: tuple[str, ...], default: str
) -> str | None:
    """The default when accepted, else the newest accepted line."""

    fitting = [item for item in known if allows(_line(item))]
    return default if default in fitting else (fitting[-1] if fitting else None)


def ruby_version(files: Files) -> Request | None:
    gemfile = files.text("Gemfile") or ""
    declared = re.search(r"^\s*ruby\s*\(?\s*[\"']([^\"']+)[\"']", gemfile, re.MULTILINE)
    pin = _first(
        (
            (".ruby-version", _first_line(files, ".ruby-version")),
            (".tool-versions", _tool_version(files, "ruby")),
        )
    )
    exact = re.search(r"(?:^|ruby-)(\d+\.\d+(?:\.\d+)?)", pin[1]) if pin else None
    if pin is not None and exact is not None:
        return _known_line("Ruby", pin[0], exact.group(1), RUBY_VERSIONS)
    if declared is None:
        return None
    if re.fullmatch(r"\d+\.\d+(?:\.\d+)?", declared.group(1)):
        return _known_line("Ruby", "Gemfile", declared.group(1), RUBY_VERSIONS)
    chosen = _best_line(python_allows(_gem_range(declared.group(1))), RUBY_VERSIONS, DEFAULT_RUBY)
    return Request("Ruby", chosen, "Gemfile") if chosen else None


def _gem_range(text: str) -> str:
    """RubyGems writes ``~> 3.2.1``; Python's ``~= 3.2.1`` means the same."""

    return text.replace("~>", "~=")


def php_allows(expression: str) -> Callable[[Version], bool]:
    """Whether a Composer constraint such as ``^7.4 || ^8.0`` accepts a release line."""

    alternatives = []
    for part in re.split(r"\s*\|\|?\s*", expression):
        part = re.sub(r"(\S+)\s+-\s+(\S+)", r">=\1,<=\2", part.strip())
        part = re.sub(r"(?<![<>=!~^|,\s])\s+(?=[<>=!~^\d])", ",", part)
        # Composer's "~8.1" allows 8.x from 8.1 on, exactly like Python's "~=8.1".
        part = re.sub(r"~(?!=)", "~=", part)
        alternatives.append(python_allows(part))
    return lambda version: any(allows(version) for allows in alternatives)


def php_version(files: Files) -> Request | None:
    composer = _json(files, "composer.json")
    config = composer.get("config")
    platform = config.get("platform") if isinstance(config, dict) else None
    pinned = platform.get("php") if isinstance(platform, dict) else None
    if isinstance(pinned, str) and _numbers(pinned):
        return _known_line("PHP", "composer.json platform", pinned, PHP_VERSIONS)
    required = composer.get("require")
    wanted = required.get("php") if isinstance(required, dict) else None
    if not isinstance(wanted, str):
        return None
    chosen = _best_line(php_allows(wanted), PHP_VERSIONS, DEFAULT_PHP)
    return Request("PHP", chosen, "composer.json") if chosen else None


def dotnet_version(files: Files, frameworks: Iterable[str] = ()) -> Request | None:
    """The SDK for ``global.json`` or for the newest target framework."""

    sdk = _json(files, "global.json").get("sdk")
    pinned = sdk.get("version") if isinstance(sdk, dict) else None
    if isinstance(pinned, str) and _numbers(pinned):
        asked, source = _numbers(pinned)[0], "global.json"
    else:
        majors = [
            int(match.group(1))
            for name in frameworks
            if (match := re.match(r"net(?:coreapp)?(\d+)\.\d+", name))
        ]
        if not majors:
            return None
        # A newer SDK builds older targets, so the newest target is a minimum.
        asked, source = max(*majors, DEFAULT_DOTNET), "TargetFramework"
    major = _available(asked, DOTNET_MAJORS)
    note = None if major == asked else _missing(source, ".NET", str(asked), str(major))
    return Request(".NET", str(major), source, note)


__all__ = [
    "DEFAULT_DOTNET",
    "DEFAULT_GO",
    "DEFAULT_JAVA",
    "DEFAULT_NODE",
    "DEFAULT_PHP",
    "DEFAULT_PYTHON",
    "DEFAULT_RUBY",
    "DOTNET_MAJORS",
    "GO_MINORS",
    "JAVA_MAJORS",
    "NODE_MAJORS",
    "PHP_VERSIONS",
    "PYTHON_MINORS",
    "RUBY_VERSIONS",
    "Files",
    "Request",
    "Version",
    "dotnet_version",
    "go_version",
    "gradle_version",
    "java_number",
    "maven_version",
    "nearest",
    "nearest_node",
    "nearest_python",
    "node_allows",
    "node_major",
    "node_version",
    "php_allows",
    "php_version",
    "python_allows",
    "python_version",
    "requires_python",
    "ruby_version",
    "rust_version",
]
