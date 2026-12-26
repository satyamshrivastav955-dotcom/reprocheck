"""Failures that come from dependencies, runtime versions and system packages."""

from __future__ import annotations

import ast
import posixpath
import re
import shlex
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import Final

from .. import versions
from .causes import Cause, Edit, Evidence, Repair, literal_use
from .languages.base import listed
from .languages.node import dependencies, manager_of, package_of_script
from .languages.python import Project, conda_file
from .missing import Miss, relative
from .pyimports import (
    HOSTS,
    PACKAGE_NAMES,
    STANDARD,
    host_of,
    normalized,
    package_for,
    package_of_program,
    provides,
    root_of,
)
from .readme import installs_in
from .system import (
    cmake_package,
    header_package,
    library_package,
    linker_package,
    pkg_config_package,
    program_package,
)
from .tree import Folder

# --- lines of a requirements file that only suit the computer that wrote them ----------

_WINDOWS_ONLY: Final[frozenset[str]] = frozenset(
    """pywin32 pypiwin32 pywinpty windows-curses winrt wmi comtypes pywinauto winshell
    pythonnet-win win10toast wincertstore pywin32-ctypes-win winregistry pycaw
    pyreadline win-unicode-console""".split()
)


def _requirement_lines(e: Evidence) -> list[tuple[str, int, str]]:
    """``(file, line number, text)`` of every requirements file the step installs."""

    found = []
    for name in re.findall(r"-r[ =](\S+)", e.step.command):
        path = posixpath.normpath(posixpath.join(e.step.folder, name))
        for number, line in enumerate((e.facts.tree.text(path) or "").splitlines(), 1):
            found.append((path, number, line.strip()))
    return found


def _own_computer_lines(e: Evidence) -> Cause | None:
    """``pip freeze`` on Windows, Debian or conda writes lines nobody else can install."""

    if "pip" not in e.step.command and "uv" not in e.step.command:
        return None
    for path, number, line in _requirement_lines(e):
        name = normalized(re.split(r"[\s=<>!~@;\[]", line, maxsplit=1)[0]) if line else ""
        if re.search(r"@ *file:///", line):
            fix = f"sed -i 's/ @ file:.*//' {path}"
            if said := e.facts.disowned(path):
                return Cause(
                    "own-computer-line",
                    f"{said} tells people not to install from {path}, and to follow its own steps.",
                    "room",
                    where=f"{path}:{number}",
                    subject=path,
                )
            return Cause(
                "own-computer-line",
                f"{path}:{number} points to a file on the computer that wrote it: {line[:80]}",
                details=("Conda writes such lines when you run pip freeze.",),
                fix=(f"pip list --format=freeze > {path}",),
                where=f"{path}:{number}",
                subject=path,
                repairs=(Repair("project", (fix,)),),
            )
        if name in _WINDOWS_ONLY and "platform" not in line and name in e.output.lower():
            return Cause(
                "windows-only",
                f"{path}:{number} asks for {name}, which only exists for Windows.",
                fix=(f'Change the line to: {line} ; sys_platform == "win32"',),
                edits=(Edit("replace", path, f'{line} ; sys_platform == "win32"', number, line),),
                where=f"{path}:{number}",
                subject=name,
                repairs=(Repair("project", (f"sed -i '{number}s/.*//' {path}",)),),
            )
        if re.match(r"pkg[-_]resources==0\.0\.0", line):
            return Cause(
                "own-computer-line",
                f"{path}:{number} asks for pkg-resources 0.0.0, which does not exist.",
                details=("An old Ubuntu writes this line when you run pip freeze.",),
                fix=(f"Delete line {number} of {path}.",),
                edits=(Edit("delete", path, "", number, line),),
                where=f"{path}:{number}",
                subject=line,
                repairs=(Repair("project", (f"sed -i '{number}s/.*//' {path}",)),),
            )
    return None


# Conda has these for Windows only.
_CONDA_WINDOWS: Final = re.compile(
    r"^\s*-\s*(vs2015_runtime|vc|vc14_runtime|ucrt|wincertstore|pywin32|win_inet_pton|"
    r"m2w64-[\w-]+|msys2-[\w-]+|winpty|pywinpty|console_shortcut)\b",
    re.MULTILINE,
)
_CONDA_BUILD: Final = re.compile(r"^\s*-\s*[\w.-]+=[\w.*!+]+=\w+", re.MULTILINE)


def _conda(e: Evidence) -> Cause | None:
    """An environment.yml that only the computer that wrote it can install."""

    if e.part.manager != "conda" or e.step.name != "install":
        return None
    path = e.facts.here.full(e.step.source)
    text = e.facts.tree.text(path) or ""
    absent = re.findall(
        r"[├└]─ ([\w.-]+)[^\n]*?(?:does not exist|nothing provides)", e.output
    ) or re.findall(r"^\s*- ([\w.-]+)[=<>][^\n]*\n(?=[\s\S]*PackagesNotFound)", e.output, re.M)
    if not absent and "Could not solve for environment specs" not in e.output:
        return None
    fix = (f"conda env export --from-history > {path}",)
    windows = _CONDA_WINDOWS.search(text)
    if windows:
        return Cause(
            "own-computer-line",
            f"{path} lists packages for Windows, such as {windows[1]}, so only Windows can use it.",
            details=(
                "Conda writes down every package of the computer when you export all of them.",
            ),
            fix=fix,
            where=e.facts.tree.spot(path, text.count("\n", 0, windows.start(1)) + 1),
            subject=path,
        )
    if _CONDA_BUILD.search(text):
        plain = f"sed -i -E 's/^( *- *[A-Za-z0-9_.-]+=[^= ]+)=[^ ]*/\\1/' {shlex.quote(path)}"
        return Cause(
            "own-computer-line",
            f"{path} names the exact builds of one computer"
            + (
                f", and conda cannot find {listed(list(dict.fromkeys(absent))[:3])}."
                if absent
                else ", and they do not fit together any more."
            ),
            details=(
                "Conda writes down every package of the computer when you export all of them.",
            ),
            fix=fix,
            subject=path,
            repairs=(Repair("project", (plain,)),),
        )
    if absent:
        name = absent[0]
        line = re.search(rf"^\s*-\s*[\"']?{re.escape(name)}\b[^\n]*", text, re.MULTILINE)
        where = e.facts.tree.spot(path, text.count("\n", 0, line.end()) + 1) if line else path
        asked = line[0].strip(" -\"'") if line else name
        return Cause(
            "no-such-version",
            f"{where} asks for {asked}, which conda cannot find.",
            fix=("Ask for a version that exists, or add the channel that has it.",),
            where=where,
            subject=name,
        )
    return Cause(
        "conflict",
        f"The packages in {path} do not fit together, so conda cannot install them.",
        fix=("Give fewer exact versions, and let conda choose the others.",),
        where=path,
        subject=path,
    )


# --- private or missing packages -------------------------------------------------------


def _private(e: Evidence) -> Cause | None:
    match = re.search(
        r"(?:Permission denied \(publickey|Host key verification failed|"
        r"error: cannot run ssh|ssh: not found|ssh: No such file)",
        e.output,
    )
    if match:
        address = re.search(r"(?:ssh://)?git@([\w.-]+)[:/]([\w./-]+)", e.output)
        what = address[0] if address else "a git repository"
        fix = (
            f"Use the public address: https://{address[1]}/{address[2]}"
            if address
            else "Use an https:// address."
        )
        return Cause(
            "private-package",
            f"It downloads {what} through SSH, which only works with your key.",
            fix=(fix,),
            where=e.at(match.start()),
            subject=what,
        )
    match = re.search(
        r"(?:could not read Username for '(?P<a>[^'\n]+)'|repository '(?P<b>[^'\n]+)' not found|"
        r"remote: Repository not found)",
        e.output,
    )
    if match:
        near = re.search(r"https?://[\w.-]+/[\w./-]+", e.output[max(0, match.start() - 1500) :])
        what = near[0] if near else match["a"] or match["b"] or "a git repository"
        return Cause(
            "private-package",
            f"{what} is private or does not exist.",
            fix=("Make it public, or tell people in the README how to get access.",),
            subject=what,
        )
    match = re.search(
        r"(?:404 Not Found|403 Forbidden|401 Unauthorized)[^\n]*? - \w+ (?P<url>https?://\S+)"
        r"|(?:40[134])[^\n]*?(?P<other>https?://(?:npm\.pkg\.github|registry)[^\s)]+)",
        e.output,
    )
    if match and e.part.language == "node":
        url = (match["url"] or match["other"]).replace("%2f", "/").replace("%2F", "/")
        name = "/".join(url.split("/")[3:]).split("/-/")[0].strip("/ ")
        return Cause(
            "private-package",
            f"The package {name} is private or does not exist.",
            fix=("Publish it, or tell people in the README how to get access.",),
            subject=name,
        )
    match = re.search(
        r"(?:Could not find artifact (?P<a>[\w.:-]+)|NU1101: Unable to find package (?P<b>[\w.-]+)|"
        r"no matching package named `(?P<c>[\w-]+)` found|Could not find gem '(?P<d>[^' ]+)|"
        r"Could not find a matching version of package (?P<e>[\w./-]+))",
        e.output,
    )
    if match:
        name = next(value for value in match.groups() if value)
        for file, text in e.facts.documents.items():
            page = re.search(
                r"https://github\.com/[\w.-]+/[\w.-]+/wiki/[\w./%-]*(?:build|compil|develop|source)[\w-]*",
                text,
                re.IGNORECASE,
            )
            if page:
                return Cause(
                    "library",
                    f"{name} is not in the public package registry. {file} sends people to "
                    f"{page[0]}, which this check does not read.",
                    "room",
                    subject=name,
                )
        return Cause(
            "private-package",
            f"{name} is not in the public package registry.",
            fix=("Publish it, or tell people in the README how to build it first.",),
            subject=name,
        )
    return None


# --- runtime versions ------------------------------------------------------------------

_PIN_FILES: Final[dict[str, str]] = {
    "python": ".python-version",
    "node": ".nvmrc",
    "ruby": ".ruby-version",
    "java": ".java-version",
    "rust": "rust-toolchain",
}


def _stated(e: Evidence) -> versions.Request | None:
    """The version the project itself asks for, and the file that does."""

    ask: dict[str, Callable[[Folder], versions.Request | None]] = {
        "python": versions.python_version,
        "node": versions.node_version,
        "ruby": versions.ruby_version,
        "php": versions.php_version,
        "java": lambda f: versions.maven_version(f) or versions.gradle_version(f),
        "rust": versions.rust_version,
    }
    reader = ask.get(e.part.language)
    return reader(e.facts.here) if reader is not None else None


_TITLES: Final[dict[str, str]] = {
    "Java": r"Java|JDK|JRE|OpenJDK|Temurin",
    "Node": r"Node(?:\.?js)?",
    ".NET": r"\.NET(?: Core)?(?: SDK)?",
}


def _told_version(e: Evidence, title: str, version: str) -> str | None:
    """The document for people that names exactly this version."""

    names = _TITLES.get(title, re.escape(title))
    pattern = re.compile(
        rf"(?<![\w.])(?:{names})(?: SE| SDK)?(?: versions?)?[\s:=`*_(~^v-]{{0,6}}"
        rf"{re.escape(version)}"
        r"(?![\w-]|\.\d|\s*(?:-|–|to\b))|"  # noqa: RUF001
        # A badge: "badge/JDK-8-green.svg" or "label=openjdk&message=8".
        rf"(?:badge/(?:{names})-|label=(?:{names})&message=v?){re.escape(version)}(?![\w.])",
        re.IGNORECASE,
    )
    texts = e.facts.documents.items()
    said = next(
        (path for path, text in texts if "ocker" not in path and pattern.search(text)), None
    )
    # The project's own checks run with this version, so it is no secret.
    key = "node" if title == "Node" else "dotnet" if title == ".NET" else title.lower()
    setup = re.compile(rf"\b{key}-version: *['\"]?{re.escape(version)}(?![\w])", re.IGNORECASE)
    flows = (path for path in e.facts.tree.entries if path.startswith(".github/workflows/"))
    return said or next(
        (path for path in flows if setup.search(e.facts.tree.text(path) or "")), None
    )


def _wrong_runtime(e: Evidence, why: str, version: str, subject: str = "") -> Cause | None:
    """The project fails with this version and needs another one."""

    language = e.part.language
    title, _, current = e.part.runtime.partition(" ")
    if version == current or not version:
        return None
    stated = _stated(e)
    if stated is not None and not e.part.warnings:
        told = f"{stated.source} allows {title} {current}."
    else:
        told = f"Nothing in the project says which {title} it needs."
    file = _PIN_FILES.get(language)
    fix = (
        f"echo {version} > {file}"
        if file
        else f"Say in the README that it needs {title} {version}."
    )
    repairs = () if e.local else (Repair("version", (language, version)),)
    said = _told_version(e, title, version)
    if said:
        return Cause(
            "runtime-version",
            f"{why.removesuffix('.')}, as {said} says.",
            "known",
            subject=subject or f"{title} {version}",
            repairs=repairs,
        )
    return Cause(
        "runtime-version",
        why,
        details=(told,),
        fix=(fix,),
        subject=subject or f"{title} {version}",
        repairs=repairs,
    )


