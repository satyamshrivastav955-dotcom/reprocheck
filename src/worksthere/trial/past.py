"""The packages of the day on which a project was last changed.

Without a lockfile everybody gets the newest packages, and these may be years younger
than the code.  Repeating a failed check with the packages of that day shows whether this
is the reason, and which versions work.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Final

from .. import versions
from .causes import Cause, Edit
from .languages.python import Project, requirement_name
from .plan import Part
from .pyimports import normalized, package_for, scan
from .tree import Folder

# Within a month packages hardly change their ways.
_RECENT: Final = timedelta(days=30)
# Half a year after its release nearly every package supports a Python version.
_PYTHON: Final[tuple[tuple[date, int], ...]] = (
    (date(2020, 4, 14), 8),
    (date(2021, 4, 5), 9),
    (date(2022, 4, 4), 10),
    (date(2023, 4, 24), 11),
    (date(2024, 4, 2), 12),
)
# The day on which a Node version became the recommended one.
_NODE: Final[tuple[tuple[date, int], ...]] = (
    (date(2021, 10, 26), 16),
    (date(2022, 10, 25), 18),
    (date(2023, 10, 24), 20),
    (date(2024, 10, 29), 22),
)
_NODE_LOCKS: Final[tuple[str, ...]] = (
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lock",
    "bun.lockb",
)
# Failures that other versions of the packages can explain.
_MAYBE: Final[frozenset[str]] = frozenset(
    {
        "dependency-changed",
        "compile-error",
        "notebook-error",
        "conflict",
        "no-such-version",
        "runtime-version",
    }
)


def spoken(day: date) -> str:
    """``4 March 2023``, in English on every computer."""

    names = (
        "January February March April May June July August September October November December"
    ).split()
    return f"{day.day} {names[day.month - 1]} {day.year}"


def may_help(part: Part, day: date | None, reason: Cause | None) -> bool:
    """Whether the packages of an earlier day can change this failure at all."""

    if day is None or part.language not in {"python", "node"}:
        return False
    if date.today() - day < _RECENT:
        return False
    if reason is None or reason.fault == "project" and reason.id in _MAYBE:
        return True
    # A name on PyPI may have stood for something else in the past.
    return reason.id == "missing-file" and "on PyPI has no" in reason.headline


def runtime(folder: Folder, part: Part, day: date) -> str:
    """The version of the language for that day, unless the project names one."""

    current = part.runtime.partition(" ")[2]
    if part.language == "python" and current == f"3.{versions.DEFAULT_PYTHON}":
        request = versions.python_version(folder)
        if request is not None and request.source != "requires-python":
            return current
        minor = _usual(_PYTHON, day)
        asked = versions.requires_python(folder)
        allows = versions.python_allows(asked) if asked else None
        while allows is not None and minor < versions.DEFAULT_PYTHON and not allows((3, minor)):
            minor += 1
        return f"3.{minor}"
    if part.language == "node" and current == str(versions.DEFAULT_NODE):
        return current if versions.node_version(folder) else str(_usual(_NODE, day))
    return current


def _usual(table: tuple[tuple[date, int], ...], day: date) -> int:
    return max((version for since, version in table if since <= day), default=table[0][1])


def rewind(folder: Folder, part: Part, day: date) -> None:
    """Let the steps of a part install what was there on that day.

    Nothing changes when a lockfile already does this, or when the tool has no such option.
    """

    moment = f"{day.isoformat()}T23:59:59Z"
    if part.language == "python" and part.manager in {"pip", "uv"} and not folder.first("uv.lock"):
        part.env["UV_EXCLUDE_NEWER"] = part.env["PIP_UPLOADED_PRIOR_TO"] = moment
        # As pip does it: the best version of all indexes, not of the first one.
        part.env["UV_INDEX_STRATEGY"] = "unsafe-best-match"
        part.steps = [replace(step, command=with_uv(step.command)) for step in part.steps]
    if part.language == "node" and part.manager == "npm" and not folder.first(*_NODE_LOCKS):
        part.env["npm_config_before"] = moment


def rewound(part: Part) -> bool:
    return bool({"UV_EXCLUDE_NEWER", "npm_config_before"} & set(part.env))


_PIP: Final = re.compile(
    r"(?<![\w./-])(?:python[\d.]* -m )?(?<!uv )pip3? install\b(?P<rest>[^\n;&|]*)"
)

# Options that uv does not have, or does not need.
_ONLY_PIP: Final = re.compile(
    r" (?:--user|--progress-bar[ =]\S+|--use-\S+|--root-user-action\S*|--prefer-binary|-I|"
    r"--ignore-installed|--no-warn-\S+|--disable-pip-version-check|--no-python-version-warning)"
    r"(?= |$)"
)


def with_uv(command: str) -> str:
    """The same command for uv: older versions of pip cannot go back in time."""

    def change(match: re.Match[str]) -> str:
        return f"uv pip install{_ONLY_PIP.sub('', match['rest'])}"

    return _PIP.sub(change, command)


# --- what is different -----------------------------------------------------------------


def installed(part: Part, run: Callable[[str], str]) -> dict[str, str]:
    """The installed packages with their versions; ``run`` starts a command in the room."""

    if part.language == "python":
        found = re.findall(r"^([\w.-]+)==(\S+)$", run("uv pip freeze"), re.MULTILINE)
        return {normalized(name): version for name, version in found}
    if part.language == "node" and part.manager == "npm":
        text = run("npm ls --depth=0 --json 2> /dev/null")
        try:
            table = json.loads(text[text.index("{") :]).get("dependencies", {})
            return {name: item["version"] for name, item in table.items() if "version" in item}
        except (ValueError, AttributeError, TypeError):
            return {}
    return {}


@dataclass(frozen=True)
class Move:
    """One package that has another version today."""

    name: str
    then: str
    now: str
    # Named or imported by the project itself, and not only by other packages.
    direct: bool = True

    @property
    def big(self) -> bool:
        """Whether the first number changed, which stands for a new way to use it."""

        return self.then.split(".")[0] != self.now.split(".")[0]


def moves(folder: Folder, part: Part, then: dict[str, str], now: dict[str, str]) -> list[Move]:
    """What changed, the most telling packages first."""

    direct = set(then)
    if part.language == "python":
        declared = set(Project(folder).declared())
        modules = scan(folder, folder.match("*.ipynb")).outside
        direct = declared | {normalized(package_for(name)) for name in modules}
    found = [
        Move(name, version, now.get(name, ""), name in direct)
        for name, version in then.items()
        if now.get(name, "") != version
    ]
    return sorted(found, key=lambda move: (not move.direct, not move.big, move.name))


def _some(texts: list[str], count: int) -> str:
    more = len(texts) - count
    return ", ".join(texts[:count]) + (f" and {more} more" if more > 0 else "")


def changed(
    folder: Folder, now: Part, then: Part, reason: Cause | None, day: date, found: list[Move]
) -> Cause:
    """What to tell somebody whose project worked on that day and does not work today."""

    other = now.runtime != then.runtime
    title, _, version = then.runtime.partition(" ")
    if reason is not None and reason.id == "dependency-changed":
        headline, details = reason.headline, [f"With the packages of {spoken(day)} it works."]
    elif found:
        headline = f"It works with the packages of {spoken(day)}, but not with those of today."
        details = ["That was the day of the project's last change."]
    else:
        headline = f"It works with {then.runtime}, but not with {now.runtime}."
        details = [f"{then.runtime} was usual when the project was last changed, {spoken(day)}."]
    seen = [move for move in found if move.now]
    if seen:
        texts = [f"{move.name} {move.then} → {move.now}" for move in seen]
        details.append(f"Changed since then: {_some(texts, 4)}.")
    if other and found:
        details.append(f"It ran with {then.runtime} instead of {now.runtime}.")
    fix, edits = _pins(folder, then, found, day)
    if other:
        file = {"python": ".python-version", "node": ".nvmrc"}[then.language]
        fix.append(f"echo {version} > {file}")
        if edits:
            edits.append(Edit("write", folder.full(file), version))
    return Cause(
        "dependency-changed" if found else "runtime-version",
        headline,
        details=tuple(details),
        fix=tuple(fix),
        where=reason.where if reason is not None else "",
        subject=reason.subject if reason is not None else f"{title} {version}",
        edits=tuple(edits),
    )


def _pins(folder: Folder, part: Part, found: list[Move], day: date) -> tuple[list[str], list[Edit]]:
    """How to keep the versions that work: as a text, and as changes of a file."""

    if not found:
        return [], []
    if part.language == "node":
        return [
            f"npm install --before={day.isoformat()}",
            "git add package-lock.json",
        ], []
    if part.manager == "uv":
        return [
            f'Add exclude-newer = "{day.isoformat()}" to [tool.uv] in pyproject.toml, '
            "then run: uv lock"
        ], []
    project = Project(folder)
    texts = [f"{move.name}=={move.then}" for move in found]
    file = project.requirements[0] if project.requirements else ""
    if not file and project.packaged:
        place = "pyproject.toml" if project.table else "setup.py"
        return [f"Ask for these versions in {place}: {_some(texts, 6)}."], []
    file = file or "requirements.txt"
    fix = [f"Write the versions that work into {folder.full(file)}: {_some(texts, 6)}."]
    return fix, _edits(folder, file, found)


def _edits(folder: Folder, file: str, found: list[Move]) -> list[Edit]:
    """Exact versions for the lines of a requirements file, and lines for the others."""

    waiting = {move.name: move.then for move in found}
    edits = []
    path = folder.full(file)
    for number, line in enumerate((folder.text(file) or "").splitlines(), 1):
        name = requirement_name(line)
        if name in waiting and "://" not in line:
            text = line.strip()
            new = re.sub(
                r"^([\w.-]+(?:\s*\[[^\]]*\])?)[^;#]*?(\s*(?:[;#].*)?)$",
                rf"\g<1>=={waiting.pop(name)}\g<2>",
                text,
            )
            if new != text:
                edits.append(Edit("replace", path, new, number, text))
    return edits + [Edit("append", path, f"{name}=={v}") for name, v in waiting.items()]


__all__ = [
    "Move",
    "changed",
    "installed",
    "may_help",
    "moves",
    "rewind",
    "rewound",
    "runtime",
    "spoken",
    "with_uv",
]
