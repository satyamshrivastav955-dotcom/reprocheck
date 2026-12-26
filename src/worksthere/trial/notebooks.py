"""Jupyter notebooks: the code in them, and what Jupyter prints when a cell fails.

"Run All" in a new session is the first thing other people do with a notebook, and often
the last thing its author tries: their own session still knows every old variable.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Final

# A notebook that still runs after so many seconds has not failed.
SECONDS: Final[float] = 300.0
MOST: Final[int] = 10
PACKAGES: Final[tuple[str, ...]] = ("nbclient", "ipykernel", "ipywidgets")
# Modules that everybody who opens a notebook has.
PROVIDED: Final[frozenset[str]] = frozenset(
    "IPython ipykernel ipywidgets traitlets jupyter_client jupyter_core nbformat nbclient".split()
)
# Cells that start with one of these are still Python.
_STILL_PYTHON: Final = re.compile(r"%%(?:time|timeit|capture|prun|memit|mprun|lprun|debug)\b")
_COMMAND: Final = re.compile(r"^([ \t]*)(?:[%!?](?:[^\n]*\\\n)*[^\n]*|[\w.]+\?{1,2}[ \t]*)$", re.M)
_ANSWER: Final = re.compile(r"^([ \t]*[\w, ]+=[ \t]*)[!%](?:[^\n]*\\\n)*[^\n]*$", re.M)


@dataclass(frozen=True)
class Notebook:
    """What a notebook would run."""

    language: str
    # Every code cell that is not empty; Jupyter numbers them in this order.
    cells: tuple[str, ...]
    # The error that a cell showed when its author ran it and then went on with later cells.
    shown: tuple[str, ...] = ()

    def expects(self, stop: Stop) -> bool:
        """Whether a lesson shows this error on purpose."""

        if re.search(
            r"#.*\b(?:error|exception|raises?|fails?|not work)\b", stop.line, re.IGNORECASE
        ):
            return True
        name = stop.error.partition(":")[0].strip().rpartition(".")[2]
        shown = self.shown[stop.cell - 1] if 0 < stop.cell <= len(self.shown) else ""
        return bool(shown) and shown == name and name not in _NOT_SHOWN

    @cached_property
    def code(self) -> str:
        return "\n".join(self.cells)

    def cell(self, line: int) -> int:
        """The number of the cell that holds a line of :attr:`code`."""

        for number, text in enumerate(self.cells, 1):
            line -= text.count("\n") + 1
            if line <= 0:
                return number
        return len(self.cells)

    @property
    def python(self) -> bool:
        return self.language == "python"

    @cached_property
    def installed(self) -> set[str]:
        """Names of the packages that it installs itself."""

        found = set()
        for match in re.finditer(
            r"[%!]\s*(?:(?:uv )?pip3?|conda|mamba)\s+install\s+([^\\\"\n]+)", self.code
        ):
            found |= {re.split(r"[\[<>=!~ ;]", name)[0] for name in match[1].split()}
        return {name for name in found if name and not name.startswith("-")}

    @property
    def fetches(self) -> bool:
        """It may bring its own modules along while it runs."""

        return bool(
            re.search(
                r"git clone|\bwget\b|\bcurl\b|\bgdown\b|%%writefile|sys\.path|\burlretrieve\b",
                self.code,
            )
        )


def read(text: str) -> Notebook:
    """The code of a notebook; raises ``ValueError`` when it is not one."""

    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a notebook")
    cells = data.get("cells")
    if not isinstance(cells, list):
        # Until 2014 the cells were kept in "worksheets".
        sheets = data.get("worksheets")
        if not isinstance(sheets, list):
            raise ValueError("not a notebook")
        cells = [cell for sheet in sheets if isinstance(sheet, dict) for cell in sheet["cells"]]
    found = _sources(cells)
    # Without a later cell that ran, the author may just have given up here.
    last = max((number for number, (_, ran, _) in enumerate(found) if ran), default=0)
    shown = tuple(error if number < last else "" for number, (_, _, error) in enumerate(found))
    return Notebook(_language(data), tuple(text for text, _, _ in found), shown)


# What is missing on one computer is not a lesson.
_NOT_SHOWN: Final[frozenset[str]] = frozenset(
    """ModuleNotFoundError ImportError FileNotFoundError ConnectionError HTTPError OSError
    PermissionError RuntimeError KeyboardInterrupt CalledProcessError""".split()
)


def _sources(cells: list[Any]) -> list[tuple[str, bool, str]]:
    """The code of every cell, whether it left a result, and the error it showed."""

    found = []
    for cell in cells:
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        details = cell.get("metadata")
        tags = details.get("tags") if isinstance(details, dict) else None
        if isinstance(tags, list) and "skip-execution" in tags:
            continue
        source = cell.get("source", cell.get("input", ""))
        text = "".join(map(str, source)) if isinstance(source, list) else str(source)
        if text.strip():
            outputs = cell.get("outputs")
            results = [item for item in outputs or () if isinstance(item, dict)]
            errors = [
                str(item.get("ename", ""))
                for item in results
                if item.get("output_type") in {"error", "pyerr"}
            ]
            found.append((text, len(results) > len(errors), errors[0] if errors else ""))
    return found


def _language(data: dict[str, Any]) -> str:
    details = data.get("metadata")
    details = details if isinstance(details, dict) else {}
    for table, key in (("kernelspec", "language"), ("language_info", "name")):
        value = details.get(table)
        if isinstance(value, dict) and isinstance(value.get(key), str):
            return str(value[key]).lower()
    return "python"


# --- the code of a cell ----------------------------------------------------------------


def python(cell: str) -> str:
    """A cell as plain Python with the same lines; commands for the shell do nothing."""

    if cell.lstrip().startswith("%%") and not _STILL_PYTHON.match(cell.lstrip()):
        return "\n" * cell.count("\n")

    def nothing(match: re.Match[str], word: str) -> str:
        return match[1] + word + "\n" * match[0].count("\n")

    text = _COMMAND.sub(lambda match: nothing(match, "pass"), cell)
    return _ANSWER.sub(lambda match: nothing(match, "None"), text)


_SCOPES: Final = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def names_made(cell: str) -> set[str]:
    """The names that other cells can use after this one has run."""

    text = python(cell)
    try:
        waiting: list[ast.AST] = list(ast.parse(text).body)
    except (SyntaxError, ValueError, RecursionError):
        return set(re.findall(r"^(?:def |class |import )?(\w+)(?=\s*(?:[=(:]|$))", text, re.M))
    found: set[str] = set()
    while waiting:
        node = waiting.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            found |= {(alias.asname or alias.name).split(".")[0] for alias in node.names}
        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store):
                found.add(node.id)
        elif not isinstance(node, _SCOPES):
            waiting += ast.iter_child_nodes(node)
    return found


# --- what Jupyter prints ---------------------------------------------------------------

_FAILED: Final = re.compile(
    r"^nbclient\.exceptions\.CellExecutionError: [^\n]*\n-{18}\n(?P<code>.*?)\n-{18}\n", re.M | re.S
)
# "Cell In[3], line 2" is today's form; older versions wrote "Input In [3]".
CELL: Final = re.compile(r"^[ \t]*(?:Cell |Input )In ?\[(?P<number>\d+)\]", re.M)
_HEAD: Final = re.compile(r"^(\w[\w.]*)\s*Traceback \(most recent call last\)$", re.M)
# Errors in the text of a cell come before anything ran, so they have no such line.
_IN_TEXT: Final = ("SyntaxError", "IndentationError", "TabError", "UsageError")


def cell_report(output: str, home: str) -> str | None:
    """What the failing cell printed, without Jupyter's own messages."""

    found = _FAILED.search(output)
    return output[found.end() :].replace("~/", home + "/") if found else None