# The last Python version that had a standard module or name.
_PYTHON_REMOVALS: Final[tuple[tuple[str, int], ...]] = (
    (r"No module named '(?P<name>formatter|parser|symbol|macpath)'", 9),
    (r"cannot import name '(?P<name>\w+)' from 'collections'", 9),
    (r"module 'collections' has no attribute '(?P<name>\w+)'", 9),
    (r"No module named '(?P<name>binhex)'", 10),
    (r"module 'inspect' has no attribute '(?P<name>getargspec)'", 10),
    (r"module 'asyncio' has no attribute '(?P<name>coroutine)'", 10),
    (r"No module named '(?P<name>distutils|imp|asyncore|asynchat|smtpd)(?:\.\w+)*'", 11),
    (r"module 'pkgutil' has no attribute '(?P<name>ImpImporter)'", 11),
    (
        r"No module named '(?P<name>aifc|audioop|cgi|cgitb|chunk|crypt|imghdr|mailcap|nis|nntplib|"
        r"pipes|sndhdr|spwd|sunau|telnetlib|uu|xdrlib|lib2to3)'",
        12,
    ),
)

# The first Python version that has a module, a name or a way to write something.
_PYTHON_ADDITIONS: Final[tuple[tuple[str, int, str], ...]] = (
    (r"No module named '(?P<name>zoneinfo|graphlib)'", 9, ""),
    (r"No module named '(?P<name>tomllib)'", 11, ""),
    (r"No module named '(?P<name>annotationlib|compression)(?:\.\w+)*'", 14, ""),
    (r"cannot import name '(?P<name>Annotated)' from 'typing'", 9, ""),
    (
        r"cannot import name '(?P<name>ParamSpec|TypeAlias|TypeGuard|Concatenate)' from 'typing'",
        10,
        "",
    ),
    (
        r"cannot import name '(?P<name>Self|Never|Required|NotRequired|LiteralString|Unpack|"
        r"TypeVarTuple|assert_never|assert_type|reveal_type|dataclass_transform)' from 'typing'",
        11,
        "",
    ),
    (r"cannot import name '(?P<name>override|TypeAliasType)' from 'typing'", 12, ""),
    (r"cannot import name '(?P<name>pairwise)' from 'itertools'", 10, ""),
    (r"cannot import name '(?P<name>batched)' from 'itertools'", 12, ""),
    (r"cannot import name '(?P<name>StrEnum|ReprEnum)' from 'enum'", 11, ""),
    (r"cannot import name '(?P<name>UTC)' from 'datetime'", 11, ""),
    (r"module 'datetime' has no attribute '(?P<name>UTC)'", 11, ""),
    (r"cannot import name '(?P<name>TaskGroup|timeout|Runner)' from 'asyncio'", 11, ""),
    (r"module 'asyncio' has no attribute '(?P<name>TaskGroup|timeout|Runner)'", 11, ""),
    (r"TypeError: '(?:ABCMeta|type)' object is not subscriptable", 9, "types such as list[int]"),
    (
        r"TypeError: unsupported operand type\(s\) for \|: '(?:type|NoneType|_GenericAlias|"
        r"types\.GenericAlias)' and '(?:type|NoneType|_GenericAlias|types\.GenericAlias)'",
        10,
        "types such as int | None",
    ),
    (r"^ +match [^\n]+:\n[ ^]+\nSyntaxError", 10, "a match statement"),
    (r"^ +except ?\* ?[^\n]+:\n[ ^]+\nSyntaxError", 11, "except*"),
    (r"^ +type \w+(?:\[[^\n]+\])? = [^\n]+\n[ ^]+\nSyntaxError", 12, "a type statement"),
    (r"^ +(?:def|class) \w+\[[^\n]+\n[ ^]+\nSyntaxError", 12, "type parameters in brackets"),
)


def _old_cmake(e: Evidence) -> Cause | None:
    """CMake 4 refuses files that were written for CMake 3.4 and older."""

    if "Compatibility with CMake < 3.5 has been removed" not in e.output:
        return None
    built = re.search(
        r"(?:Failed to build `|Failed building wheel for |Failed to build )(?P<name>[\w.-]+)"
        r"(?:==(?P<version>[\w.]+))?",
        e.output,
    )
    repairs = (Repair("variable", ("CMAKE_POLICY_VERSION_MINIMUM=3.5",)),)
    if built is None or e.part.language != "python":
        file = e.facts.here.full("CMakeLists.txt")
        own = "cmake_minimum_required" in (e.facts.tree.text(file) or "").lower()
        return Cause(
            "old-cmake",
            f"{file if own else 'A library that it builds'} is written for CMake 3.4 or older, and "
            "CMake 4 refuses that.",
            fix=("Write cmake_minimum_required(VERSION 3.10) at the top of it.",)
            if own
            else ("Use a newer version of that library.",),
            where=file if own else "",
            subject="cmake",
            repairs=repairs,
        )
    name = built["name"]
    exact = f"{name} {built['version']}" if built["version"] else name
    return Cause(
        "old-cmake",
        f"{exact} is written for CMake 3.4 or older, and pip now builds it with CMake 4.",
        details=("CMake 4 refuses such old packages.",),
        fix=(
            f"Ask for a newer {name}.",
            "Or tell people in the README to set CMAKE_POLICY_VERSION_MINIMUM=3.5 first.",
        ),
        subject=name,
        repairs=repairs,
    )


def _http_repository(e: Evidence) -> Cause | None:
    """Maven no longer downloads from addresses without encryption."""

    match = re.search(
        r"maven-default-http-blocker[^\n]*?Blocked mirror for repositories: \[[^\n]*?"
        r"\((?P<url>http://[^\s,)]+)",
        e.output,
    )
    if match is None:
        return None
    used = literal_use(e.facts, match["url"])
    library = re.search(r"Failed to read artifact descriptor for ([\w.-]+:[\w.-]+)", e.output)
    who = used[0] if used else library[1] if library else "A library that it uses"
    return Cause(
        "http-repository",
        f"{who} downloads from {match['url']}, and Maven 3.8.1 and newer refuse http.",
        fix=("Write https instead of http there.",)
        if used or not library
        else (f"Use a newer version of {library[1]}.",),
        where=used[0] if used else "",
        subject=match["url"],
    )


def _numpy_too_old(e: Evidence) -> Cause | None:
    match = re.search(
        r"ImportError: (?P<who>[\w.-]+) requires NumPy (?P<want>[\d.]+) or newer, "
        r"found (?P<has>[\d.]+)",
        e.output,
        re.IGNORECASE,
    )
    if match is None:
        return None
    place = Project(e.facts.here).declared().get("numpy")
    return Cause(
        "conflict",
        f"{place or 'Another package'} asks for numpy {match['has']}, and today's {match['who']} "
        f"needs {match['want']} or newer.",
        fix=(f"Ask for numpy>={match['want']}, or for the {match['who']} that you have.",),
        subject=match["who"],
    )


def _runtime(e: Evidence) -> Cause | None:
    rules: dict[str, Callable[[Evidence], Cause | None]] = {
        "python": _python_runtime,
        "node": _node_runtime,
        "java": lambda e: _java_beside(e) or _java_runtime(e),
        "ruby": _ruby_runtime,
        "php": _php_runtime,
        "dotnet": _dotnet_runtime,
        "rust": _rust_runtime,
        "go": _go_runtime,
    }
    rule = rules.get(e.part.language)
    return rule(e) if rule is not None else None


def _go_runtime(e: Evidence) -> Cause | None:
    match = re.search(
        r"(?P<who>\S+)(?: in \S+)? requires go >= (?P<want>1\.\d+)[\d.]* \(running go", e.output
    )
    if match is None:
        return None
    why = f"{match['who'].rstrip(':')} needs Go {match['want']} or newer."
    return _wrong_runtime(e, why, match["want"], match["who"])


def _python_runtime(e: Evidence) -> Cause | None:
    current = e.part.runtime.removeprefix("Python ")
    match = re.search(
        r"Package '(?P<name>[^'\n]+)' requires a different Python: \S+ not in '(?P<spec>[^'\n]+)'",
        e.output,
    )
    if match:
        minor = versions.nearest_python(versions.python_allows(match["spec"]))
        if minor is not None:
            why = f"{match['name']} does not support Python {current} (it needs {match['spec']})."
            return _wrong_runtime(e, why, f"3.{minor}", match["name"])
    match = re.search(
        r"No matching distribution found for (?P<want>[\w.\[\]-]+)==(?P<v>[\w.]+)", e.output
    )
    if match:
        spec = re.search(rf"\b{re.escape(match['v'])} Requires-Python ([^;\n]+)", e.output)
        minor = versions.nearest_python(versions.python_allows(spec[1])) if spec else None
        if minor is not None:
            why = f"{match['want']} {match['v']} does not support Python {current}."
            return _wrong_runtime(e, why, f"3.{minor}", match["want"])
    if cause := _newer_for_package(e, current):
        return cause
    if cause := _python_two(e):
        return cause
    for pattern, minor in _PYTHON_REMOVALS:
        match = re.search(pattern, e.output)
        if match and int(current.partition(".")[2] or 0) > minor:
            where = e.at(match.start())
            name = match["name"]
            place = f"{where} uses {name}" if where else f"A dependency uses {name}"
            return _wrong_runtime(
                e, f"{place}, which Python 3.{minor + 1} removed.", f"3.{minor}", name
            )
    for pattern, minor, words in _PYTHON_ADDITIONS:
        if int(current.partition(".")[2] or 99) >= minor:
            continue
        match = re.search(pattern, e.output, re.MULTILINE)
        if match:
            where = e.at(match.start())
            name = words or match["name"]
            place = f"{where} uses {name}" if where else f"A dependency uses {name}"
            why = f"{place}, which Python {current} does not have yet."
            return _wrong_runtime(e, why, f"3.{minor}", name)
    return _newer_python(e, int(current.partition(".")[2] or 99))


def _newer_for_package(e: Evidence, current: str) -> Cause | None:
    """Every version that the project accepts was made for another Python."""

    match = re.search(
        r"Could not find a version that satisfies the requirement (?P<name>[A-Za-z][\w.-]*)"
        r"(?:\[[^\]\n]*\])?(?P<spec>[<>=!~][^\s;(]*)",
        e.output,
    )
    if match is None:
        return None
    allows = versions.python_allows(match["spec"])
    fitting = [
        spec
        for version, spec in re.findall(r"(\d[\w.]*) Requires-Python ([^;\n]+)", e.output)
        if allows(tuple(int(part) for part in re.findall(r"\d+", version)[:4]))
    ]
    minor = versions.nearest_python(versions.python_allows(fitting[-1])) if fitting else None
    if minor is None or f"3.{minor}" == current:
        return None
    why = f"{match['name']}{match['spec']} does not support Python {current}."
    return _wrong_runtime(e, why, f"3.{minor}", match["name"])


def _newer_python(e: Evidence, current: int) -> Cause | None:
    """Code that this tool's own Python understands, and the project's does not."""

    match = re.search(
        r"File \"(?P<file>[^\"\n]+)\", line (?P<line>\d+)\n(?:[^\n]*\n){1,3}?SyntaxError", e.output
    )
    path = relative(match["file"], e.project) if match else ""
    text = e.facts.tree.text(path) if path in e.facts.tree.entries else None
    newest = max(versions.DEFAULT_PYTHON, min(sys.version_info[1], versions.PYTHON_MINORS[-1]))
    minor = versions.DEFAULT_PYTHON if current < versions.DEFAULT_PYTHON else newest
    if match is None or text is None or minor <= current:
        return None
    try:
        ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    where = f"{path}:{match['line']}"
    why = f"{where} is written in a way that Python 3.{current} does not understand yet."
    return _wrong_runtime(e, why, f"3.{minor}", path)


