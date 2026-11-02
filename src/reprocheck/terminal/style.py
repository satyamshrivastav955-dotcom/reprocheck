"""Stream-aware styling, safe text, and width-aware wrapping.

Output uses the terminal's default colors plus one accent (basic cyan) and bold.
State is always carried by words; styling never changes meaning.
"""

from __future__ import annotations

import os
import re
import shutil
import textwrap
from typing import TextIO

_ESCAPE = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-_])")
_CONTROLS = re.compile(
    "["
    + "".join(
        f"{chr(a)}-{chr(b)}"
        for a, b in ((0x00, 0x08), (0x0B, 0x1F), (0x7F, 0x9F), (0x202A, 0x202E), (0x2066, 0x2069))
    )
    + "]"
)
# Only two styles exist.  Legacy semantic names stay accepted (unstyled) so that
# callers written for the earlier multi-color palette keep working.
COLORS = {"accent": "36", "strong": "1"}
_UNSTYLED = frozenset({"muted", "good", "warn", "error"})
ALLOWED_SEQUENCES = ("\x1b[36m", "\x1b[1m", "\x1b[0m")


def safe_text(value: object) -> str:
    return _CONTROLS.sub("", _ESCAPE.sub("", str(value)))


def color_enabled(stream: TextIO, mode: str = "auto") -> bool:
    if "NO_COLOR" in os.environ or os.environ.get("TERM", "").lower() == "dumb":
        return False
    return mode == "always" or (mode == "auto" and stream.isatty())


def terminal_width(stream: TextIO | None = None) -> int:
    columns = getattr(stream, "columns", None)
    if isinstance(columns, int) and columns > 0:
        return max(20, columns)
    return max(20, shutil.get_terminal_size(fallback=(80, 24)).columns)


def paint(value: str, style: str, enabled: bool = False) -> str:
    if not enabled or style in _UNSTYLED or style not in COLORS:
        return value
    return f"\x1b[{COLORS[style]}m{value}\x1b[0m"


def wrap(value: object, width: int, indent: str = "", subsequent: str | None = None) -> list[str]:
    return textwrap.wrap(
        safe_text(value),
        width=max(12, width),
        initial_indent=indent,
        subsequent_indent=indent if subsequent is None else subsequent,
        break_on_hyphens=False,
        break_long_words=True,
    ) or [indent.rstrip()]


def short_digest(value: object, length: int = 12) -> str:
    text = safe_text(value)
    return text if len(text) <= length else text[:length] + "..."


def truncate_middle(value: object, width: int) -> str:
    """Shorten ``value`` to ``width`` characters, keeping the start and the end."""

    text = safe_text(value)
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    keep = width - 3
    head = keep // 2
    return text[:head] + "..." + text[len(text) - (keep - head) :]


def duration(milliseconds: int | float | None) -> str:
    if milliseconds is None:
        return "-"
    seconds = milliseconds / 1000
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes}m{rest:02d}s"


def known_terminal_size(stream: TextIO | None) -> tuple[int, int] | None:
    """Return ``(columns, rows)`` only when the stream positively reports a size.

    Unlike :func:`terminal_width`, nothing is guessed: a pipe, a file, a console
    that cannot report its size, or any error gives ``None``.
    """

    columns = getattr(stream, "columns", None)
    rows = getattr(stream, "rows", None)
    if isinstance(columns, int) and isinstance(rows, int) and columns > 0 and rows > 0:
        return columns, rows
    try:
        if stream is None or not stream.isatty():
            return None
        size = os.get_terminal_size(stream.fileno())
    except (AttributeError, OSError, ValueError):
        return None
    return (size.columns, size.lines) if size.columns > 0 and size.lines > 0 else None


def rule(width: int) -> str:
    """A subtle separator, indented two spaces and never wider than the terminal."""

    return "  " + "-" * max(1, min(60, width - 4))
