"""Failures that come from dependencies, runtime versions and system packages."""

from __future__ import annotations

import ast
import posixpath
import re
import sys
from collections.abc import Callable
from typing import Final

from .. import versions
from .causes import Cause, Edit, Evidence, Repair
from .languages.node import dependencies, manager_of
from .languages.python import Project
from .missing import Miss, candidates, relative
from .pyimports import STANDARD, normalized, package_for
from .system import (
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


def _runtime(e: Evidence) -> Cause | None:
    rules: dict[str, Callable[[Evidence], Cause | None]] = {
        "python": _python_runtime,
        "node": _node_runtime,
        "java": _java_runtime,
        "ruby": _ruby_runtime,
        "php": _php_runtime,
        "dotnet": _dotnet_runtime,
        "rust": _rust_runtime,
    }
    rule = rules.get(e.part.language)
    return rule(e) if rule is not None else None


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
        r"No module named '(?:urllib2|ConfigParser|Queue|StringIO|cStringIO|cPickle|Tkinter|"
        r"httplib|urlparse|commands|__builtin__|HTMLParser|SocketServer|Cookie|cookielib)')",
        e.output,
    )
    where = e.at(match.start()) if match else ""
    if not where:
        return None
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
    for pattern, major in _NODE_ADDITIONS:
        match = re.search(pattern, e.output)
        if match and current.isdigit() and int(current) < major:
            where, name = e.at(match.start()), match["name"]
            place = f"{where} uses {name}" if where else f"The project uses {name}"
            why = f"{place}, which Node {current} does not have yet."
            return _wrong_runtime(e, why, str(major), name)
    return None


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