def _python_two(e: Evidence) -> Cause | None:
    match = re.search(
        r"(?:SyntaxError: Missing parentheses in call to '(?:print|exec)'|"
        r"NameError: name '(?:raw_input|unicode|xrange|basestring|unichr|reduce)' is not defined|"
        r"object has no attribute '(?:iteritems|itervalues|iterkeys|has_key)'|"
        r"No module named '(?P<module>urllib2|ConfigParser|Queue|StringIO|cStringIO|cPickle|"
        r"Tkinter|tkMessageBox|tkFileDialog|httplib|urlparse|commands|__builtin__|HTMLParser|"
        r"SocketServer|BaseHTTPServer|SimpleHTTPServer|xmlrpclib|Cookie|cookielib)')",
        e.output,
    )
    where = e.at(match.start()) if match else ""
    if match and match["module"] and not where:
        # The check of the import lines does not say where they are.
        use = e.imports.outside.get(match["module"])
        where = e.facts.tree.spot(e.facts.here.full(use.file), use.line) if use else ""
    if not where:
        return None
    told = re.compile(r"\b(?:python ?2(?:\.\d|\.x)?|pip2)(?![\w.])", re.IGNORECASE)
    said = next((path for path, text in e.facts.recipes.items() if told.search(text)), None)
    if said:
        return Cause(
            "python-two",
            f"It needs Python 2, as {said} says. This check has Python 3 only.",
            "room",
            where=where,
            subject=where.rsplit(":", 1)[0],
        )
    return Cause(
        "python-two",
        f"{where} is written for Python 2, which has been retired since 2020.",
        fix=("Convert the code to Python 3, or say in the README that it needs Python 2.7.",),
        where=where,
        subject=where.rsplit(":", 1)[0],
    )


def _node_runtime(e: Evidence) -> Cause | None:
    current = e.part.runtime.removeprefix("Node ")
    match = re.search(
        r"(?:engine \"node\" is incompatible with this module\. Expected version "
        r"\"(?P<a>[^\"\n]+)\"|"
        r"Required: +\{[^}\n]*\"node\": ?\"(?P<b>[^\"\n]+)\"|"
        r"Expected version: (?P<c>[^\n]+)\n\s*Got: )",
        e.output,
    )
    if match:
        wanted = match["a"] or match["b"] or match["c"]
        major = versions.nearest_node(versions.node_allows(wanted))
        if major is not None:
            named = re.search(r"error (@?[\w./-]+)@[\w.-]+: The engine", e.output)
            who = named[1] if named else "A dependency"
            why = f"{who} does not support Node {current} (it needs {wanted})."
            return _wrong_runtime(e, why, str(major), named[1] if named else "node")
    if "digital envelope routines::unsupported" in e.output:
        why = "The project's build tools are too old for Node 17 and newer."
        return _wrong_runtime(e, why, "16", "openssl")
    if current.isdigit() and (sass := _node_sass(e)) and int(current) > sass[1]:
        why = f"The project's node-sass {sass[0]} is too old for Node {current}."
        return _wrong_runtime(e, why, str(sass[1]), "node-sass")
    for pattern, major in _NODE_ADDITIONS:
        match = re.search(pattern, e.output)
        if match and current.isdigit() and int(current) < major:
            where, name = e.at(match.start()), match["name"]
            place = f"{where} uses {name}" if where else f"The project uses {name}"
            why = f"{place}, which Node {current} does not have yet."
            return _wrong_runtime(e, why, str(major), name)
    return None


def _node_sass(e: Evidence) -> tuple[str, int] | None:
    """The version of node-sass that failed, and the last long-term Node that it supports."""

    if not re.search(
        r"node_modules/node-sass: Command failed|npm (?:ERR!|error) path \S*/node-sass\b|"
        r"node-sass@\S+ postinstall|node_modules/node-sass postinstall|"
        r"Node Sass does not yet support your current environment",
        e.output,
    ):
        return None
    listed_as = dependencies(e.facts.here.json("package.json")).get("node-sass", "")
    match = re.search(r"node-sass@(\d+)\.(\d+)[\w.]*", e.output) or re.search(
        r"(\d+)\.(\d+)[\w.]*", listed_as
    )
    if match is None:
        return None
    release = match[0].removeprefix("node-sass@")
    # Every release supports the Node versions of its time and no later one.
    return release, {4: 14, 5: 14, 6: 16, 7: 16, 8: 18}.get(int(match[1]), 20)


# The first long-term Node version that has something.
_NODE_ADDITIONS: Final[tuple[tuple[str, int], ...]] = (
    (r"ReferenceError: (?P<name>fetch|FormData|Headers|Request|Response) is not defined", 18),
    (r"(?P<name>structuredClone) is not defined", 18),
    (r"ReferenceError: (?P<name>crypto|CustomEvent) is not defined", 20),
    (r"ReferenceError: (?P<name>WebSocket|navigator) is not defined", 22),
    (r"\.(?P<name>findLast|findLastIndex|at) is not a function", 18),
    (r"\.(?P<name>toSorted|toReversed|toSpliced|with) is not a function", 20),
    (r"(?P<name>Object\.groupBy|Map\.groupBy|Promise\.withResolvers) is not a function", 22),
    (r"node: bad option: (?P<name>--test|--env-file\S*)", 20),
    (r"node: bad option: (?P<name>--experimental-strip-types)", 22),
    (r"No such built-in module: (?P<name>node:test)", 20),
    (r"No such built-in module: (?P<name>node:sqlite)", 22),
    (r"Cannot find package '(?P<name>node:test)'", 20),
)


def _rust_runtime(e: Evidence) -> Cause | None:
    current = e.part.runtime.removeprefix("Rust ")
    if re.search(r"#!\[feature\]`? may not be used on the (?:stable|beta) release", e.output):
        why = "The project uses features that only the nightly Rust compiler has."
        return _wrong_runtime(e, why, "nightly", "nightly")
    found = re.findall(r"requires rustc (1\.\d+)", e.output)
    if re.search(r"feature `edition2024` is required", e.output):
        found.append("1.85")
    if not found:
        return None
    wanted = max(found, key=lambda text: int(text.partition(".")[2]))
    name = re.search(r"package `([\w-]+)[^`]*` cannot be built", e.output) or re.search(
        r"^\s+([\w-]+)@[\w.-]+ requires rustc", e.output, re.MULTILINE
    )
    who = name[1] if name else "A dependency"
    why = f"{who} needs Rust {wanted} or newer, and the project uses Rust {current}."
    return _wrong_runtime(e, why, wanted, who)


def _java_beside(e: Evidence) -> Cause | None:
    """A Java version that the build itself asks for, next to the one that runs Gradle."""

    match = re.search(
        r"(?:Cannot find a Java installation|No matching toolchains)[^\n]*languageVersion=(\d+)",
        e.output,
    )
    if match is None:
        return None
    return Cause(
        "runtime-version",
        f"A part of the build needs Java {match[1]}, and the build itself says so.",
        "known",
        subject=f"Java {match[1]} for a part",
        repairs=() if e.local else (Repair("packages", (f"openjdk-{match[1]}-jdk-headless",)),),
    )


def _java_runtime(e: Evidence) -> Cause | None:
    current = e.part.runtime.removeprefix("Java ")
    if e.partly:
        # Most tests ran, so the version is not what stops the others.
        return None
    wanted = None
    if match := re.search(
        r"requires at least JVM runtime version (\d+)|Gradle requires JVM (\d+) or later|"
        r"Run this build using a Java (\d+) or newer JVM",
        e.output,
    ):
        wanted = int(next(value for value in match.groups() if value))
        why = f"The project's build needs Java {wanted}, not Java {current}."
    elif match := re.search(
        r"(?:invalid (?:target|source) release|release version):? (\d+)", e.output
    ):
        wanted = int(match[1])
        why = f"The project needs Java {wanted}, not Java {current}."
    elif match := re.search(r"Source option (\d+) is no longer supported", e.output):
        wanted = 11 if int(match[1]) <= 6 else 17
        why = f"The project is written for Java {match[1]}, which Java {current} cannot build."
    elif match := re.search(r"Unsupported class file major version (\d+)", e.output):
        wanted = max((n for n in versions.JAVA_MAJORS if n < int(match[1]) - 44), default=8)
        why = f"The project's build tools are too old for Java {current}."
    elif match := re.search(
        r"Java \d+ \(\d+\) is not supported by the current version of Byte Buddy which "
        r"officially supports Java (\d+)",
        e.output,
    ):
        wanted = max((n for n in versions.JAVA_MAJORS if n <= int(match[1])), default=8)
        why = f"The library that its tests use for mocks is too old for Java {current}."
    elif match := re.search(
        r"JDK [Vv]ersion:? [\w.+-]+ is not in the allowed range \[?(?:1\.)?(\d+)", e.output
    ):
        wanted = int(match[1])
        why = f"The project's build asks for Java {wanted} or newer, not Java {current}."
    elif match := re.search(r"wrong version (\d+)\.0, should be \d+", e.output):
        wanted = int(match[1]) - 44
        why = f"A dependency needs Java {wanted}, not Java {current}."
    elif match := re.search(
        r"compiled by a more recent version .*?class file version (\d+)", e.output
    ):
        wanted = int(match[1]) - 44
        why = f"A dependency needs Java {wanted}, not Java {current}."
    elif match := re.search(
        r"(?P<newer>JCTree\$JCImport)|IllegalAccessError[^\n]*lombok\.javac|"
        r"lombok\.javac[^\n]*IllegalAccessError|"
        r"Unable to make field private com\.sun\.tools\.javac",
        e.output,
    ):
        # Java 16 closed the door that old releases of Lombok used.
        wanted = 17 if match["newer"] else 11
        why = f"The project's Lombok is too old for Java {current}."
    if wanted is None:
        return None
    number = next((n for n in versions.JAVA_MAJORS if n >= wanted), None)
    if "too old" in why:
        # A document may name an even older one, which people then have.
        older = [n for n in versions.JAVA_MAJORS if n <= wanted]
        number = next((n for n in older if _told_version(e, "Java", str(n))), number)
    return _wrong_runtime(e, why, str(number or ""))


def _ruby_runtime(e: Evidence) -> Cause | None:
    match = re.search(r"Your Ruby version is (\S+), but your Gemfile specified ([^\n]+)", e.output)
    if match is None:
        return None
    return Cause(
        "runtime-version",
        f"The Gemfile asks for Ruby {match[2].strip()}, which is not available here.",
        "room",
        subject=f"Ruby {match[2].strip()}",
    )


def _php_runtime(e: Evidence) -> Cause | None:
    match = re.search(r"(\S+) \S* ?requires php ([^\n]+?) -> your php version \(([\d.]+)", e.output)
    if match is None:
        return None
    allows = versions.php_allows(match[2])
    fitting = [
        line
        for line in versions.PHP_VERSIONS
        if allows(tuple(int(part) for part in line.split(".")))
    ]
    if not fitting:
        return None
    why = f"{match[1]} does not support PHP {match[3]} (it needs {match[2]})."
    return _wrong_runtime(e, why, fitting[-1], match[1])


def _dotnet_runtime(e: Evidence) -> Cause | None:
    match = re.search(r"does not support targeting \.NET (\d+)\.0", e.output) or re.search(
        r"Requested SDK version: (\d+)", e.output
    )
    if match is None:
        return None
    return _wrong_runtime(e, f"The project needs .NET {match[1]}.", match[1])


# --- packages nobody declared ----------------------------------------------------------


def python_repair(e: Evidence, *packages: str) -> tuple[Repair, ...]:
    manager = e.part.manager
    if manager == "pip" or not manager:
        return (Repair("install", ("pip install", *packages)),)
    if manager in {"uv", "poetry", "pdm", "pipenv"}:
        return (Repair("install", ("uv pip install", *packages)),)
    if manager == "conda":
        python = f"{e.part.path[0]}/python"
        return (Repair("install", (f"uv pip install --python {python}", *packages)),)
    return ()


def python_fix(e: Evidence, *packages: str, test: bool) -> str:
    package = " ".join(packages)
    plain = listed([name.strip('"') for name in packages])
    command = {
        "uv": f"uv add {'--dev ' if test else ''}{package}",
        "poetry": f"poetry add {'--group dev ' if test else ''}{package}",
        "pdm": f"pdm add {'-d ' if test else ''}{package}",
        "pipenv": f"pipenv install {'--dev ' if test else ''}{package}",
    }.get(e.part.manager)
    if command:
        return command
    project = Project(e.facts.here)
    lists = (
        project.test_requirements if test and project.test_requirements else project.requirements
    )
    if lists:
        return f"Add {plain} to {e.facts.here.full(lists[0])}."
    if e.part.manager == "conda" and (listing := conda_file(e.facts.here)):
        return f"Add {plain} to {e.facts.here.full(listing)}."
    if project.table:
        quoted = listed([f'"{name.strip(chr(34))}"' for name in packages])
        return f"Add {quoted} to dependencies in pyproject.toml."
    if project.setup_py is not None:
        return f"Add {plain} to install_requires in setup.py."
    if len(packages) > 1:
        return "Write them into a file named requirements.txt, one per line."
    return f"echo {package} >> requirements.txt"


