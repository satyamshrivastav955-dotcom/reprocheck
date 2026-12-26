"""Find in a command's output what it looked for and did not find."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from .tree import Tree


@dataclass(frozen=True)
class Miss:
    """Something that was not there."""

    # python, node, go, rust, java, dotnet, php, ruby: a module of that language.
    # file: a path.  header, library, linker, config, program: parts of the system.
    kind: str
    name: str
    position: int
    # The file and line that needed it, relative to the project, when known.
    user: str = ""
    line: int = 0


# Each pattern names what is missing "name", and may name its user "user" and "line".
_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(pattern, re.MULTILINE))
    for kind, pattern in (
        # Python
        ("python", r"(?:ModuleNotFoundError|ImportError): No module named '?(?P<name>[\w.]+)'?"),
        (
            "python-name",
            r"ImportError: cannot import name '(?P<name>\w+)' from '(?P<package>[\w.]+)'"
            r"(?! \((?:most likely due to a circular|consider renaming))",
        ),
        (
            "file",
            r"(?:FileNotFoundError|NotADirectoryError|OSError|IOError): \[Errno (?:2|20)\] "
            r"[^:\n]*: b?['\"](?P<name>[^'\"\n]+)['\"]",
        ),
        ("file", r"can't open file '(?P<name>[^'\n]+)': \[Errno 2\]"),
        ("file", r"requirements? file: \[Errno 2\] [^:\n]*: '(?P<name>[^'\n]+)'"),
        ("template", r"(?:TemplateNotFound|TemplateDoesNotExist)(?: at \S+)?: (?P<name>[\w./-]+)"),
        # JavaScript and TypeScript
        (
            "node",
            r"^(?P<user>[^\s:(][^:(\n]*)[(:](?P<line>\d+)[,:]\d+\)?:? (?:- )?error TS(?:2307|2792|"
            r"6053): (?:Cannot find module|File) '(?P<name>[^'\n]+)'",
        ),
        (
            "node",
            r"Cannot find (?:module|package) '(?P<name>[^'\n]+)'"
            r"(?: (?:imported )?from '?(?P<user>[^'\n\s]+)'?|"
            r"\nRequire stack:\n- (?P<stack>[^\n]+))?",
        ),
        ("node", r"Can't resolve '(?P<name>[^'\n]+)'(?: in '(?P<folder>[^'\n]+)')?"),
        (
            "node",
            r"[Ff]ailed to resolve import \"(?P<name>[^\"\n]+)\" from \"(?P<user>[^\"\n?]+)",
        ),
        (
            "node",
            r"Could not resolve ['\"](?P<name>[^'\"\n]+)['\"]"
            r"(?: (?:from|in) ['\"]?(?P<user>[^'\"\s?]+))?",
        ),
        ("node", r"Unable to resolve path to module '(?P<name>[^'\n]+)'"),
        ("file", r"ENOENT: no such file or directory, \w+ '(?P<name>[^'\n]+)'"),
        ("program", r"\bspawn (?P<name>[\w.+-]+) ENOENT"),
        # Go
        (
            "go",
            r"^(?P<user>[\w./-]+\.go):(?P<line>\d+)(?::\d+)?: (?:no required module provides "
            r"package|cannot find (?:package|module providing package)|package) "
            r"\"?(?P<name>[\w./~-]+)\"?(?=;| is not in std|:| in any of)",
        ),
        (
            "file",
            r"^(?P<user>[\w./-]+\.go):(?P<line>\d+)(?::\d+)?: pattern (?P<name>[^\s:]+): "
            r"no matching files found",
        ),
        (
            "file",
            r"\b(?:open|stat|lstat|read) (?P<name>[\w./\\ -]+): (?:no such file|The system cannot)",
        ),
        ("program", r"exec: \"(?P<name>[^\"\n]+)\": executable file not found"),
        # Rust
        (
            "rust-module",
            r"error\[E0583\]: file not found for module `(?P<name>\w+)`\s+--> "
            r"(?P<user>[^\s:]+):(?P<line>\d+)",
        ),
        (
            "file",
            r"error: couldn't read `?(?P<name>[^`:\n]+)`?: No such file or directory[^\n]*\s+--> "
            r"(?P<user>[^\s:]+):(?P<line>\d+)",
        ),
        (
            "rust",
            r"error\[E043[23]\]: (?:unresolved import `(?P<name>\w+)|(?:failed to resolve: use of "
            r"(?:undeclared crate or module|unresolved module or unlinked crate)|"
            r"cannot find module or crate) `(?P<other>\w+))"
            r"[^\n]*\s+--> (?P<user>[^\s:]+):(?P<line>\d+)",
        ),
        ("file", r"failed to read `(?P<name>[^`\n]+)`"),
        # Java, Kotlin and C#
        (
            "java",
            r"(?P<user>[\w./-]+\.java):\[?(?P<line>\d+)(?:,\d+\])?:? (?:error: )?"
            r"package (?P<name>[\w.]+) does not exist",
        ),
        (
            "java-class",
            r"(?P<user>[\w./-]+\.java):\[?(?P<line>\d+)(?:,\d+\])?:? (?:error: )?cannot find symbol"
            r"(?:\n[^\n]*){0,2}?\n[^\n]*symbol: +(?:class|variable) (?P<name>[A-Z]\w*)",
        ),
        (
            "java-class",
            r"^e: (?:file://)?(?P<user>\S+\.kts?):(?P<line>\d+):\d+:? Unresolved reference:? "
            r"'?(?P<name>[A-Z]\w*)",
        ),
        (
            "java-class",
            r"^\[error\] (?:-- (?:\[E\d+\] )?[\w ]*: )?(?P<user>\S+\.scala):(?P<line>\d+)"
            r"(?::\d+)?[^\n]*(?:\n[^\n]*){0,4}?[Nn]ot found: (?:value |type |object )?"
            r"(?P<name>[A-Z]\w*)",
        ),
        # Swift and Dart
        (
            "swift",
            r"^(?P<user>\S+\.swift):(?P<line>\d+):\d+: error: cannot find (?:type )?"
            r"'(?P<name>[A-Z]\w*)' in scope",
        ),
        # Docker, for a COPY of something that is not there
        (
            "file",
            r"failed to calculate checksum of ref [^\n]*?: \"/?(?P<name>[^\"\n]+)\": not found",
        ),
        ("file", r"Error when reading '(?P<name>[^'\n]+)': No such file"),
        (
            "dotnet",
            r"(?P<user>[\w./-]+\.(?:cs|fs))\((?P<line>\d+),\d+\): error CS(?:0246|0103): The "
            r"(?:type or namespace )?name '(?P<name>\w+)'",
        ),
        ("file", r"MSB3202: The project file \"(?P<name>[^\"\n]+)\" was not found"),
        # PHP and Ruby
        (
            "file",
            r"(?:Failed opening (?:required )?'(?P<name>[^'\n]+)'|(?:require|include)(?:_once)?\("
            r"(?P<other>[^)\n]+)\): [Ff]ailed to open stream: No such file)",
        ),
        ("php", r"(?:Class|Interface|Trait) \"(?P<name>[\w\\]+)\" not found"),
        ("ruby", r"cannot load such file -- (?P<name>[\w./-]+)"),
        ("file", r"No such file or directory @ \w+ - (?P<name>[^\n)]+)"),
        # C and C++
        (
            "header",
            # pip shows the messages of a compiler with spaces in front.
            r"^[ \t]*(?P<user>[^\s:]+):(?P<line>\d+):\d+: fatal error: '?(?P<name>[^\s:']+)'?"
            r"(?: file not found|: No such file)",
        ),
        ("file", r"Cannot find source file:\s+(?P<name>\S+)"),
        ("file", r"add_subdirectory given source\s+\"(?P<name>[^\"\n]+)\"\s+which is not"),
        ("target", r"No rule to make target '(?P<name>[^'\n]+)'(?:, needed by '[^'\n]+')?"),
        # Docker
        (
            "file",
            r"failed to calculate checksum of ref [^\n\"]*\"/?(?P<name>[^\"\n]+)\": not found",
        ),
        ("file", r"COPY failed: [^\n]*\bstat (?:/\S*/docker-builder\d+/)?(?P<name>[^\s:]+): "),
        # The system
        (
            "library",
            r"(?P<name>lib[\w.+-]+\.so[\d.]*): cannot open shared object file",
        ),
        ("library", r"(?:cannot find|no) library ['\"]?(?P<name>[\w.+-]+)['\"]?(?: called| found)"),
        ("linker", r"(?:cannot find|unable to find library) -l(?P<name>[\w.+-]+)"),
        (
            "config",
            r"(?:Package '?(?P<name>[\w.+-]+)'?(?:, required by '[^'\n]+',)? (?:was )?not found|"
            r"No package '(?P<other>[\w.+-]+)' found|Dependency \"(?P<third>[\w.+-]+)\" not found)",
        ),
        ("program", r"(?P<name>[\w.+-]+): command not found"),
        (
            "program",
            r"(?:^|\s)(?:/bin/)?(?:ba|da)?sh: (?:line )?\d*:? ?(?P<name>[\w.+-]+): (?:not found|"
            r"No such file)",
        ),
        ("program", r"Cannot run program \"(?P<name>[\w.+-]+)\""),
        ("program", r"env: ['‘](?P<name>[\w.+-]+)['’]: No such file"),
        ("program", r"[Ee]rror: (?P<name>(?:pg|mysql|gdal|krb5|geos)[_-]config) (?:executable )?"),
        ("program", r"make(?:\[\d+\])?: (?P<name>[\w.+-]+): No such file or directory"),
        ("program", r"(?:Warning|Error): not found: (?P<name>[\w.+-]+)\b"),
        ("program", r"\bis `(?P<name>[\w.+-]+)` not installed\?"),
        (
            "tool",
            r"(?:make(?:\[\d+\])?|(?:/bin/)?(?:ba|da)?sh: (?:line )?\d+): "
            r"(?P<name>/[\w./+-]*/[\w.+-]+): (?:No such file|not found)",
        ),
        (
            "tool",
            r"^\S+\.sh: line \d+: (?P<name>/[\w./+-]*/[\w.+-]+): No such file",
        ),
        # Shell commands that name a file
        (
            "file",
            r"(?:^|\s)(?:cat|cp|mv|ls|sed|tar|head|chmod|source|bash|sh|python3?|node|\.):"
            r"(?: line \d+:)? (?:cannot (?:stat|open|access) )?['‘\"]?"
            r"(?P<name>[^'’\"\n:]*[./][^'’\"\n:]*)['’\"]?: No such file or directory",
        ),
        (
            "file",
            r"(?:^|\s)(?:/bin/)?(?:ba|da)?sh: (?:line )?\d*:? ?(?P<name>\.{0,2}/?[\w.-]*/[\w./-]+)"
            r": (?:not found|No such file)",
        ),
    )
)
_CODE_FILE: Final = (
    r"[\w@./\\ -]*[\w-]+\.(?:py|pyx|js|mjs|cjs|jsx|ts|tsx|mts|vue|svelte|go|rs|java|kt|scala|"
    r"c|h|cc|cpp|cxx|hpp|cs|php|rb|rake|ex|exs|dart|swift|sh|html|css|scss)"
)
_PLACES: Final = re.compile(
    rf"File \"(?P<a>[^\"\n]+)\", line (?P<b>\d+)|\(?(?:File )?(?P<c>{_CODE_FILE})[:(](?P<d>\d+)"
)


def relative(path: str, project: str) -> str:
    """A path from the output as the project itself would write it."""

    path = re.sub(r"\\+", "/", path.strip())
    path = re.sub(r"^(?:file://|webpack://[^/]*/)", "", path)
    if path == project:
        return "."
    if path.startswith(project + "/"):
        path = path[len(project) + 1 :]
    return posixpath.normpath(path) if path else "."


def misses(output: str, project: str) -> list[Miss]:
    """Everything the output says is missing, in the order it was reported."""

    found: dict[tuple[str, str], Miss] = {}
    for kind, pattern in _PATTERNS:
        for number, match in enumerate(pattern.finditer(output)):
            if number >= 200:
                break
            groups = match.groupdict()
            name = groups["name"] or groups.get("other") or groups.get("third")
            if not name or kind == "file" and "://" in name:
                continue
            asked = groups.get("user") or groups.get("stack") or ""
            user = relative(asked, project) if asked else ""
            if groups.get("folder"):
                # Webpack names the folder; any file in it resolves names the same way.
                user = posixpath.join(relative(groups["folder"] or "", project), "?")
            if groups.get("package"):
                name = f"{groups['package']}.{name}"
            line = int(groups.get("line") or 0)
            key = (kind, name)
            if key not in found or (user and not found[key].user):
                found[key] = Miss(kind, name, match.start(), user, line)
    for name, pattern in _SAYINGS:
        if said := pattern.search(output):
            found.setdefault(("program", name), Miss("program", name, said.start()))
    return sorted(found.values(), key=lambda miss: miss.position)


# Libraries that say in their own words which program they could not start.
_SAYINGS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (name, re.compile(pattern))
    for name, pattern in (
        ("dot", r"failed to execute (?:\w*Path\(|\[)?['\"]dot['\"]|\"dot\" not found in path"),
        (
            "java",
            r"No JVM shared library file|Java gateway process exited before|"
            r"JAVA_HOME is not set and no 'java' command",
        ),
        ("latex", r"because latex could not be found"),
        ("pandoc", r"Pandoc wasn't found|No pandoc was found"),
        ("pdftoppm", r"Is poppler installed and in PATH"),
        ("tesseract", r"tesseract is not installed or it's not in your PATH"),
        ("wkhtmltopdf", r"No wkhtmltopdf executable found"),
    )
)


def place(output: str, position: int, tree: Tree, project: str) -> tuple[str, int] | None:
    """The project's own file and line that an error message is about."""

    nearest = None
    start = max(0, position - 6000)
    for match in _PLACES.finditer(output, start, min(len(output), position + 1500)):
        path = relative(match["a"] or match["c"], project)
        if path not in tree.entries or re.search(r"(?:^|/)(?:node_modules|site-packages)/", path):
            continue
        spot = path, int(match["b"] or match["d"])
        if match.start() <= position:
            nearest = spot
        elif nearest is None:
            return spot
        else:
            break
    return nearest


