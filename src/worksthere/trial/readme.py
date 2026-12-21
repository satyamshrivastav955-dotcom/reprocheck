"""What the documents of a project tell a newcomer to type."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from .shell import pieces, words
from .tree import Folder

_READMES: Final[tuple[str, ...]] = (
    "README.md",
    "README.rst",
    "README.txt",
    "README",
    "readme.md",
    "Readme.md",
    "ReadMe.md",
    "readme.txt",
    "README.markdown",
    "README.adoc",
)
# What stands in front of a command: a list item, an environment, a prompt.
_PROMPT: Final = re.compile(
    r"^\s*(?:(?:[-*+]|\d+[.):])\s+)?(?:\([\w.-]+\)\s*)?"
    r"(?:(?:\$|>+|%|!|PS\b[^>\n]*>|[A-Z]:\\[^>\n]*>|RUN\b)\s*)?"
)
_INSTALL: Final = re.compile(
    r"(?:sudo\s+(?:-H\s+)?)?(?:[\"']?[\w./${}~-]+/(?=pip|python))?"
    r"(?:(?:python[\d.]*|py(?:\s+-[\d.]+)?)[\"']?\s+-m\s+)?"
    r"(?:(?:uv\s+)?pip[\d.]*[\"']?|(?P<conda>conda|mamba|micromamba)|(?P<node>npm|yarn\s+global|pnpm))\s+"
    r"(?:install|i|add)\s+(?P<rest>.+)"
)
# Options that say where packages come from.
_SOURCES: Final[frozenset[str]] = frozenset(
    ("-i", "--index-url", "--extra-index-url", "-f", "--find-links")
)
# Other options that are followed by a value.
_VALUES: Final[frozenset[str]] = frozenset(
    """-c --constraint -e --editable -t --target --prefix --root --src --timeout --proxy
    --trusted-host --progress-bar --python-version --platform --no-binary --only-binary
    --cache-dir --cert --retries --upgrade-strategy --channel -n --name -p""".split()
)
_REQUIREMENT: Final = re.compile(
    r"[A-Za-z][\w.-]*(?:\[[\w,.-]+\])?"
    r"(?:(?:===|[<>=!~]=?)[\w.*+!-]+(?:,[<>=!~]=?[\w.*+!-]+)*)?"
)
_NODE_PACKAGE: Final = re.compile(r"(?:@[\w.-]+/)?[\w.-]+(?:@[\w.^~*-]+)?")
# "pip install flask in your terminal"
_PROSE: Final[frozenset[str]] = frozenset(
    """a all an and as before by command following for from if in inside into is it of on once
    or package packages the then this to using via when which with your""".split()
)


@dataclass(frozen=True)
class Install:
    """One command of a document that installs packages."""

    # pip, conda or npm
    tool: str
    # As written, for example "flask==2.0".
    packages: tuple[str, ...]
    # Options that say where they come from.
    options: tuple[str, ...]
    # Files after "-r", from the top of the project.
    lists: tuple[str, ...]
    file: str
    line: int


def typed(text: str) -> Iterator[tuple[str, int]]:
    """The commands between backticks, in blocks and on lines of their own."""

    waiting = ""
    for number, line in enumerate(text.splitlines(), 1):
        line = waiting + re.sub(r"</?(?:code|pre|kbd)\b[^>]*>", "`", line)
        waiting = ""
        if line.endswith("\\"):
            waiting = line[:-1] + " "
            continue
        quoted = re.findall(r"`+([^`]+)`+", line)
        for candidate in quoted or [line.strip("`")]:
            candidate = _PROMPT.sub("", re.sub(r"\s#.*$", "", candidate))
            for piece in pieces(candidate):
                yield piece, number


def installs_in(text: str, file: str) -> list[Install]:
    """Every install command of one document that names what it installs."""

    listed = _listed(text, file)
    if "install" not in text and " add " not in text:
        return listed
    found = []
    for command, line in typed(text):
        match = _INSTALL.fullmatch(command)
        one = _parsed(match, file, line) if match else None
        if one is not None and (one.packages or one.lists):
            found.append(one)
    return found + listed


# "### Requirements", "**Dependencies:**" or a line that says only "Requirements"
_SECTION: Final = re.compile(
    r"^\s*(?:#+\s.*?|[*_]{0,3})\b(?:requirements?|dependencies|prerequisites|environment|packages|"
    r"libraries)\b[\w ()&/,]{0,25}[:*_#]*\s*$",
    re.IGNORECASE,
)
# "- torch 2.4.1+cu118", "* numpy>=1.20" or "scipy==1.10"
_ITEM: Final = re.compile(
    r"^\s*(?P<bullet>(?:[-*+]|\d+[.)])\s+)?[`*_]*(?P<name>[A-Za-z][\w.-]*)[`*_]*\s*"
    r"(?P<how>==|>=|~=|=|≥|:|\(|@|v(?=\d))?\s*v?(?P<version>\d+(?:\.\d+)*)?(?:\+\w+)?\s*"
    r"(?P<more>\+|(?:or|and) (?:higher|newer|later|above|up))?\)?[`*_.;,]*\s*$",
    re.IGNORECASE,
)
_ALIASES: Final[dict[str, str]] = {
    "cv2": "opencv-python",
    "opencv": "opencv-python",
    "pil": "Pillow",
    "pytorch": "torch",
    "skimage": "scikit-image",
    "sklearn": "scikit-learn",
}
_NO_PACKAGES: Final[frozenset[str]] = frozenset(
    """python python3 cuda cudnn conda anaconda miniconda pip git linux ubuntu windows macos node
    nodejs npm docker gcc cmake ffmpeg""".split()
)


def _listed(text: str, file: str) -> list[Install]:
    """The packages that a document lists with their versions instead of with a command."""

    found = []
    inside = False
    for number, line in enumerate(text.splitlines(), 1):
        if _SECTION.match(line):
            inside = True
            continue
        if re.match(r"^#+\s", line):
            inside = False
        match = _ITEM.match(line) if inside else None
        if match is None or not (match["bullet"] or match["how"] == "=="):
            continue
        name = _ALIASES.get(match["name"].lower(), match["name"])
        if name.lower() in _NO_PACKAGES:
            continue
        version = match["version"] or ""
        open_ = match["how"] in {">=", "≥"} or match["more"]
        if "." in version:
            name += f"{'>=' if open_ else '=='}{version}"
        found.append(Install("pip", (name,), (), (), file, number))
    return found


def _parsed(match: re.Match[str], file: str, line: int) -> Install | None:
    tool = "conda" if match["conda"] else "npm" if match["node"] else "pip"
    pattern = _NODE_PACKAGE if tool == "npm" else _REQUIREMENT
    packages: list[str] = []
    options: list[str] = []
    lists: list[str] = []
    arguments = iter(words(match["rest"].replace("\\", "/")))
    for argument in arguments:
        argument = argument.rstrip(".,;:") if argument not in {".", ".."} else argument
        name, equals, value = argument.partition("=")
        if argument.startswith("-"):
            asks = name in _SOURCES or name in _VALUES or name in {"-r", "--requirement"}
            if tool == "conda" and name == "-c" or asks and not equals:
                value = next(arguments, "")
            if name in _SOURCES:
                options += [name, value]
            elif name in {"-r", "--requirement"} and value:
                lists.append(value)
            elif name in {"--pre", "--no-deps"}:
                options.append(name)
        elif argument.lower() in _PROSE:
            break
        elif re.match(r"(?:git\+)?(?:https?|ssh)://", argument):
            packages.append(argument)
        elif argument.startswith((".", "/")):
            # The project itself.
            continue
        elif argument.endswith(".txt") and tool == "pip":
            lists.append(argument)
        elif pattern.fullmatch(argument):
            packages.append(argument)
        else:
            # A placeholder such as "<package>".
            return None
    folder = posixpath.dirname(file)
    paths = tuple(posixpath.normpath(posixpath.join(folder, name)) for name in lists)
    return Install(tool, tuple(packages), tuple(options), paths, file, line)


def installs(folder: Folder) -> list[Install]:
    """What the README next to the code tells people to install, then the one at the top."""

    found: list[Install] = []
    for path in dict.fromkeys((folder.path, ".")):
        here = Folder(folder.tree, path)
        name = here.first(*_READMES)
        if name:
            found += installs_in(here.text(name) or "", here.full(name))
    return found


# --- programs that people are told to start --------------------------------------------


@dataclass(frozen=True)
class Start:
    """One command of the README that starts a Python program of the project."""

    command: str
    # The program's file, relative to the folder.
    file: str
    document: str
    # Whether the arguments fit the project as it is.
    ready: bool
    # Whether it only prepares, trains or checks something.
    helper: bool


_RUN: Final = re.compile(
    r"(?:(?:uv|poetry|pipenv|pdm)\s+run\s+)?(?:"
    r"(?P<python>python[\d.]*|py(?:\s+-[\d.]+)?)\s+(?:-u\s+)?"
    r"(?:-m\s+(?P<module>[\w.]+)|(?P<file>[\w./-]+\.py))"
    r"|(?P<tool>streamlit\s+run|chainlit\s+run|gradio|fastapi\s+(?:dev|run))\s+"
    r"(?P<page>[\w./-]+\.py)"
    r"|(?P<server>uvicorn|gunicorn|hypercorn|daphne)\s+(?P<app>[\w.]+:\w+(?:\(\))?)"
    r")(?P<rest>(?:\s+\S+)*)"
)
# These prepare, train or check something; the program itself is another file.
_HELPER: Final = re.compile(
    r"(?:^|/)(?:setup|install|download|prepare|preprocess|process|train|test|convert|export|eval|"
    r"evaluate|benchmark|migrate|init|create|seed|generate|make|build|collect|scrape|clean|manage|"
    r"finetune|fine_tune|fetch|get|encode|extract)\w*\.py$"
)
_PLACEHOLDER: Final = re.compile(
    r"[<>{}\[\]$*|%]|\.\.\.|\b(?:path[/_ ]?to|your|example\.com|xxx+|foo|bar)(?![a-z])",
    re.IGNORECASE,
)


def _ready(arguments: list[str], folder: Folder) -> bool:
    """Whether the arguments of an example fit the project as it is."""

    before = ""
    for argument in arguments:
        if _PLACEHOLDER.search(argument):
            return False
        value = argument.partition("=")[2] if argument.startswith("-") else argument
        path = "/" in value or bool(re.search(r"\.[A-Za-z]\w{0,4}$", value))
        if path and "://" not in value and not folder.has(value.removeprefix("./")):
            # The program itself makes the files that it writes to.
            if not re.search(r"out|save|log|dest|result|port|host|bind", before + argument):
                return False
        before = argument
    return True


def starts(folder: Folder) -> list[Start]:
    """How the README tells people to start the programs in this folder."""

    found: dict[str, Start] = {}
    prefix = "" if folder.path == "." else folder.path + "/"
    for place in dict.fromkeys((folder.path, ".")):
        here = Folder(folder.tree, place)
        name = here.first(*_READMES)
        text = here.text(name) if name else None
        for command, _ in typed(text or ""):
            match = _RUN.fullmatch(command.replace("\\", "/"))
            if match is None:
                continue
            file = _file_of(match, folder, prefix)
            if file is None:
                continue
            arguments = words(match["rest"])
            kept = [item for item in arguments if item not in {"--reload", "--debug"}]
            ready = _ready(kept, folder)
            command = _spelled(match, file, kept if ready else [])
            helper = bool(_HELPER.search(file))
            found.setdefault(command, Start(command, file, here.full(name or ""), ready, helper))
    return sorted(found.values(), key=lambda one: (one.helper, not one.ready))


def _file_of(match: re.Match[str], folder: Folder, prefix: str) -> str | None:
    """The file that a command starts, when the project has it."""

    name = match["file"] or match["page"]
    if name:
        name = posixpath.normpath(name)
        return folder.first(name, name.removeprefix(prefix) if prefix else name)
    module = (match["module"] or match["app"].split(":")[0]).replace(".", "/")
    if match["module"]:
        return folder.first(f"{module}/__main__.py", f"{module}.py")
    return folder.first(f"{module}.py", f"{module}/__init__.py", f"{module}/asgi.py")


def _spelled(match: re.Match[str], file: str, arguments: list[str]) -> str:
    if match["python"]:
        what = f"python -m {match['module']}" if match["module"] else f"python {file}"
    elif match["tool"]:
        what = f"{re.sub(r'\s+', ' ', match['tool'])} {file}"
    else:
        what = f"{match['server']} {match['app']}"
    quoted = [f'"{item}"' if re.search(r"[^\w./:=@,+-]", item) else item for item in arguments]
    return " ".join([what, *quoted])


__all__ = ["Install", "Start", "installs", "installs_in", "starts", "typed"]