def python_edits(e: Evidence, *packages: str, test: bool) -> tuple[Edit, ...]:
    """The same suggestion for ``worksthere fix``, when no command does it."""

    if e.part.manager in {"uv", "poetry", "pdm", "pipenv", "conda"}:
        return ()
    project = Project(e.facts.here)
    lists = (
        project.test_requirements if test and project.test_requirements else project.requirements
    )
    file = e.facts.here.full(lists[0]) if lists else ""
    if not file and project.table:
        table = e.facts.here.full("pyproject.toml")
        return tuple(Edit("dependency", table, name) for name in packages)
    if not file and len(packages) > 1 and project.setup_py is None:
        file = e.facts.here.full("requirements.txt")
    return tuple(Edit("append", file, name) for name in packages) if file else ()


def _forgotten_list(e: Evidence) -> Cause | None:
    """The list of packages exists, but only on this computer."""

    path = e.facts.here.full("requirements.txt")
    absent = e.facts.absent([path]) if e.part.language == "python" else None
    if absent is None or absent.reason != "left out" or not e.misses:
        return None
    rule = absent.rule
    details = (
        (f"{rule.file or 'Your global git ignore file'} excludes it: {rule.pattern}",)
        if rule is not None
        else ("It exists on this computer only, so nobody else knows which packages to install.",)
    )
    manager = python_repair(e, f"-r {path}")
    return Cause(
        "not-committed",
        f"{path} is not in git.",
        details=details,
        fix=(f"git add {'-f ' if rule else ''}{path}",),
        subject=path,
        repairs=(Repair("files", (absent.actual,)), *manager),
    )


def _told(e: Evidence, package: str, module: str = "") -> tuple[str, str] | None:
    """The package as a document tells people to install it, and the document."""

    for file, text in e.facts.recipes.items():
        for one in installs_in(text, file):
            for name in one.packages:
                fits = module and provides(name, module)
                if fits or normalized(re.split(r"[\[<>=!~@]", name)[0]) == normalized(package):
                    return (package if one.tool == "conda" else name), file
    return None


def _told_together(e: Evidence, causes: list[Cause]) -> Cause | None:
    """One command that installs some of the packages, and with them perhaps the others."""

    if e.part.language != "python":
        return None
    wanted = {normalized(name) for cause in causes for name in cause.subject.split(", ")}
    for file, text in e.facts.recipes.items():
        for one in installs_in(text, file):
            names = {normalized(re.split(r"[\[<>=!~@]", name)[0]) for name in one.packages}
            if one.tool != "pip" or not names & wanted or set(one.packages) & set(e.added):
                continue
            return Cause(
                "not-installed",
                f"Only {file} tells people to install {listed(sorted(names))}.",
                "known",
                where=causes[0].where,
                subject=", ".join(sorted(names)),
                repairs=python_repair(e, *(shlex.quote(name) for name in one.packages)),
            )
    return None


def _build_needs(e: Evidence) -> Cause | None:
    """A package whose setup.py imports another one, which pip keeps away from it."""

    match = re.search(
        r"(?:/pip-build-env-|/builds-v0/)[\s\S]{0,2500}?"
        r"ModuleNotFoundError: No module named '(?P<name>\w+)'",
        e.output,
    )
    if match is None or match["name"] in STANDARD | {"pkg_resources", "setuptools"}:
        return None
    before = e.output[: match.start()]
    named = re.findall(r"^\s*(?:Collecting |× Failed to build `)([\w.-]+)", before, re.MULTILINE)
    who = named[-1] if named else "One of its packages"
    package = package_for(match["name"])
    if e.local or dict(e.part.env).get("UV_NO_BUILD_ISOLATION"):
        return None
    said = next(
        (path for path, text in e.facts.recipes.items() if "--no-build-isolation" in text), None
    )
    return Cause(
        "build-needs",
        f"{who} needs {package} while it is built, "
        + (f"as {said} says." if said else "but does not say so, and pip builds it without."),
        "known" if said else "project",
        fix=(f"pip install {package}", "pip install --no-build-isolation ..."),
        subject=package,
        repairs=(
            *python_repair(e, package, "setuptools", "wheel"),
            # For pip, "no" in the name of the variable already means that it is off.
            Repair("variable", ("PIP_NO_BUILD_ISOLATION=0", "UV_NO_BUILD_ISOLATION=1")),
        ),
    )


def _undeclared(e: Evidence) -> Cause | None:
    waiting: list[Cause] = []
    others: list[Cause] = []
    # One cause may name several packages.
    kinds = {"undeclared", "not-installed"}
    known = {name for kind, names in e.known if kind in kinds for name in names.split(", ")}
    for miss in e.misses:
        absent = e.facts.absent(e.candidates(miss))
        if absent is not None and absent.reason in {"left out", "case", "submodule"}:
            # It belongs to the project, so no package can provide it.
            continue
        reader = _READERS.get(miss.kind)
        cause = reader(e, miss) if reader is not None else None
        if cause is None or cause.key in e.known:
            continue
        if cause.id != "undeclared":
            others.append(cause)
        elif cause.subject not in known:
            waiting.append(cause)
    if waiting and e.part.language == "java":
        # What another program brings along may bring the rest, too.
        others.sort(key=lambda cause: cause.id != "other-program")
        if others and others[0].id == "other-program":
            return others[0]
    if waiting and e.part.language == "python" and (cause := _other_list(e, waiting[0])):
        return cause
    if waiting and (cause := _told_together(e, [*others, *waiting])):
        return cause
    if len(waiting) > 1 and e.step.name == "imports":
        return _excused(e, _several(e, waiting))
    if waiting and e.part.language == "python":
        return _excused(e, waiting[0])
    return next(iter([*waiting, *others]), None)


def _other_list(e: Evidence, cause: Cause) -> Cause | None:
    """Another list of packages in the project, which may bring along what is missing."""

    user = re.sub(r":\d+$| cell \[\d+\]$", "", cause.where)
    here = e.facts.here
    used = " ".join([*(step.command for step in e.part.steps), *e.added, *e.unknown])
    for name in here.match("*requirements*.txt", "requirements/*.txt"):
        folder = posixpath.dirname(name)
        near = folder in {"", "requirements", "docs"} or here.full(user).startswith(f"{folder}/")
        if not near or name in used or re.search(r"constraint|gpu|cuda|freeze|lock", name):
            continue
        path = here.full(name)
        return Cause(
            "other-list",
            f"{path} lists more packages, and {cause.where or 'the project'} needs them.",
            "known",
            where=cause.where,
            subject=path,
            repairs=python_repair(e, f"-r {shlex.quote(name)}"),
        )
    return None


# Google Colab has these before anybody installs something.
_IN_COLAB: Final[frozenset[str]] = frozenset(
    """beautifulsoup4 datasets h5py ipython ipywidgets keras lightgbm matplotlib nbformat networkx
    nltk numpy opencv-python pandas pillow plotly requests scikit-image scikit-learn scipy seaborn
    spacy statsmodels sympy tensorflow torch torchaudio torchvision tqdm transformers
    xgboost""".split()
)


def _excused(e: Evidence, cause: Cause) -> Cause:
    """Nobody lists the packages, but the project says where people get them."""

    names = cause.subject.split(", ")
    elsewhere = e.facts.environment_elsewhere
    if elsewhere is not None:
        headline = f"{elsewhere} says that the environment is that of another project. "
        headline += f"Installed here: {listed(names)}."
    elif (
        e.facts.for_colab
        and {normalized(name) for name in names} <= _IN_COLAB
        # A program beside the notebooks runs somewhere else.
        and ".py" not in " ".join((cause.where, *cause.details))
    ):
        headline = f"Its notebooks run in Google Colab, which already has {listed(names)}."
    elif not Project(e.facts.here).declared() and (image := e.facts.docker_environment):
        headline = f"The project runs in the container of {image}. "
        headline += f"Installed here: {listed(names)}."
    else:
        return cause
    return replace(
        cause, id="not-installed", headline=headline, fault="known", details=(), fix=(), edits=()
    )


def _several(e: Evidence, causes: list[Cause]) -> Cause:
    """Every package that nobody declared, as one thing to do."""

    names = [cause.subject for cause in causes]
    project = Project(e.facts.here)
    if project.declared():
        headline = f"The project imports {listed(names)}, but does not declare them."
    else:
        headline = f"Nothing says which packages the project needs: {listed(names)}."
    users: dict[str, list[str]] = {}
    for cause in causes:
        file = re.sub(r":\d+$| cell \[\d+\]$", "", cause.where)
        users.setdefault(file, []).append(cause.subject)
    details = [f"{file} imports {listed(own)}." for file, own in users.items() if file]
    if len(users) == 1:
        details = [f"{file} imports them." for file in users if file]
    return Cause(
        "undeclared",
        headline,
        details=tuple(details[:4]),
        fix=(python_fix(e, *names, test=False),),
        edits=python_edits(e, *names, test=False),
        where=causes[0].where,
        subject=", ".join(names),
        repairs=python_repair(e, *names),
    )


# Names that people give to their own files.  PyPI has packages with these names too, and
# none of them is what the project means.
_OWN_NAMES: Final[frozenset[str]] = frozenset(
    """api app base bot classes client common config configs configuration const constants core
    database db definitions forms func funcs function functions game globals helper helpers lib
    libs local logger main misc model models module modules my_module mylib params parameters
    player preprocess preprocessing routes schema schemas script scripts secret secrets_ server
    service services settings src test tests tool tools train trainer util utilities utility utils
    utils2 variables views window""".split()
)


def _cloned_beside(e: Evidence) -> tuple[str, str] | None:
    """Another repository that people have to clone too, and the document that says so."""

    for file, text in e.facts.documents.items():
        found = re.findall(r"git clone (?:-\S+ (?:\d+ )?)*(\S+)", text)
        names = [
            posixpath.basename(address.rstrip("/`'\"")).removesuffix(".git") for address in found
        ]
        others = [name for name in dict.fromkeys(names) if name and "<" not in name]
        own = e.facts.tree.name.rstrip("/").rpartition("/")[2].lower()
        if own in {name.lower() for name in others} or len(set(names)) > len(others):
            others = [name for name in others if name.lower() != own]
        else:
            # The first one is this project under an older name.
            others = others[1:]
        if others:
            return others[0], file
    return None


def _own_module(e: Evidence, miss: Miss, reason: str) -> Cause:
    where = e.where(miss)
    top = miss.name.split(".", 1)[0]
    if beside := _cloned_beside(e):
        name, file = beside
        return Cause(
            "other-program",
            f"{where or 'The project'} imports {miss.name}. {file} tells people to clone {name} "
            "too, and this check does not have it.",
            "room",
            where=where,
            subject=top,
        )
    return Cause(
        "missing-file",
        f"{where or 'The project'} imports {miss.name}, {reason}.",
        details=("It may be a file that only its author has.",),
        fix=(f"Add {top}.py to the project, or say in the README where it comes from.",),
        where=where,
        subject=top,
    )


def _from_github(e: Evidence, module: str, where: str) -> Cause | None:
    """A library that a document tells people to get from GitHub and not from PyPI."""

    name = re.sub(r"[-_.]", "[-_.]?", re.escape(module))
    link = re.compile(
        rf"(?:git clone (?:-\S+ (?:\d+ )?)*|git\+)(https://github\.com/[\w.-]+/{name})(?:\.git)?"
        r"(?![\w-])",
        re.IGNORECASE,
    )
    for file, text in e.facts.recipes.items():
        match = link.search(text)
        if match and f"git+{match[1]}" not in {*e.added, *e.unknown}:
            return Cause(
                "not-installed",
                f"{where or 'The project'} imports {module}, which people get from {match[1]}, "
                f"as {file} says.",
                "known",
                where=where,
                subject=module,
                repairs=python_repair(e, f"git+{match[1]}"),
            )
    return None


def _undeclared_python(e: Evidence, miss: Miss) -> Cause | None:
    top = miss.name.split(".", 1)[0]
    if top in STANDARD or top.startswith("_") or e.part.language != "python":
        return _windows_module(e, miss) if top in _WINDOWS_MODULES else None
    if top in _WINDOWS_MODULES:
        return _windows_module(e, miss)
    if top in HOSTS:
        where = e.where(miss)
        return Cause(
            "other-program",
            f"{where or 'The project'} imports {top}, which only {host_of(top)} has.",
            "room",
            where=where,
            subject=top,
        )
    folder = e.facts.here
    if any(folder.has(f"{root}{top}{end}") for root in ("", "src/") for end in ("", ".py")):
        return None
    root = root_of(miss.name)
    if root == miss.name and "." not in root:
        # "No module named 'google'" does not say which of its packages is needed.
        root = next((name for name in e.imports.outside if name.startswith(f"{root}.")), root)
    package = package_for(root)
    declared = Project(folder).declared()
    where = e.where(miss)
    place = declared.get(normalized(package)) or declared.get(normalized(top))
    if not place:
        if cause := _from_github(e, root, where) or _declared_nearer(e, package, where):
            return cause
        if cause := _notebook_installs(e, root, where):
            return cause
        if package in e.added and "." in miss.name:
            return _other_package(e, miss, package, miss.name.split(".", 1)[1])
        if package in e.unknown:
            return _own_module(e, miss, "which is neither in the project nor on PyPI")
        if top.lower() in _OWN_NAMES:
            return _own_module(e, miss, "which is not in the project")
    verb = "imports" if _imports_itself(e, root, where) else "needs"
    return _python_package(e, package, root, place, where, f"{where or 'A dependency'} {verb}")