_SCRIPT_ENDINGS: Final[tuple[str, ...]] = (
    "",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".mjs",
    ".cjs",
    ".mts",
    ".json",
    ".vue",
    ".svelte",
    ".d.ts",
    ".css",
    ".scss",
    "/index.js",
    "/index.ts",
    "/index.tsx",
    "/index.jsx",
)


def _parents(path: str) -> Iterator[str]:
    folder = posixpath.dirname(path)
    while True:
        yield folder
        if not folder:
            return
        folder = posixpath.dirname(folder)


def candidates(miss: Miss, folder: str, project: str) -> list[str]:
    """Where in the project the missing thing would be, most likely place first.

    An empty list means that it is not a file of the project at all.
    """

    name = miss.name
    user = miss.user if not miss.user.endswith("?") else miss.user[:-1] + "x"
    base = "" if folder == "." else folder
    if miss.kind in {"python", "python-name"}:
        inner = name.replace(".", "/")
        roots = list(dict.fromkeys([*_parents(user), base, posixpath.join(base, "src"), "", "src"]))
        return [
            posixpath.join(root, inner + ending) for root in roots for ending in (".py", "", ".pyx")
        ]
    if miss.kind == "node":
        if name.startswith("."):
            start = posixpath.normpath(posixpath.join(posixpath.dirname(user) or base, name))
        elif name.startswith(("/", "file://")):
            start = relative(name, project)
            if start.startswith("/"):
                return []
        elif re.match(r"(?:@|~|#)/", name) or re.match(r"src/", name):
            start = posixpath.join(base, "src", re.sub(r"^(?:[@~#]/|src/)", "", name))
        else:
            return []
        # TypeScript sources are imported under the name of the compiled file.
        stem = re.sub(r"\.(?:js|jsx|mjs|cjs)$", "", start)
        names = [start + ending for ending in _SCRIPT_ENDINGS]
        return [*names, *(stem + ending for ending in _SCRIPT_ENDINGS[2:5])] if start else []
    if miss.kind == "rust-module":
        parent, _, file = user.rpartition("/")
        stem = file.removesuffix(".rs")
        inner = parent if stem in {"main", "lib", "mod"} else posixpath.join(parent, stem)
        return [posixpath.join(inner, f"{name}.rs"), posixpath.join(inner, name, "mod.rs")]
    if miss.kind == "header":
        roots = [posixpath.dirname(user), base, posixpath.join(base, "include"), "include", "src"]
        return [posixpath.join(root, name) for root in dict.fromkeys(roots)]
    if miss.kind == "template":
        roots = [
            posixpath.join(root, "templates") for root in dict.fromkeys([*_parents(user), base])
        ]
        return [posixpath.join(root, name) for root in roots]
    if miss.kind in {"file", "target"}:
        path = relative(name, project)
        if path.startswith("/") or re.match(r"[A-Za-z]:", path):
            return []
        roots = [base, *_parents(user), ""] if user else [base, ""]
        return [posixpath.normpath(posixpath.join(root, path)) for root in dict.fromkeys(roots)]
    return []


__all__ = ["Miss", "candidates", "misses", "place", "relative"]
