"""The first screen: what WorksThere is, what to run first, and what is safe.

Three layouts share one set of copy: a ``wordmark`` layout for terminals whose
size is positively known to be large enough, a ``standard`` text layout, and a
``narrow`` layout.  Only the Python standard library is used.
"""

from __future__ import annotations

import os
import re
import sys
import textwrap
from collections.abc import Sequence
from typing import TextIO

from .terminal.style import color_enabled as _color_enabled
from .terminal.style import known_terminal_size, paint, rule, terminal_width

WORDMARK_MIN_COLUMNS = 70
WORDMARK_MIN_ROWS = 26
STANDARD_MIN_COLUMNS = 70

# Five rows per glyph; "#" is ink, "." is blank.
_GLYPHS = {
    "W": ("#...#", "#...#", "#.#.#", "##.##", "#...#"),
    "O": (".##.", "#..#", "#..#", "#..#", ".##."),
    "R": ("###.", "#..#", "###.", "#.#.", "#..#"),
    "K": ("#..#", "#.#.", "##..", "#.#.", "#..#"),
    "S": (".###", "#...", ".##.", "...#", "###."),
    "T": ("###", ".#.", ".#.", ".#.", ".#."),
    "H": ("#..#", "#..#", "####", "#..#", "#..#"),
    "E": ("####", "#...", "###.", "#...", "####"),
}
_STARTERS = (
    ("worksthere scan .", "inspect the project; runs none of its code"),
    ("worksthere plan .", "review an experiment before anything runs"),
    ("worksthere doctor", "check which tools are installed"),
    ("worksthere --help", "all commands and options"),
)
_STEPS = (
    ("1", "Inspect", "scan reads files only"),
    ("2", "Approve", "plan shows exact commands; runs only after approval"),
    ("3", "Compare", "compares artifacts; --receipt FILE saves the evidence"),
)
_NARROW = (
    "worksthere {version}",
    "Python build reproducibility.",
    "Build twice. Compare. Explain.",
    "",
    "GET STARTED",
    "  worksthere scan .",
    "    read-only; runs no project code",
    "  worksthere plan .",
    "    review before anything runs",
    "  worksthere doctor",
    "    check installed tools",
    "  worksthere --help",
    "    all commands and options",
    "",
    "HOW IT WORKS",
    "  1 Inspect  2 Approve  3 Compare",
    "  Nothing runs until you approve",
    "  a plan.",
    "",
    "Tip: start with",
    "  worksthere scan .",
)
_HEADINGS = ("GET STARTED", "HOW IT WORKS")
_COMMANDS = re.compile("(" + "|".join(re.escape(command) for command, _ in _STARTERS) + ")")
_UNSET: tuple[int, int] | None = (0, 0)


def color_enabled(stream: TextIO | None = None) -> bool:
    return _color_enabled(stream or sys.stdout)


def layout_for(
    *, width: int, size: tuple[int, int] | None, tty: bool, dumb: bool, plain: bool
) -> str:
    """Pick ``"wordmark"``, ``"standard"`` or ``"narrow"``.

    The wordmark needs a TTY and a size that the terminal itself reported; an
    unknown size always gives the standard text layout.
    """

    if width < STANDARD_MIN_COLUMNS:
        return "narrow"
    if tty and not dumb and not plain and size is not None:
        columns, rows = size
        if columns >= WORDMARK_MIN_COLUMNS and rows >= WORDMARK_MIN_ROWS:
            return "wordmark"
    return "standard"


def _wordmark_rows() -> list[tuple[str, str]]:
    def render(word: str, row: int) -> str:
        return " ".join(_GLYPHS[letter][row] for letter in word).replace(".", " ")

    return [("  " + render("WORKS", row) + " ", render("THERE", row).rstrip()) for row in range(5)]


def _body(width: int) -> list[str]:
    lines = [
        "  Do two independent builds make the same artifacts?",
        "  If not, see what changed.",
        rule(width),
        "  GET STARTED",
    ]
    lines += [f"    {command}   {description}" for command, description in _STARTERS]
    lines += [rule(width), "  HOW IT WORKS"]
    lines += [f"    {number}  {name}  {text}" for number, name, text in _STEPS]
    lines += [rule(width), "  Tip: start with worksthere scan ."]
    return lines


def _narrow(width: int, version: str) -> list[str]:
    lines: list[str] = []
    for template in _NARROW:
        text = template.format(version=version) if "{version}" in template else template
        if not text:
            lines.append("")
            continue
        indent = len(text) - len(text.lstrip())
        lines.extend(
            textwrap.wrap(
                text,
                width,
                subsequent_indent=" " * (indent + 2),
                break_long_words=True,
                break_on_hyphens=False,
            )
            or [""]
        )
    return lines


def _tint(line: str) -> str:
    stripped = line.strip()
    if stripped in _HEADINGS:
        return line.replace(stripped, paint(stripped, "accent", True))
    return _COMMANDS.sub(lambda match: paint(match.group(1), "accent", True), line)


def render_welcome(
    version: str,
    *,
    color: bool | None = None,
    stream: TextIO | None = None,
    width: int | None = None,
    size: tuple[int, int] | None = _UNSET,
    tty: bool | None = None,
    plain: bool = False,
    allow_wordmark: bool = True,
    extra: Sequence[str] = (),
) -> str:
    """Render the welcome screen.

    ``size`` and ``tty`` default to what ``stream`` reports; tests pass them
    explicitly so that no environment is read.  ``size=None`` means "unknown".
    """

    output = stream or sys.stdout
    enabled = color_enabled(output) if color is None else color
    columns = max(20, width if width is not None else terminal_width(output))
    if size == _UNSET:
        size = known_terminal_size(output)
    if tty is None:
        try:
            tty = bool(output.isatty())
        except (AttributeError, ValueError):
            tty = False
    dumb = os.environ.get("TERM", "").lower() == "dumb"
    layout = layout_for(
        width=columns,
        size=size if allow_wordmark else None,
        tty=tty,
        dumb=dumb,
        plain=plain,
    )

    lines: list[str] = []
    if layout == "narrow":
        lines = _narrow(columns, version)
    elif layout == "wordmark":
        for left, right in _wordmark_rows():
            lines.append((left + paint(right, "accent", enabled)).rstrip())
        lines += ["", "  Python build reproducibility. Build twice. Compare. Explain.", ""]
        lines += _body(columns)
    else:
        lines = [f"worksthere {version}  Python build reproducibility"]
        lines += ["Build twice. Compare. Explain.", ""]
        lines += _body(columns)
    if enabled:
        lines = [line if "\x1b" in line else _tint(line) for line in lines]
    for text in extra:
        lines.append(text)
    return "\n".join(lines) + "\n"


__all__ = ["color_enabled", "layout_for", "render_welcome"]