def _declared_nearer(e: Evidence, package: str, where: str) -> Cause | None:
    """A file of a smaller project inside this one, which has a list of its own."""

    folder = posixpath.dirname(re.sub(r"(?::\d+| cell \[\d+\])$", "", where))
    while folder and folder != e.facts.folder:
        place = Project(Folder(e.facts.tree, folder)).declared().get(normalized(package))
        if place:
            return Cause(
                "not-installed",
                f"{where} needs {package}, which {place} in {folder} installs.",
                "known",
                where=where,
                subject=package,
                repairs=python_repair(e, package),
            )
        folder = posixpath.dirname(folder)
    return None


def _notebook_installs(e: Evidence, module: str, where: str) -> Cause | None:
    """A notebook whose own cells install a package, which has another name than the module."""

    path = re.sub(r"(?::\d+| cell \[\d+\])$", "", where)
    notebook = e.facts.tree.notebook(path) if path.endswith(".ipynb") else None
    names = sorted(notebook.installed - e.added - e.unknown) if notebook is not None else []
    names = [name for name in names if re.fullmatch(r"[A-Za-z][\w.-]*", name)]
    if not names or any(normalized(name) == normalized(package_for(module)) for name in names):
        return None
    return Cause(
        "not-installed",
        f"{where} imports {module}, and the notebook itself installs {listed(names[:3])}.",
        "known",
        where=where,
        subject=module,
        repairs=python_repair(e, *names[:3]),
    )


def _imports_itself(e: Evidence, module: str, where: str) -> bool:
    """Whether the project imports a module, and not only one of its libraries."""

    path, _, number = where.rpartition(":")
    lines = (e.facts.tree.text(path) or "").splitlines() if number.isdigit() else []
    line = lines[int(number) - 1] if lines and int(number) <= len(lines) else module
    return module in e.imports.outside or module.split(".")[0] in line


def _python_package(
    e: Evidence, package: str, module: str, place: str | None, where: str, user: str
) -> Cause | None:
    """A package that is not installed: nobody declares it, or only a document names it."""

    test = bool(re.search(r"(?:^|/)(?:tests?|conftest)", where))
    if place and re.search(r"extra$|group$|\.txt$|tox\.ini", place):
        asked = package
        if place.endswith(".txt"):
            asked = Project(e.facts.here).line_of(place, normalized(package))
        return Cause(
            "not-installed",
            f"{where or 'The project'} needs {package}, which only {place} installs.",
            "known",
            where=where,
            subject=package,
            repairs=python_repair(e, shlex.quote(asked)),
        )
    if place:
        return None
    told = _told(e, package, module)
    if told is not None and told[0] not in e.added:
        name, file = told
        return Cause(
            "not-installed",
            f"{user} {module}, and only {file} tells people to install it.",
            "known",
            where=where,
            subject=package,
            repairs=python_repair(e, f'"{name}"' if re.search(r"[^\w.-]", name) else name),
        )
    return Cause(
        "undeclared",
        f"{user} {module}, but the project does not declare it.",
        details=()
        if normalized(package) == normalized(module)
        else (f"Its package is {package}.",),
        fix=(python_fix(e, f'"{package}"' if "[" in package else package, test=test),),
        edits=python_edits(e, package, test=test),
        where=where,
        subject=package,
        repairs=python_repair(e, package),
    )


def _undeclared_program(e: Evidence, miss: Miss) -> Cause | None:
    """A program that a package would bring, such as uvicorn or nodemon."""

    if e.part.language == "node":
        return _node_program(e, miss.name)
    package = package_of_program(miss.name) if e.part.language == "python" else None
    if package is None:
        return None
    declared = Project(e.facts.here).declared()
    place = declared.get(normalized(package.split("[")[0]))
    source = e.facts.here.full(e.step.source) if e.facts.here.has(e.step.source) else ""
    user = "The program is started with" if e.step.name == "start" else f"{source or 'It'} runs"
    return _python_package(e, package, miss.name, place, "", user)


def _node_program(e: Evidence, name: str) -> Cause | None:
    package = package_of_script(name)
    manifest = e.facts.here.full("package.json")
    if package is None or manifest not in e.facts.tree.entries:
        return None
    here = e.facts.here.json("package.json")
    if package in dependencies(here) or package in dependencies(
        Folder(e.facts.tree).json("package.json")
    ):
        return None
    if cause := _prefixes(e, package):
        return cause
    its = "it" if package == name else f"its package {package}"
    told = _told(e, package)
    return Cause(
        "not-installed" if told else "undeclared",
        f"{manifest} runs {name}, and only {told[1]} tells people to install it."
        if told
        else f"{manifest} runs {name}, but does not list {its}.",
        "known" if told else "project",
        details=() if told else ("It works for you because you installed it globally.",),
        fix=(_node_install(e, package, dev=True),),
        where=manifest,
        subject=package,
        repairs=_node_repair(e, package),
    )


# What libraries say when another package is needed for one of their functions.
_HINTS: Final = re.compile(
    "|".join(
        (
            r"[Uu]se pip or conda to install (?:the )?(?P<a>[\w.-]+?)(?: package)?\.?(?:\s|$)",
            r"requires? (?:the )?[\"'`]?(?P<b>[\w.-]+)[\"'`]?(?: package)? to be installed",
            r"requires the (?P<c>\w+) library but it was not found",
            r"requires (?P<d>[\w.-]+?)(?:[<>=~!]+[\w.]+)? but it is not installed",
            r"because (?P<e>Pillow) is not installed",
            r"Error loading (?P<f>psycopg2|MySQLdb)",
            r"(?P<g>\w+) (?:is required for plotting|needs to be installed)",
            r"pip3? install (?:(?:-U|--upgrade|--user) )?[\"'`]?"
            r"(?P<h>[A-Za-z][\w.-]*(?:\[[\w,-]+\])?)",
        )
    )
)
_HINT_NAMES: Final[dict[str, str]] = {
    "MySQLdb": "mysqlclient",
    "psycopg2": "psycopg2-binary",
    "PyTorch": "torch",
}


def _optional(e: Evidence) -> Cause | None:
    """A library that says which other package it needs."""

    if e.part.language != "python" or e.partly:
        return None
    declared = Project(e.facts.here).declared()
    for error in re.finditer(
        r"^(?:E +)?(?:[\w.]+\.)?(?:\w*(?:Error|Exception|NotInstalled)|ImproperlyConfigured)\b",
        e.output,
        re.MULTILINE,
    ):
        match = _HINTS.search(e.output, error.start(), error.start() + 900)
        if match is None:
            continue
        said = next(value for value in match.groups() if value)
        package = _HINT_NAMES.get(said, PACKAGE_NAMES.get(said, said))
        plain = normalized(package.split("[")[0])
        if plain in {"pip", "setuptools", "requirements-txt"} or plain in map(normalized, e.added):
            continue
        where = e.at(error.start())
        if normalized(package) in map(normalized, e.unknown):
            continue
        place = declared.get(plain) if "[" not in package else None
        cause = _python_package(
            e, package, package, place, where, f"{where or 'A dependency'} needs"
        )
        if cause is not None and cause.key not in e.known:
            return cause
    return None


def _wrong_package(e: Evidence, miss: Miss) -> Cause | None:
    """The package that was added has the right name and the wrong content."""

    package, _, name = miss.name.rpartition(".")
    if package_for(package.split(".", 1)[0]) not in e.added:
        return None
    return _other_package(e, miss, package, name)


def _other_package(e: Evidence, miss: Miss, package: str, name: str) -> Cause:
    """PyPI has a package of this name, and it is not what the project uses."""

    cause = _own_module(e, miss, f"but the package {package} on PyPI has no {name}")
    detail = f"An older version of {package} may have had it, or it is a file of the author."
    return replace(cause, details=(detail,))


def _language_data(e: Evidence) -> Cause | None:
    """Models and word lists that spaCy, NLTK and TextBlob download separately."""

    match = re.search(
        r"Can't find model '(?P<spacy>[a-z]{2}_\w+)'|"
        r"Resource \W*(?:\[\d+m)?(?P<nltk>[\w-]+)\S* not found\.\s+Please use the NLTK|"
        r"(?P<textblob>MissingCorpusError)|python -m textblob\.download_corpora",
        e.output,
    )
    if match is None:
        return None
    if match["spacy"]:
        what, command = f"the spaCy model {match['spacy']}", f"spacy download {match['spacy']}"
        said = e.facts.documented("spacy download", match["spacy"])
    elif match["nltk"]:
        what, command = f"the NLTK data {match['nltk']}", f"nltk.downloader {match['nltk']}"
        said = e.facts.documented("nltk.download", "nltk.downloader")
    else:
        what, command = "the word lists of TextBlob", "textblob.download_corpora"
        said = e.facts.documented("textblob.download_corpora")
    where = e.at(match.start())
    runner = re.match(r"(?:uv|poetry|pdm|pipenv) run ", e.step.command)
    run = f"{runner[0] if runner else ''}python -m {command}"
    if e.part.manager == "uv" and match["spacy"]:
        # spaCy installs its models with pip, which uv leaves out.
        run = f"uv pip install pip && {run}"
    rest = f"as {said} says" if said else "and nothing tells people to download it"
    return Cause(
        "language-data",
        f"{where or 'It'} needs {what}, {rest}.",
        "known" if said else "project",
        fix=(f"Mention it in the README: python -m {command}",),
        where=where,
        subject=what,
        repairs=(Repair("run", (run,)),),
    )


_WINDOWS_MODULES: Final[frozenset[str]] = frozenset(
    "winreg _winreg msvcrt winsound _winapi win32api win32con win32gui win32com pythoncom".split()
)


def _for_windows(where: str, uses: str, said: str, name: str) -> Cause:
    """Nobody expects this to work elsewhere, so the clean room is the wrong place."""

    return Cause(
        "windows-only",
        f"{where or 'It'} {uses}. The project is made for Windows, and the clean room runs Linux.",
        "known",
        (f"{said} shows that it is for Windows.",),
        where=where,
        subject=name,
    )


def _windows_module(e: Evidence, miss: Miss) -> Cause:
    where = e.where(miss)
    said = e.facts.windows_only
    if said:
        return _for_windows(where, f"imports {miss.name}", said, miss.name)
    return Cause(
        "windows-only",
        f"{where or 'The project'} imports {miss.name}, which only exists on Windows.",
        "known" if e.facts.documented("Windows") and not where else "project",
        fix=("Use a module that every system has, or say in the README that it needs Windows.",),
        where=where,
        subject=miss.name,
    )


def _undeclared_node(e: Evidence, miss: Miss) -> Cause | None:
    name = miss.name
    if name.startswith((".", "/", "node:", "file:", "@/", "~/", "#")) or e.part.language != "node":
        return None
    parts = name.split("/")
    package = "/".join(parts[:2]) if name.startswith("@") else parts[0]
    if not re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", package) or package in _NODE_MODULES:
        return None
    where = e.where(miss)
    tree = e.facts.tree
    folders = {e.part.folder, "."}
    folder = posixpath.dirname(where.rsplit(":", 1)[0])
    while folder:
        folders.add(folder)
        folder = posixpath.dirname(folder)
    declared: set[str] = set()
    for item in folders:
        declared |= set(dependencies(Folder(tree, item).json("package.json")))
    own = {
        Folder(tree, posixpath.dirname(path) or ".").json("package.json").get("name")
        for path in tree.entries
        if path.endswith("package.json") and path.count("/") <= 3
    }
    if package in declared:
        return _apart(e, package, where)
    if package in own or not where:
        return None
    dev = bool(re.search(r"(?:^|/)(?:tests?|__tests__|spec)/|\.(?:test|spec|config)\.", where))
    return Cause(
        "undeclared",
        f"{where} imports {package}, but package.json does not list it.",
        details=("It may work for you because another package happened to install it.",),
        fix=(_node_install(e, package, dev=dev),),
        where=where,
        subject=package,
        repairs=_node_repair(e, package),
    )