def _java_runtime(e: Evidence) -> Cause | None:
    current = e.part.runtime.removeprefix("Java ")
    wanted = None
    if match := re.search(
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
    elif match := re.search(r"wrong version (\d+)\.0, should be \d+", e.output):
        wanted = int(match[1]) - 44
        why = f"A dependency needs Java {wanted}, not Java {current}."
    elif match := re.search(
        r"compiled by a more recent version .*?class file version (\d+)", e.output
    ):
        wanted = int(match[1]) - 44
        why = f"A dependency needs Java {wanted}, not Java {current}."
    elif re.search(r"JCTree\$JCImport|lombok\.javac\S* .*IllegalAccessError", e.output):
        wanted = 17
        why = f"The project's Lombok is too old for Java {current}."
    if wanted is None:
        return None
    number = next((n for n in versions.JAVA_MAJORS if n >= wanted), None)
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


# --- dependencies that changed ---------------------------------------------------------

# What the output shows, the version that still worked, and what happened.
_DRIFT: Final[tuple[tuple[str, str, str], ...]] = (
    (
        r"module 'numpy' has no attribute '(?:float|int|bool|object|str|complex)'",
        "numpy<1.24",
        "NumPy 1.24 removed names such as np.float.",
    ),
    (
        r"compiled using NumPy 1\.x cannot be run in|numpy\.dtype size changed|"
        r"was removed in the NumPy 2\.0 release|numpy\.core\.multiarray failed to import",
        "numpy<2",
        "NumPy 2 does not work with packages made for NumPy 1.",
    ),
    (
        r"cannot import name '(?:url_quote|url_decode|url_encode|parse_rule)' from 'werkzeug",
        "werkzeug<3",
        "Werkzeug 3 removed functions that the project's Flask still uses.",
    ),
    (
        r"cannot import name '(?:escape|Markup|contextfilter|evalcontextfilter)' from 'jinja2'",
        "jinja2<3.1",
        "Jinja2 3.1 removed functions that the project still uses.",
    ),
    (
        r"cannot import name 'soft_unicode' from 'markupsafe'",
        "markupsafe<2.1",
        "MarkupSafe 2.1 removed a function that Jinja2 still uses.",
    ),
    (
        r"cannot import name '(?:JSONEncoder|_app_ctx_stack|_request_ctx_stack|Markup|escape)' "
        r"from 'flask",
        "flask<2.3",
        "Flask 2.3 removed names that the project still uses.",
    ),
    (
        r"`?BaseSettings`? has been moved to the `?pydantic-settings|"
        r"pydantic\.errors\.PydanticUserError|PydanticImportError",
        "pydantic<2",
        "Pydantic 2 works differently from the version this project was written for.",
    ),
    (
        r"'(?:DataFrame|Series)' object has no attribute '(?:append|iteritems|ix)'",
        "pandas<2",
        "pandas 2 removed methods that the project still uses.",
    ),
    (
        r"You tried to access openai\.\w+, but this is no longer supported",
        "openai<1",
        "openai 1.0 works differently from the version this project was written for.",
    ),
    (
        r"No module named 'sklearn\.externals|cannot import name '\w+' from 'sklearn\.externals",
        "scikit-learn<0.23",
        "scikit-learn removed sklearn.externals.",
    ),
    (
        r"module 'PIL\.Image' has no attribute '(?:ANTIALIAS|LINEAR|CUBIC)'",
        "pillow<10",
        "Pillow 10 removed names such as Image.ANTIALIAS.",
    ),
    (
        r"module 'tensorflow' has no attribute '(?:placeholder|Session|ConfigProto|app|flags)'",
        "tensorflow<2",
        "The code is written for TensorFlow 1.",
    ),
    (
        r"No module named 'pkg_resources'",
        "setuptools<81",
        "Newer versions of setuptools no longer contain pkg_resources.",
    ),
)


def _drift(e: Evidence) -> Cause | None:
    if e.part.language != "python":
        return None
    for pattern, wanted, story in _DRIFT:
        match = re.search(pattern, e.output)
        if match is None:
            continue
        name = re.split(r"[<>=]", wanted, maxsplit=1)[0]
        place = Project(e.facts.here).declared().get(name)
        told = (
            f"{place} does not say which version of {name} it needs."
            if place
            else f"Nothing in the project says which version of {name} it needs."
        )
        return Cause(
            "dependency-changed",
            story,
            details=(told,),
            fix=(_python_fix(e, f'"{wanted}"', test=False),),
            edits=_python_edits(e, wanted, test=False),
            where=e.at(match.start()),
            subject=wanted,
            repairs=_python_repair(e, f"'{wanted}'"),
        )
    return None


# --- packages nobody declared ----------------------------------------------------------


def _python_repair(e: Evidence, package: str) -> tuple[Repair, ...]:
    manager = e.part.manager
    if manager == "pip" or not manager:
        return (Repair("run", (f"pip install {package}",)),)
    if manager in {"uv", "poetry", "pdm", "pipenv"}:
        return (Repair("run", (f"uv pip install {package}",)),)
    if manager == "conda":
        return (Repair("run", (f"uv pip install --python {e.part.path[0]}/python {package}",)),)
    return ()


def _python_fix(e: Evidence, package: str, *, test: bool) -> str:
    plain = package.strip('"')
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
    if project.table:
        return f'Add "{plain}" to dependencies in pyproject.toml.'
    if project.setup_py is not None:
        return f"Add {plain} to install_requires in setup.py."
    return f"echo {package} >> requirements.txt"


def _python_edits(e: Evidence, package: str, *, test: bool) -> tuple[Edit, ...]:
    """The same suggestion for ``worksthere fix``, when no command does it."""

    if e.part.manager in {"uv", "poetry", "pdm", "pipenv"}:
        return ()
    project = Project(e.facts.here)
    lists = (
        project.test_requirements if test and project.test_requirements else project.requirements
    )
    if lists:
        return (Edit("append", e.facts.here.full(lists[0]), package),)
    if project.table:
        return (Edit("dependency", e.facts.here.full("pyproject.toml"), package),)
    return ()


def _undeclared(e: Evidence) -> Cause | None:
    for miss in e.misses:
        absent = e.facts.absent(candidates(miss, e.part.folder, e.project))
        if absent is not None and absent.reason in {"left out", "case", "submodule"}:
            # It belongs to the project, so no package can provide it.
            continue
        reader = _READERS.get(miss.kind)
        cause = reader(e, miss) if reader is not None else None
        if cause is not None and cause.key not in e.known:
            return cause
    return None


def _undeclared_python(e: Evidence, miss: Miss) -> Cause | None:
    top = miss.name.split(".", 1)[0]
    if top in STANDARD or top.startswith("_") or e.part.language != "python":
        return _windows_module(e, miss) if top in _WINDOWS_MODULES else None
    if top in _WINDOWS_MODULES:
        return _windows_module(e, miss)
    folder = e.facts.here
    if any(folder.has(f"{root}{top}{end}") for root in ("", "src/") for end in ("", ".py")):
        return None
    package = package_for(top)
    declared = Project(folder).declared()
    where = e.where(miss)
    place = declared.get(normalized(package)) or declared.get(normalized(top))
    test = bool(re.search(r"(?:^|/)(?:tests?|conftest)", where))
    if place and re.search(r"extra$|group$|\.txt$|tox\.ini", place):
        return Cause(
            "not-installed",
            f"{where or 'The project'} needs {package}, which only {place} installs.",
            "known",
            where=where,
            subject=package,
            repairs=_python_repair(e, package),
        )
    if place:
        return None
    user = where or "A dependency"
    return Cause(
        "undeclared",
        f"{user} imports {top}, but the project does not declare it.",
        details=() if normalized(package) == normalized(top) else (f"Its package is {package}.",),
        fix=(_python_fix(e, package, test=test),),
        edits=_python_edits(e, package, test=test),
        where=where,
        subject=package,
        repairs=_python_repair(e, package),
    )


_WINDOWS_MODULES: Final[frozenset[str]] = frozenset(
    "winreg _winreg msvcrt winsound _winapi win32api win32con win32gui win32com pythoncom".split()
)


def _windows_module(e: Evidence, miss: Miss) -> Cause:
    where = e.where(miss)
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
    if package in declared or package in own or not where:
        return None
    manager = manager_of(e.facts.here)[0]
    dev = bool(re.search(r"(?:^|/)(?:tests?|__tests__|spec)/|\.(?:test|spec|config)\.", where))
    flag = {"npm": " --save-dev", "yarn": " --dev", "pnpm": " --save-dev", "bun": " --dev"}
    verb = "install" if manager == "npm" else "add"
    fix = f"{manager} {verb}{flag[manager] if dev else ''} {package}"
    return Cause(
        "undeclared",
        f"{where} imports {package}, but package.json does not list it.",
        details=("It may work for you because another package happened to install it.",),
        fix=(fix,),
        where=where,
        subject=package,
        repairs=(Repair("run", (f"npm install --no-save --no-package-lock {package}",)),)
        if manager == "npm"
        else (Repair("run", (f"{manager} {verb} {package}",)),),
    )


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
    if any(item.endswith("/" + folder) or item == folder for item in e.facts.tree.folders):
        return None
    where = e.where(miss)
    file = e.manifest("pom.xml", "build.gradle.kts", "build.gradle")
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
    "node": _undeclared_node,
    "go": _undeclared_go,
    "rust": _undeclared_rust,
    "java": _undeclared_java,
    "ruby": _undeclared_ruby,
}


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
                return Cause(
                    "windows-only",
                    f"{e.where(miss) or 'It'} includes {name}, which only exists on Windows.",
                    fix=("Use standard functions, or say in the README that it needs Windows.",),
                    where=e.where(miss),
                    subject=name,
                )
        elif miss.kind == "library":
            package, what = library_package(name), name
        elif miss.kind == "linker":
            package, what = linker_package(name), f"the library {name}"
        elif miss.kind == "config":
            package, what = pkg_config_package(name), f"the library {name}"
        elif miss.kind == "program" or miss.kind == "file" and "/" not in name:
            package, what = program_package(name), f"the program {name}"
        else:
            continue
        if package is None:
            continue
        cause = _system_cause(e, miss, what, package)
        if cause.key not in e.known:
            return cause
    return None


