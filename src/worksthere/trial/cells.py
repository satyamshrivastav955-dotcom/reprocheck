"""Why a notebook stops when somebody else runs it from top to bottom."""

from __future__ import annotations

import re
from typing import Final

from .causes import Cause, Evidence
from .notebooks import names_made

# What people mean by these names when they forget the import.
_USUAL: Final[dict[str, str]] = {
    "np": "import numpy as np",
    "pd": "import pandas as pd",
    "plt": "import matplotlib.pyplot as plt",
    "sns": "import seaborn as sns",
    "tf": "import tensorflow as tf",
    "torch": "import torch",
}
_AGAIN: Final = "then choose Restart and Run All."


def _spot(e: Evidence) -> str:
    stop = e.stop
    return f"{e.notebook} cell [{stop.cell}]" if stop is not None and stop.cell else e.notebook


def _order(e: Evidence) -> Cause | None:
    """A variable that only the author's own session knew."""

    stop = e.stop
    match = re.match(r"NameError: name '(\w+)' is not defined", stop.error) if stop else None
    if stop is None or match is None or not stop.cell:
        return None
    name, where = match[1], _spot(e)
    makers = [number for number, cell in enumerate(e.cells, 1) if name in names_made(cell)]
    later = [number for number in makers if number > stop.cell]
    if later:
        return Cause(
            "cell-order",
            f"{where} uses {name}, which is only made later, in cell [{later[0]}].",
            details=("It worked because the cells were run in another order.",),
            fix=(f"Move the cell that makes {name} up, {_AGAIN}",),
            where=where,
            subject=name,
        )
    if makers:
        return None
    first = f"Add {_USUAL[name]} to" if name in _USUAL else f"Make {name} in"
    return Cause(
        "cell-order",
        f"{where} uses {name}, which no cell makes.",
        details=("An older session still knew it. A new one does not.",),
        fix=(f"{first} an earlier cell, {_AGAIN}",),
        where=where,
        subject=name,
    )


_ELSEWHERE: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"['\"](/content/drive/[^'\"\n]+)['\"]"), "in one person's Google Drive"),
    (re.compile(r"['\"](/content/[^'\"\n]+)['\"]"), "in one session of Google Colab"),
    (re.compile(r"['\"]((?:/kaggle|\.\.)/input/[^'\"\n]+)['\"]"), "on Kaggle"),
)


_UPLOAD: Final = re.compile(r"[Pp]lease (?:first )?upload (?:the |your )?['\"`]?([\w./-]*\w)")


def _asks_for_a_file(e: Evidence) -> Cause | None:
    """A file that everybody brings along, and the notebook itself says so."""

    match = _UPLOAD.search(e.stop.error) if e.stop else None
    if match is None:
        return None
    where = _spot(e)
    return Cause(
        "missing-file",
        f"{where} needs {match[1]}, and asks you to upload it.",
        "known",
        where=where,
        subject=match[1],
    )


def _elsewhere(e: Evidence) -> Cause | None:
    """A file that was uploaded to an online service, not to the project."""

    stop = e.stop
    if stop is None or "No such file" not in stop.error and "not exist" not in stop.error:
        return None
    for pattern, place in _ELSEWHERE:
        match = pattern.search(stop.error)
        if match is None:
            continue
        where = _spot(e)
        documented = e.facts.documented("kaggle", "kaggle.com") if "Kaggle" in place else None
        if documented:
            return Cause(
                "missing-file",
                f"{where} needs {match[1]} from Kaggle, as {documented} says.",
                "known",
                where=where,
                subject=match[1],
            )
        return Cause(
            "missing-file",
            f"{where} needs {match[1]}, which exists only {place}.",
            fix=("Add the file to the project, or say in the README where to get it.",),
            where=where,
            subject=match[1],
        )
    return None


def _not_valid(e: Evidence) -> Cause | None:
    if not e.notebook or not re.search(
        r"NotJSONError|does not appear to be JSON|Notebook is invalid|nbformat\S*ValidationError",
        e.output,
    ):
        return None
    conflict = re.search(r"^\s*<{7} ", e.facts.tree.text(e.notebook) or "", re.MULTILINE)
    return Cause(
        "compile-error",
        f"{e.notebook} is not a valid notebook, so Jupyter cannot open it.",
        details=("It contains the marks of a git merge conflict.",) if conflict else (),
        where=e.notebook,
        subject=e.notebook,
    )


def cell_error(e: Evidence) -> Cause | None:
    """Any other error: a notebook that stops here stops for everybody."""

    stop = e.stop
    if stop is None:
        return None
    where = _spot(e)
    return Cause(
        "notebook-error",
        f"{where} stops with {stop.error[:220] or 'an error'}",
        details=(f"The line is: {stop.line[:160]}",) if stop.line else (),
        where=where,
        subject=where,
    )


RULES: Final = (_not_valid, _order, _asks_for_a_file, _elsewhere)

__all__ = ["RULES", "cell_error"]