def _apart(e: Evidence, package: str, where: str) -> Cause | None:
    """The file belongs to a folder with a package.json of its own, which has to be installed."""

    here = e.facts.here
    if here.json("package.json").get("workspaces") or here.first("pnpm-workspace.yaml"):
        return None
    folder = posixpath.dirname(where.rsplit(":", 1)[0])
    while folder and folder != e.part.folder:
        inner = Folder(e.facts.tree, folder)
        if package in dependencies(inner.json("package.json")):
            manager = manager_of(inner)[0]
            return Cause(
                "not-installed",
                f"{folder} has packages of its own, which have to be installed there too.",
                "known",
                where=where,
                subject=folder,
                repairs=(Repair("project", (f"cd {shlex.quote(folder)} && {manager} install",)),),
            )
        folder = posixpath.dirname(folder)
    return None


def _prefixes(e: Evidence, package: str) -> Cause | None:
    """Scripts of folders that have packages of their own: "npm run build --prefix docs"."""

    named = re.findall(
        r"(?:--prefix|--cwd|-C|--dir|\bcd)[ =](?:\./)?([\w./-]+)(?= |$)", e.output, re.MULTILINE
    )
    lists = {
        folder.rstrip("/"): dependencies(e.facts.here.json(f"{folder.rstrip('/')}/package.json"))
        for folder in dict.fromkeys(named)
        if ".." not in folder
    }
    if not any(package in names for names in lists.values()):
        return None
    folders = [folder for folder, names in lists.items() if names]
    several = len(folders) > 1
    return Cause(
        "not-installed",
        f"{listed(folders)} {'have' if several else 'has'} packages of "
        f"{'their' if several else 'its'} own, which have to be installed there too.",
        "known",
        subject=", ".join(folders),
        repairs=(
            Repair(
                "project",
                tuple(
                    f"cd {shlex.quote(e.facts.here.full(folder))} && "
                    f"{manager_of(Folder(e.facts.tree, e.facts.here.full(folder)))[0]} install"
                    for folder in folders
                ),
            ),
        ),
    )


def _node_install(e: Evidence, package: str, *, dev: bool) -> str:
    manager = manager_of(e.facts.here)[0]
    flag = {"npm": " --save-dev", "yarn": " --dev", "pnpm": " --save-dev", "bun": " --dev"}
    verb = "install" if manager == "npm" else "add"
    return f"{manager} {verb}{flag[manager] if dev else ''} {package}"


def _node_repair(e: Evidence, package: str) -> tuple[Repair, ...]:
    manager = manager_of(e.facts.here)[0]
    if manager == "npm":
        return (Repair("run", (f"npm install --no-save --no-package-lock {package}",)),)
    return (Repair("run", (f"{manager} add {package}",)),)


_NODE_MODULES: Final[frozenset[str]] = frozenset(
    """assert async_hooks buffer child_process cluster console constants crypto dgram dns domain
    events fs http http2 https inspector module net os path perf_hooks process punycode querystring
    readline repl stream string_decoder sys timers tls trace_events tty url util v8 vm wasi
    worker_threads zlib""".split()
)


def _undeclared_go(e: Evidence, miss: Miss) -> Cause | None:
    text = e.facts.here.text("go.mod") or ""
    own = re.search(r"^module\s+(\S+)", text, re.MULTILINE)
    where = e.where(miss)
    if own and miss.name.startswith(own[1] + "/"):
        inner = posixpath.normpath(posixpath.join(e.part.folder, miss.name[len(own[1]) + 1 :]))
        from .causes import missing_folder

        return missing_folder(e, miss, inner)
    if "." not in miss.name.split("/", 1)[0]:
        return None
    return Cause(
        "undeclared",
        f"{where or 'The project'} imports {miss.name}, but go.mod does not list it.",
        fix=("go mod tidy",),
        where=where,
        subject=miss.name,
        repairs=(Repair("run", ("go mod tidy",)),),
    )


def _undeclared_rust(e: Evidence, miss: Miss) -> Cause | None:
    name = miss.name
    manifest = e.facts.here.toml("Cargo.toml")
    tables = [manifest.get(key) for key in ("dependencies", "dev-dependencies")]
    listed = {normalized(item) for table in tables if isinstance(table, dict) for item in table}
    where = e.where(miss)
    if normalized(name) in listed or name in {"crate", "self", "super", "std", "core"} or not where:
        return None
    return Cause(
        "undeclared",
        f"{where} uses {name}, but Cargo.toml does not list it.",
        fix=(f"cargo add {name}",),
        where=where,
        subject=name,
        repairs=(Repair("run", (f"cargo add {name}",)),),
    )


def _undeclared_java(e: Evidence, miss: Miss) -> Cause | None:
    folder = miss.name.replace(".", "/")
    if miss.name[:1].isupper():
        # "package Outer does not exist" is about a class, which another miss explains.
        return None
    if any(item.endswith("/" + folder) or item == folder for item in e.facts.tree.folders):
        return None
    where = e.where(miss)
    file = e.manifest("pom.xml", "build.gradle.kts", "build.gradle")
    text = (e.facts.tree.text(file) or "").lower()
    if miss.name.startswith("net.minecraft."):
        return Cause(
            "other-program",
            f"{where or 'The project'} uses {miss.name}, which another step of its build makes "
            "from Minecraft. This check did not run that step.",
            "room",
            where=where,
            subject="net.minecraft",
        )
    parts = [part for part in miss.name.split(".")[:3] if len(part) > 4]
    if re.search(r"\bfiles\(\s*\w+\s*\)", text) and any(part in text for part in parts):
        # implementation(files(jarOfTheGame))
        return Cause(
            "other-program",
            f"{where or 'The project'} uses {miss.name}, which {file} takes from a program on "
            "the computer. This check does not have it.",
            "room",
            where=where,
            subject=miss.name,
        )
    return Cause(
        "undeclared",
        f"{where or 'The project'} uses {miss.name}, but {file} has no dependency with it.",
        fix=(f"Add the library that contains {miss.name} to {file}.",),
        where=where,
        subject=miss.name,
    )


def _undeclared_ruby(e: Evidence, miss: Miss) -> Cause | None:
    name = miss.name.split("/", 1)[0]
    if miss.name.startswith((".", "/")) or name in (e.facts.here.text("Gemfile") or ""):
        return None
    where = e.where(miss)
    former = name in {"csv", "base64", "bigdecimal", "mutex_m", "observer", "drb", "getoptlong"}
    return Cause(
        "undeclared",
        f"{where or 'A dependency'} requires {miss.name}, but the Gemfile does not list it.",
        details=("Ruby 3.4 no longer contains it.",) if former else (),
        fix=(f"bundle add {name}",),
        where=where,
        subject=name,
        repairs=(Repair("run", (f"bundle add {name}",)),),
    )


_READERS: Final[dict[str, Callable[[Evidence, Miss], Cause | None]]] = {
    "python": _undeclared_python,
    "python-name": _wrong_package,
    "node": _undeclared_node,
    "program": _undeclared_program,
    "go": _undeclared_go,
    "rust": _undeclared_rust,
    "java": _undeclared_java,
    "ruby": _undeclared_ruby,
}


def _php_extension(e: Evidence) -> Cause | None:
    """Composer says exactly which extension of PHP a package needs."""

    if e.part.language != "php":
        return None
    match = re.search(
        r"(?P<who>[\w./-]+)(?:\[[^\]\n]*\]| \S+)? requires? ext-(?P<name>\w+) \S+ -> it is missing",
        e.output,
    )
    if match is None:
        return None
    names = sorted(set(re.findall(r"requires? ext-(\w+) \S+ -> it is missing", e.output)))
    return Cause(
        "system-package",
        f"{match['who']} needs {listed(names)}, which PHP has as an extension.",
        "known",
        ("Composer tells people the same.",),
        subject=f"ext-{', ext-'.join(names)}",
        repairs=()
        if e.local
        else (Repair("admin", (f"install-php-extensions {' '.join(names)}",)),),
    )


# Libraries that are loaded while the program runs, and what is said when they are missing.
_SAID_LIBRARIES: Final[tuple[tuple[str, str, str], ...]] = (
    (r"[Uu]nable to find libclang", "the library libclang", "libclang-dev"),
    (r"GL ES 2\.0 library not found", "the library libGLESv2", "libgles2"),
)


def _said_library(e: Evidence) -> Cause | None:
    for pattern, what, package in _SAID_LIBRARIES:
        match = re.search(pattern, e.output)
        if match and package not in e.unknown and ("system-package", package) not in e.known:
            return _system_cause(e, Miss("library", package, match.start()), what, package)
    match = re.search(
        r"\bGD extension (?:is )?not installed|undefined function image\w+\(\)", e.output
    )
    if match and e.part.language == "php":
        return Cause(
            "system-package",
            "It needs gd, which PHP has as an extension, and nothing asks for it.",
            details=("Composer checks it when composer.json lists ext-gd.",),
            fix=("composer require ext-gd",),
            subject="ext-gd",
            repairs=() if e.local else (Repair("admin", ("install-php-extensions gd",)),),
        )
    return None


def _next_lint(e: Evidence) -> Cause | None:
    """Next.js stops a build when ESLint finds an error."""

    match = re.search(
        r"^Failed to compile\.\s*\n(?:[^\n]*\n)*?\./(?P<file>\S+)\n"
        r"(?:\d+:\d+  Warning: [^\n]*\n)*(?P<line>\d+):\d+  Error: (?P<text>[^\n]+?)"
        r"  (?P<rule>@?[\w/-]+)$",
        e.output,
        re.MULTILINE,
    )
    if match is None or "next build" not in e.output:
        return None
    where = f"{e.facts.here.full(match['file'])}:{match['line']}"
    return Cause(
        "compile-error",
        f"{where} breaks the ESLint rule {match['rule']}, and next build stops there.",
        details=(match["text"].strip(),),
        fix=("Change that line. To see all of them: npx next lint",),
        where=where,
        subject=match["rule"],
    )


def _audit(e: Evidence) -> Cause | None:
    """A build that stops when a weakness was found in one of its packages."""

    found = re.search(r"^# npm audit report\n+(?P<name>\S+)", e.output, re.MULTILINE)
    if found is None or "vulnerabilities" not in e.output:
        return None
    file = e.facts.here.full("package.json")
    scripts = e.facts.here.json("package.json").get("scripts")
    texts = scripts.items() if isinstance(scripts, dict) else ()
    script = next((name for name, text in texts if "npm audit" in str(text)), None)
    if script is None or re.search(r"^npm (?:error|ERR!)", e.output, re.MULTILINE):
        return None
    return Cause(
        "audit",
        f'The script "{script}" in {file} runs npm audit, and that now fails because of '
        f"{found['name']}.",
        details=("It fails again each time that somebody reports a weakness in a package.",),
        fix=("npm audit fix", "Run npm audit in a workflow, and not in the build."),
        where=file,
        subject=found["name"],
    )


def _tool_version(e: Evidence) -> Cause | None:
    """A tool that is too new or too old for the project, which says so itself."""

    match = re.search(r"Required uv version `[>=~^]*([\d.]+)[^`]*` does not match", e.output)
    if match:
        return Cause(
            "room-version",
            f"It needs uv {match[1]} or newer, and the clean room has an older one.",
            "room",
            subject="uv",
            repairs=()
            if e.local
            else (Repair("admin", (f"pip install --break-system-packages uv=={match[1]}",)),),
        )
    match = re.search(r"Versions Gradle (\d+)\.0 and newer are not supported", e.output)
    if match:
        return Cause(
            "room-version",
            f"Its build works only with Gradle {int(match[1]) - 1} and older, and it brings no "
            "Gradle wrapper with the right version.",
            details=(f"This check has Gradle {match[1]} or newer.",),
            fix=("Add the wrapper: gradle wrapper --gradle-version " + str(int(match[1]) - 1),),
            subject="gradle",
        )
    if e.facts.folder != "." and re.search(r"^\.git can't be found", e.output, re.MULTILINE):
        path = e.facts.here.full("package.json")
        return Cause(
            "git-hooks",
            f"{path} runs husky install, which fails in every folder that is not the top of the "
            "repository.",
            details=("Since version 9, husky only warns about it.",),
            fix=("npm install --save-dev husky@latest", "npm pkg set scripts.prepare=husky"),
            where=path,
            subject="husky",
            repairs=(Repair("variable", ("HUSKY=0",)),),
        )
    match = re.search(r"SyntaxError: [^\n]*? in (?P<path>\S*yarn\.lock)\b", e.output)
    if match:
        path = relative(match["path"], e.project)
        return Cause(
            "lockfile",
            f"{path} is damaged, so Yarn cannot read it.",
            fix=(f"Delete {path} and run: yarn install",),
            where=path,
            subject=path,
        )
    return None


def _go_sum(e: Evidence) -> Cause | None:
    match = re.search(r"missing go\.sum entry|updates to go\.(?:mod|sum) needed", e.output)
    if match is None:
        return None
    return Cause(
        "lockfile",
        "go.sum does not match go.mod.",
        fix=("go mod tidy",),
        where="go.sum",
        subject="go.sum",
        repairs=(Repair("run", ("go mod tidy",)),),
    )