def _system_cause(e: Evidence, miss: Miss, what: str, package: str) -> Cause:
    repairs = () if e.local else (Repair("packages", (package,)),)
    where = e.where(miss)
    needs = f"{where} needs {what}" if where else f"It needs {what}"
    plain = re.sub(r"^lib|-dev$|\d+$", "", package)
    documented = e.facts.documented(package, miss.name, plain if len(plain) > 3 else "")
    if documented:
        return Cause(
            "system-package",
            f"{needs}, as {documented} says.",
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
        name, _, version = want.partition("==")
        spot = next(
            (f"{path}:{n}" for path, n, line in _requirement_lines(e) if line.startswith(name)), ""
        )
        asks = f"{spot} asks for {want}" if spot else f"The project asks for {want}"
        if have in {"none", ""}:
            return Cause(
                "private-package",
                f"{asks}, but there is no package with this name on PyPI.",
                fix=("Correct the name, or remove the line.",),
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


def _conflict(e: Evidence) -> Cause | None:
    match = re.search(
        r"npm (?:error|ERR!) (?:Could not resolve dependency:|Conflicting peer dependency:)[^\n]*\n"
        r"npm (?:error|ERR!) peer (?P<want>\S+)@\"(?P<range>[^\"\n]+)\" from (?P<who>\S+)",
        e.output,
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
            repairs=(Repair("run", ("npm install --legacy-peer-deps",)),),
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
        r"^e: (?:file://)?(?P<file>\S+\.kts?):(?P<line>\d+):\d+ (?P<text>[^\n]+)",
        r"File \"(?P<file>[^\"\n]+)\", line (?P<line>\d+)\n(?:[^\n]*\n){1,3}?"
        r"(?P<text>(?:SyntaxError|IndentationError|TabError): [^\n]+)",
    )
)


def compile_error(e: Evidence) -> Cause | None:
    """The project's own code is refused by the compiler."""

    if e.counts is not None and e.counts.total:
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


RULES: Final = (
    _own_computer_lines,
    _private,
    _runtime,
    _drift,
    _undeclared,
    _go_sum,
    _system,
    _no_version,
    _conflict,
    _old_pin,
)

__all__ = ["RULES", "compile_error"]