@dataclass(frozen=True)
class Stop:
    """Where and why "Run All" ended."""

    # The cell that was running, or 0, the line in it, and the last line of the message.
    cell: int
    line: str
    error: str


def stop(output: str, cells: tuple[str, ...]) -> Stop | None:
    """Read what Jupyter printed about the cell that failed."""

    found = _FAILED.search(output)
    if found is None:
        return None
    report = output[found.end() :]
    heads = list(_HEAD.finditer(report))
    # Of several exceptions, one raised from the other, the last one ended the cell.
    first = CELL.search(report, heads[-1].end() if heads else 0)
    line = ""
    if first is not None:
        number = int(first["number"])
        following = report[first.end() :]
        arrow = re.search(r"^-+> \d+ ?([^\n]*)", following, re.M)
        plain = re.match(r"[^\n]*\n([^\n]*)", following)
        line = arrow[1] if arrow else plain[1] if plain else ""
    else:
        code = found["code"].strip()
        number = next((n for n, cell in enumerate(cells, 1) if cell.strip() == code), 0)
    kinds = (heads[-1][1],) if heads else _IN_TEXT
    errors = [
        text.strip()
        for text in report.splitlines()
        if text.startswith(kinds) and not _HEAD.match(text)
    ]
    return Stop(number, line.strip(), errors[-1] if errors else "")


__all__ = [
    "CELL",
    "MOST",
    "Notebook",
    "PACKAGES",
    "PROVIDED",
    "SECONDS",
    "Stop",
    "cell_report",
    "names_made",
    "python",
    "read",
    "stop",
]