# --- system packages -------------------------------------------------------------------

# Every computer used for programming has these, or gets them without being told.
_ORDINARY: Final[frozenset[str]] = frozenset(
    """bash bc bzip2 clang cmake curl file findutils gawk g++ gcc git gnupg iproute2 jq less locales
    lsb-release lsof m4 make net-tools ninja-build openssh-client openssl patch perl pkg-config
    procps python3 python3-dev rsync sudo time tree unzip vim wget which xz-utils zip zstd
    debianutils iputils-ping linux-libc-dev""".split()
)


# "-lws2_32"
_WINDOWS_LIBRARIES: Final[frozenset[str]] = frozenset(
    """ws2_32 mswsock wsock32 user32 gdi32 kernel32 advapi32 shell32 ole32 oleaut32 opengl32 winmm
    iphlpapi bcrypt crypt32 comdlg32 comctl32 shlwapi psapi dwmapi d3d9 d3d11 d3d12 dxgi""".split()
)


def _system(e: Evidence) -> Cause | None:
    for miss in e.misses:
        package = None
        name = miss.name
        if miss.kind == "header":
            package = header_package(name)
            what = name
            if posixpath.basename(name) in {
                "windows.h",
                "conio.h",
                "winsock2.h",
                "direct.h",
                "io.h",
            }:
                if said := e.facts.windows_only:
                    return _for_windows(e.where(miss), f"includes {name}", said, name)
                return Cause(
                    "windows-only",
                    f"{e.where(miss) or 'It'} includes {name}, which only exists on Windows.",
                    fix=("Use standard functions, or say in the README that it needs Windows.",),
                    where=e.where(miss),
                    subject=name,
                )
        elif miss.kind == "library":
            package, what = library_package(name), name
        elif miss.kind == "linker" and name.lower() in _WINDOWS_LIBRARIES:
            uses = f"is linked with {name}, which only Windows has"
            if said := e.facts.windows_only:
                return _for_windows("It", uses, said, name)
            return Cause(
                "windows-only",
                f"The program {uses}.",
                fix=("Link it for Windows only, or say in the README that it needs Windows.",),
                subject=name,
            )
        elif miss.kind == "linker":
            package, what = linker_package(name), f"the library {name}"
        elif miss.kind == "config":
            package, what = pkg_config_package(name), f"the library {name}"
        elif miss.kind == "program" or miss.kind == "file" and "/" not in name:
            package, what = program_package(name), f"the program {name}"
        else:
            continue
        if package is None or package in e.unknown:
            continue
        cause = _system_cause(e, miss, what, package)
        if cause.key not in e.known:
            return cause
    return None


def _cmake_modules(e: Evidence) -> Cause | None:
    """C++20 with a recent CMake, which then needs Ninja instead of make."""

    if "has C++ sources that may use modules, but" not in " ".join(e.output.split()):
        return None
    said = e.facts.documented("ninja", "Ninja")
    again = f"cmake -S . -B build -G Ninja{'' if e.local else ' --fresh'}"
    return Cause(
        "generator",
        "It uses C++20, and CMake 3.28 and newer can build that with Ninja only, not with make"
        + (f", as {said} says." if said else "."),
        "known" if said else "project",
        details=("C++ modules also need GCC 14 or Clang 16, or a newer one.",)
        if "CXX_MODULES" in (e.facts.here.text("CMakeLists.txt") or "")
        else (),
        fix=("cmake -S . -B build -G Ninja",),
        subject="ninja",
        repairs=()
        if e.local
        else (
            Repair("packages", ("ninja-build",)),
            Repair("variable", ("CMAKE_GENERATOR=Ninja",)),
            Repair("run", (again,)),
        ),
    )


def _cmake(e: Evidence) -> Cause | None:
    """A library that CMake looks for and that is not installed."""

    # After a warning, CMake goes on and may use a copy that the project brings along.
    output = e.output
    if "CMake Error" in output:
        output = re.sub(
            r"^CMake Warning[^\n]*\n(?:(?:  [^\n]*)?\n)*",
            lambda warning: " " * len(warning[0]),
            output,
            flags=re.MULTILINE,
        )
        # The same for a library that it only reports, unless the error is about it.
        errors = output[output.index("CMake Error") :].lower()
        output = re.sub(
            r"^-- Could NOT find ([\w.+-]+) \(missing[^\n]*",
            lambda line: line[0] if line[1].lower() in errors else " " * len(line[0]),
            output,
            flags=re.MULTILINE,
        )
    for match in re.finditer(
        r"(?:CMake Error at (?P<file>[^\s:]+):(?P<line>\d+)[^\n]*\n)?(?:[^\n]*\n){0,8}?[^\n]*"
        r"(?:package\s+configuration\s+file\s+provided\s+by\s+\"(?P<name>[\w.+-]+)\"|"
        r"Could NOT find (?P<other>[\w.+-]+) \(missing)",
        output,
    ):
        name = match["name"] or match["other"]
        where = ""
        if match["file"]:
            path = relative(posixpath.join(e.step.folder, match["file"]), e.project)
            where = f"{path}:{match['line']}" if path in e.facts.tree.entries else ""
        if name in {"ament_cmake", "catkin", "rclcpp", "roscpp"}:
            return Cause(
                "other-program",
                f"{where or 'It'} needs {name}, so it is built inside ROS. "
                "This check does not have ROS.",
                "room",
                where=where,
                subject=name,
            )
        package = cmake_package(name)
        if package and package not in e.unknown and ("system-package", package) not in e.known:
            path, _, number = where.partition(":")
            miss = Miss("cmake", name, match.start(), path, int(number or 0))
            return _system_cause(e, miss, f"the library {name}", package)
        said = e.facts.documented(name)
        return Cause(
            "library",
            f"{where or 'It'} needs the library {name}"
            + (f", as {said} says." if said else ".")
            + " This check does not know how to install it.",
            "room",
            where=where,
            subject=name,
        )
    return None


# Every Linux desktop has these, and Windows and macOS do not need them.
_DESKTOP: Final[frozenset[str]] = frozenset(
    """libasound2 libatk-bridge2.0-0 libatk1.0-0 libcups2 libdbus-1-3 libdrm2 libegl1 libfontconfig1
    libfreetype6 libgbm1 libgl1 libgles2 libglib2.0-0 libgomp1 libice6 libnspr4 libnss3 libopengl0
    libpulse0 libsm6 libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxkbcommon0
    libxrandr2 libxrender1""".split()
)


def _tool_of_some(e: Evidence) -> Cause | None:
    """A compiler or another tool in a folder that only some computers have."""

    for miss in e.misses:
        if miss.kind != "tool" or miss.name.startswith((e.project, "/home/dev")):
            continue
        base = posixpath.basename(miss.name)
        if re.match(r"/(?:usr/(?:local/)?)?s?bin/", miss.name):
            cause = program_cause(e, base, "")
            if cause is not None and cause.key not in e.known:
                return cause
            continue
        used = literal_use(e.facts, posixpath.dirname(miss.name))
        where = used[0] if used else e.where(miss)
        parts = [part for part in miss.name.split("/") if len(part) > 3 and part not in _PLACES]
        said = e.facts.documented(*parts)
        ends = f"as {said} says" if said else "and nothing tells people how to get it"
        return Cause(
            "own-path",
            f"{where or 'It'} uses {miss.name}, {ends}.",
            "known" if said else "project",
            details=("Other computers have no such folder.",),
            fix=("Find the tool through PATH, or say in the README what to install.",),
            where=where,
            subject=miss.name,
        )
    return None


_PLACES: Final[frozenset[str]] = frozenset("local tools share toolchain toolchains".split())


def _told_program(e: Evidence) -> Cause | None:
    """An unusual program that a document tells people to install."""

    for miss in e.misses:
        plain = miss.kind == "file" and re.fullmatch(r"[\w-]+", miss.name)
        if not (miss.kind == "program" or plain) or len(miss.name) < 3:
            continue
        if program_package(miss.name):
            continue
        said = _told_with_apt(e, miss.name)
        if said is None and not plain:
            said = e.facts.documented(miss.name)
        if said:
            return Cause(
                "system-package",
                f"It needs the program {miss.name}, as {said} says.",
                "known",
                where=e.where(miss),
                subject=miss.name,
                repairs=() if e.local else _told_install(e, miss.name),
            )
    return None


def _told_with_apt(e: Evidence, name: str) -> str | None:
    """The document or script that installs a package of the system with this name."""

    command = re.compile(
        rf"\bapt(?:-get)? (?:-\S+ )*install(?:[ \t]|\\\n)[^\n;&|]*(?:\\\n[^\n;&|]*)*?"
        rf"(?<![\w.-]){re.escape(name)}(?![\w.-])"
    )
    return next((file for file, text in e.facts.recipes.items() if command.search(text)), None)


def _told_install(e: Evidence, name: str) -> tuple[Repair, ...]:
    """The command of a document that installs a program for the whole computer."""

    if _told_with_apt(e, name):
        return (Repair("packages", (name,)),)
    found = re.search(
        rf"\b(?P<tool>gem install|npm (?:install|i) (?:-g|--global))(?: [\w@./-]+)*? "
        rf"{re.escape(name)}(?![\w-])",
        "\n".join(e.facts.documents.values()),
    )
    if found is None:
        return ()
    if found["tool"].startswith("npm"):
        return (Repair("admin", (f"npm install --global {name}",)),)
    needed = (
        "command -v gem > /dev/null || "
        "{ apt-get update -qq && apt-get install -y -qq ruby-dev build-essential; }"
    )
    return (Repair("admin", (needed, f"gem install --no-document {name}")),)


def program_cause(e: Evidence, name: str, user: str) -> Cause | None:
    """A program that one of the project's own files starts and nobody mentions."""

    package = program_package(name)
    if package is None:
        return None
    return _system_cause(e, Miss("program", name, 0, user), f"the program {name}", package)


def _system_cause(e: Evidence, miss: Miss, what: str, package: str) -> Cause:
    repairs = () if e.local else (Repair("packages", (package,)),)
    where = e.where(miss)
    needs = f"{where} needs {what}" if where else f"It needs {what}"
    plain = re.sub(r"^lib|-dev$|\d+$", "", package)
    names = (plain, f"lib{plain}") if len(plain) > 3 else ()
    documented = e.facts.documented(package, miss.name, *names)
    if not documented and len(first := plain.split("-")[0]) > 3:
        # "wayland" in a list of dependencies stands for wayland-client too.
        documented = e.facts.listed_as_need(first)
    if documented:
        return Cause(
            "system-package",
            f"{needs}, as {documented} says.",
            "known",
            where=where,
            subject=package,
            repairs=repairs,
        )
    if package in _DESKTOP:
        return Cause(
            "system-package",
            f"{needs}. A Linux desktop has it, a server needs: sudo apt install {package}",
            "known",
            where=where,
            subject=package,
            repairs=repairs,
        )
    if package in _ORDINARY:
        return Cause(
            "system-package",
            f"{needs}, which most computers have.",
            "known",
            where=where,
            subject=package,
            repairs=repairs,
        )
    return Cause(
        "system-package",
        f"{needs}, and nothing tells people to install it.",
        details=(f"On Debian and Ubuntu it is in the package {package}.",),
        fix=(f"Mention it in the README: sudo apt install {package}",),
        where=where,
        subject=package,
        repairs=repairs,
    )


# --- versions that do not exist or do not fit ------------------------------------------


def _no_version(e: Evidence) -> Cause | None:
    match = re.search(
        r"Could not find a version that satisfies the requirement (?P<want>\S+)[^\n]*?"
        r"\(from versions: (?P<have>[^)\n]*)\)",
        e.output,
    )
    if match:
        want, have = match["want"], match["have"].strip()
        name = re.split(r"[\[<>=!~]", want, maxsplit=1)[0]
        version = want.partition("==")[2]
        spot = next(
            (f"{path}:{n}" for path, n, line in _requirement_lines(e) if line.startswith(name)), ""
        )
        spot = spot or _in_document(e, name)
        asks = f"{spot} asks for {want}" if spot else f"The project asks for {want}"
        right = PACKAGE_NAMES.get(name)
        if have in {"none", ""} and right:
            path, _, line = spot.rpartition(":")
            listed_ = path.endswith(".txt")
            command = f"sed -i '{line}s/{re.escape(name)}/{right}/' {path}"
            return Cause(
                "wrong-name",
                f"{asks}, but the package is called {right}.",
                fix=(f"Write {right} instead of {name}.",),
                where=spot,
                subject=name,
                repairs=(Repair("project", (command,)),) if listed_ else (),
                edits=(Edit("replace", path, want.replace(name, right), int(line), want),)
                if listed_
                else (),
            )
        if have in {"none", ""}:
            return Cause(
                "private-package",
                f"{asks}, but there is no package with this name on PyPI.",
                fix=("Correct the name, or remove the line.",),
                where=spot,
                subject=name,
            )
        if name == "apex":
            return Cause(
                "private-package",
                f"{asks}, which is NVIDIA's apex. The apex on PyPI is another program.",
                fix=("Say in the README: install it from https://github.com/NVIDIA/apex",),
                where=spot,
                subject=name,
            )
        repairs = () if e.local or not version else (Repair("python-for", (name, version)),)
        return Cause(
            "no-such-version",
            f"{asks}, which cannot be installed with {e.part.runtime}.",
            fix=(f"Ask for a version that exists, for example {name}=={have.split(', ')[-1]}",),
            where=spot,
            subject=want,
            repairs=repairs,
        )
    match = re.search(r"No matching version found for (?P<want>\S+?)\.?(?:\s|$)", e.output)
    if match:
        return Cause(
            "no-such-version",
            f"package.json asks for {match['want']}, which does not exist.",
            fix=("Ask for a version that exists.",),
            where="package.json",
            subject=match["want"],
        )
    return None


def _in_document(e: Evidence, name: str) -> str:
    """The line of a document whose install command names this package."""

    for file, text in e.facts.documents.items():
        for one in installs_in(text, file):
            if any(re.match(rf"{re.escape(name)}(?![\w.-])", item) for item in one.packages):
                return f"{one.file}:{one.line}"
    return ""


def _old_pin(e: Evidence) -> Cause | None:
    """A pinned package that has nothing ready for this Python and does not build."""

    if e.part.language != "python":
        return None
    match = re.search(
        r"(?:Failed (?:to build|building wheel for) `?(?P<a>[\w.-]+)(?:==(?P<v>[\w.]+))?`?|"
        r"Failed to build installable wheels for some pyproject\.toml based projects "
        r"\((?P<b>[\w.-]+)|"
        r"error: metadata-generation-failed|Getting requirements to build wheel did not run)",
        e.output,
    )
    if match is None:
        return None
    name, version = match["a"] or match["b"], match["v"]
    if not name:
        before = re.findall(r"^\s*Collecting ([\w.-]+)", e.output[: match.start()], re.MULTILINE)
        name = before[-1] if before else ""
    if name and not version:
        pinned = re.search(rf"\b{re.escape(name)}==([\w.]+)", e.output, re.IGNORECASE)
        version = pinned[1] if pinned else ""
        if not version:
            lines = [line for _, _, line in _requirement_lines(e)]
            found = (re.match(rf"{re.escape(name)}==([\w.]+)", x, re.IGNORECASE) for x in lines)
            version = next((m[1] for m in found if m), "")
    if not name or not version:
        return None
    where = next(
        (
            f"{path}:{n}"
            for path, n, line in _requirement_lines(e)
            if normalized(line).startswith(normalized(name))
        ),
        "",
    )
    asks = f"{where} asks for" if where else "The project asks for"
    repairs = () if e.local else (Repair("python-for", (name, version)),)
    return Cause(
        "runtime-version",
        f"{asks} {name} {version}, which does not install on {e.part.runtime}.",
        details=("That version is older than this Python.",),
        fix=(f"Ask for a newer {name}, or say which Python the project needs.",),
        where=where,
        subject=f"{name} {version}",
        repairs=repairs,
    )


def _asked_twice(e: Evidence) -> Cause | None:
    """One list that asks for two exact versions of the same package."""

    if e.step.name != "install" or e.part.language != "python":
        return None
    seen: dict[str, tuple[str, str]] = {}
    for path, number, line in _requirement_lines(e):
        match = re.fullmatch(r"([A-Za-z][\w.-]*)(?:\[[^\]]*\])?\s*==\s*([\w.+!]+)(?:\s*#.*)?", line)
        if match is None:
            continue
        name, version = normalized(match[1]), match[2]
        first = seen.setdefault(name, (f"{path}:{number}", version))
        if first[1] != version:
            return Cause(
                "conflict",
                f"{path}:{number} asks for {match[1]} {version}, but {first[0]} asks for "
                f"{match[1]} {first[1]}.",
                details=("Only one version of a package can be installed.",),
                fix=(f"Remove one of the two lines about {match[1]}.",),
                where=f"{path}:{number}",
                subject=name,
            )
    return None


def _phpunit(e: Evidence) -> Cause | None:
    """The settings of PHPUnit are there, but nothing installs it."""

    if e.part.language != "php" or not re.search(
        r"vendor/bin/(?:simple-)?phpunit: (?:No such file|not found)", e.output
    ):
        return None
    return Cause(
        "not-installed",
        "composer.json does not list PHPUnit, which the project's tests need. "
        "It was installed here to run them.",
        "known",
        where="composer.json",
        subject="phpunit/phpunit",
        repairs=(Repair("run", ("composer require --dev --no-interaction phpunit/phpunit",)),),
    )


def _conflict(e: Evidence) -> Cause | None:
    match = re.search(
        r"npm (?:error|ERR!) (?:Could not resolve dependency:|Conflicting peer dependency:)[^\n]*\n"
        r"npm (?:error|ERR!) peer (?P<want>\S+)@\"(?P<range>[^\"\n]+)\" from (?P<who>\S+)",
        e.output,
    )
    said = e.facts.documented("--legacy-peer-deps") if match else None
    if match and said:
        return Cause(
            "conflict",
            f"It installs only with: npm install --legacy-peer-deps, as {said} says.",
            "known",
            where="package.json",
            subject=match["who"],
            repairs=(Repair("variable", ("npm_config_legacy_peer_deps=true",)),),
        )
    if match:
        return Cause(
            "conflict",
            f"{match['who']} needs {match['want']} {match['range']}, but the project uses another.",
            details=("npm refuses to install packages that do not fit together.",),
            fix=("Update the packages, or put legacy-peer-deps=true into .npmrc.",),
            edits=(Edit("append", e.facts.here.full(".npmrc"), "legacy-peer-deps=true"),),
            where="package.json",
            subject=match["who"],
            repairs=(Repair("variable", ("npm_config_legacy_peer_deps=true",)),),
        )
    match = re.search(
        r"Cannot install (?P<what>[^\n]+?) because these package versions have conflicting",
        e.output,
    )
    if match:
        story = re.search(r"The conflict is caused by:\n((?:    [^\n]+\n){1,4})", e.output)
        lines = tuple(line.strip() for line in story[1].splitlines()) if story else ()
        return Cause(
            "conflict",
            "The project asks for versions of packages that do not fit together.",
            details=lines,
            fix=("Ask for versions that fit, or remove the exact version of one of them.",),
            subject=match["what"][:120],
        )
    return None


# --- code that does not compile --------------------------------------------------------

_COMPILE: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.MULTILINE)
    for pattern in (
        r"^(?P<file>[^\s:(][^:(\n]*)[(:](?P<line>\d+)[,:]\d+\)?:? (?:- )?(?:fatal )?error"
        r"(?: \w+\d+)?: (?P<text>[^\n\[]+)",
        r"^error(?:\[E\d+\])?: (?P<text>[^\n]+)\n +--> (?P<file>[^:\n]+):(?P<line>\d+)",
        r"^(?:\./)?(?P<file>[\w./-]+\.go):(?P<line>\d+):\d+: (?P<text>[^\n]+)",
        r"^(?:\[ERROR\] )?(?P<file>[\w./-]+\.java):\[?(?P<line>\d+)(?:,\d+\])?:? (?:error: )?"
        r"(?P<text>[^\n]+)",
        # Next.js puts the place on a line of its own.
        r"^(?:\./)?(?P<file>[^\s:]+\.[cm]?[jt]sx?):(?P<line>\d+):\d+\n"
        r"(?P<text>(?:Type error|Syntax Error|Error|Parsing|Export|Ecmascript)[^\n]*)",
        r"^e: (?:file://)?(?P<file>\S+\.kts?):(?P<line>\d+):\d+ (?P<text>[^\n]+)",
        r"File \"(?P<file>[^\"\n]+)\", line (?P<line>\d+)\n(?:[^\n]*\n){1,3}?"
        r"(?P<text>(?:SyntaxError|IndentationError|TabError): [^\n]+)",
    )
)


# Names that come only with a game or with a program that loads add-ons.
_GAMES: Final[dict[str, str]] = {
    "UnityEngine": "Unity",
    "UnityEditor": "Unity",
    "Verse": "RimWorld",
    "RimWorld": "RimWorld",
    "BepInEx": "BepInEx",
    "StardewValley": "Stardew Valley",
    "StardewModdingAPI": "Stardew Valley",
    "Terraria": "Terraria",
    "Sandbox": "Space Engineers",
    "VRage": "Space Engineers",
    "Dalamud": "Dalamud",
    "Autodesk": "a program of Autodesk",
    "MelonLoader": "MelonLoader",
}


def _made_for_a_game(e: Evidence) -> Cause | None:
    """An add-on that is compiled against the files of the program that loads it."""

    match = re.search(
        rf"^(?P<file>[^\s:(][^:(\n]*)\((?P<line>\d+),\d+\): error CS0246: [^\n]*?"
        rf"'(?P<name>{'|'.join(_GAMES)})'",
        e.output,
        re.MULTILINE,
    )
    if match is None:
        return None
    host = _GAMES[match["name"]]
    where = f"{relative(match['file'], e.project)}:{match['line']}"
    return Cause(
        "other-program",
        f"{where} needs {match['name']}, which comes with {host}. This check does not have it.",
        "room",
        where=where,
        subject=match["name"],
    )


def compile_error(e: Evidence) -> Cause | None:
    """The project's own code is refused by the compiler."""

    if e.counts is not None and e.counts.total:
        return None
    if e.step.advisory and "tsc " in e.step.command:
        # A wrong type does not keep the program from starting.
        return None
    for pattern in _COMPILE:
        found = [
            (relative(match["file"], e.project), int(match["line"]), match["text"].strip())
            for match in pattern.finditer(e.output)
        ]
        prefix = "" if e.step.folder == "." else e.step.folder + "/"
        own = [
            (path if path in e.facts.tree.entries else prefix + path, line, text)
            for path, line, text in found
            if path in e.facts.tree.entries or prefix + path in e.facts.tree.entries
        ]
        if not own:
            continue
        path, line, text = own[0]
        header = re.match(r"'?([^\s:']+\.h\w*)(?:: No such file|' file not found)", text)
        guessed = re.match(r"g(?:cc|\+\+)\s", e.step.command)
        stem = posixpath.basename(header[1]).split(".")[0] if header else ""
        said = e.facts.documented(stem) if guessed and len(stem) > 3 else None
        if header and said:
            # A library that is built as a part of other programs.
            return Cause(
                "library",
                f"{path}:{line} includes {header[1]}, which comes from another library, as {said} "
                "says. This check does not have it.",
                "room",
                where=f"{path}:{line}",
                subject=header[1],
            )
        names = {posixpath.basename(name) for name in e.facts.tree.entries} if header else set()
        source = (e.facts.tree.text(path) or "").splitlines()
        # <a.h> is for headers of other libraries, and "a.h" for the project's own.
        if (
            header
            and 0 < line <= len(source)
            and f"<{header[1]}>" in source[line - 1]
            and posixpath.basename(header[1]) not in names
        ):
            return Cause(
                "library",
                f"{path}:{line} includes {header[1]}, which comes from another library. This check "
                "does not know from which one.",
                "room",
                where=f"{path}:{line}",
                subject=header[1],
            )
        if header and guessed and posixpath.basename(header[1]) in names:
            # The project has this header.  Only its own build knows in which folder.
            return None
        more = len({(item[0], item[1]) for item in own}) - 1
        details = (f"and {more} more error{'s' if more != 1 else ''}",) if more else ()
        return Cause(
            "compile-error",
            f"{path}:{line} does not compile: {text[:180]}",
            details=details,
            where=f"{path}:{line}",
            subject=f"{path}:{line}",
        )
    return None


# Rules about packages that have changed come between these two.
FIRST: Final = (
    _own_computer_lines,
    _conda,
    _http_repository,
    _private,
    _old_cmake,
    _numpy_too_old,
    _runtime,
)
RULES: Final = (
    _made_for_a_game,
    _language_data,
    _forgotten_list,
    _build_needs,
    _undeclared,
    _optional,
    _go_sum,
    _tool_of_some,
    _php_extension,
    _said_library,
    _next_lint,
    _audit,
    _tool_version,
    _phpunit,
    _system,
    _cmake_modules,
    _cmake,
    _told_program,
    _asked_twice,
    _no_version,
    _conflict,
    _old_pin,
)

__all__ = [
    "FIRST",
    "RULES",
    "compile_error",
    "program_cause",
    "python_edits",
    "python_fix",
    "python_repair",
]
