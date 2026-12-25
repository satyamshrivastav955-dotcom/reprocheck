"""What a person sees: live progress, then the answer on one screen.

Finished lines go to standard output.  The moving part goes to standard error and only
to a real terminal, so a file or a pipe receives plain, complete lines.
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Iterable
from textwrap import shorten
from typing import Final, TextIO

from ..terminal.style import color_enabled, safe_text, terminal_width, truncate_middle, wrap
from .causes import Cause
from .languages.base import plural
from .plan import Part, Plan
from .runner import PartReport, Report, Result, Verdict, Watch, not_checked

_STYLES: Final[dict[str, str]] = {
    "accent": "36",
    "bad": "31",
    "bold": "1",
    "good": "32",
    "quiet": "2",
    "unsure": "33",
}
WORDS: Final[dict[Verdict, tuple[str, str]]] = {
    Verdict.WORKS: ("WORKS", "good"),
    Verdict.BROKEN: ("BROKEN", "bad"),
    Verdict.UNKNOWN: ("COULDN'T TELL", "unsure"),
}
_NAMES: Final[int] = 10
_MAX_WIDTH: Final[int] = 96
_FRAMES: Final[str] = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_LEAST_WAIT: Final[float] = 0.08
_DONE: Final[tuple[tuple[str, str], ...]] = (("install", "installs"), ("build", "builds"))


def duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m{rest:02d}s"


def _supports_unicode(stream: TextIO) -> bool:
    try:
        "✓✗⠋·│".encode(getattr(stream, "encoding", None) or "ascii")
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def _wants_color(stream: TextIO) -> bool:
    if "NO_COLOR" in os.environ:
        return False
    if os.environ.get("FORCE_COLOR") or os.environ.get("GITHUB_ACTIONS") == "true":
        return True
    return color_enabled(stream)


class Screen(Watch):
    """Draws one check after the other."""

    def __init__(
        self,
        out: TextIO | None = None,
        live: TextIO | None = None,
        *,
        plain: bool = False,
        verbose: bool = False,
        quiet: bool = False,
        compact: bool = False,
    ) -> None:
        self.out = out or sys.stdout
        self.moving = live or sys.stderr
        self.unicode = _supports_unicode(self.out) and not plain
        self.color = _wants_color(self.out) and not plain
        self.verbose = verbose
        self.quiet = quiet
        # Many projects: one line for each instead of one screen.
        self.compact = compact
        self.live = not (plain or verbose) and _is_terminal(self.moving)
        self.width = min(terminal_width(self.out), _MAX_WIDTH)
        self._drawn = 0
        self._name = ""
        self._text = ""
        self._last = ""
        self._started = 0.0
        self._painted = 0.0
        self._frame = 0
        self._title = ""
        self._widest = 0
        self._blank = True
        # The first sign of life, which main.py writes before this module is loaded.
        self._greeting = _is_terminal(self.moving) and _is_terminal(self.out)

    # --- pieces ------------------------------------------------------------------------

    def paint(self, text: str, *styles: str) -> str:
        if not self.color or not text:
            return text
        codes = ";".join(_STYLES[style] for style in styles)
        return f"\x1b[{codes}m{text}\x1b[0m"

    def mark(self, status: str) -> str:
        good, bad, other = ("✓", "✗", "-") if self.unicode else ("+", "x", "-")
        symbol, style = {
            "ok": (good, "good"),
            "failed": (bad, "bad"),
            "fixed": (bad, "bad"),
        }.get(status, (other, "quiet"))
        return self.paint(symbol, style)

    def badge(self, verdict: Verdict) -> str:
        word, style = WORDS[verdict]
        if not self.color:
            return word
        # Swapping the colors gives a readable label in light and dark themes.
        return f"\x1b[1;7;{_STYLES[style]}m {word} \x1b[0m"

    def print(self, text: str = "") -> None:
        if self.quiet or self.compact:
            return
        self._print(text)

    def _print(self, text: str = "") -> None:
        self._clear()
        self._blank = not text.strip()
        if not self.unicode:
            text = text.replace("·", "-").replace("│", "|")
            text = text.encode("ascii", "replace").decode("ascii")
        self.out.write(text.rstrip() + "\n")
        self.out.flush()

    def gap(self) -> None:
        """One empty line, unless there is one already."""

        if not self._blank:
            self.print()

    def _row(self, left: str, right: str, plain_left: int) -> str:
        gap = self.width - plain_left - len(right)
        return left + " " * max(2, gap) + self.paint(right, "quiet")

    # --- progress ----------------------------------------------------------------------

    def header(self, title: str) -> None:
        self._title = title

    def part(self, part: Part) -> None:
        name = safe_text(self._title or part.folder)
        self.gap()
        about = part.title.replace(" · ", " · " if self.unicode else " - ")
        left = "worksthere  " if self._title else "  "
        room = self.width - len(left) - len(about) - 2
        name = truncate_middle(name, max(12, room))
        text = (self.paint(left, "quiet") if self._title else left) + self.paint(name, "bold")
        self.print(self._row(text, about, len(left) + len(name)))
        self.print()
        self._title = ""

    def begin(self, name: str, text: str) -> None:
        if name != self._name:
            self._started = time.monotonic()
        self._name, self._text, self._last = name, safe_text(text), ""
        if self.verbose:
            self.print(f"  {self.paint('> ' + name, 'accent')}  {self._text}")
        self._draw(force=True)

    def line(self, text: str) -> None:
        text = " ".join(safe_text(text).split())
        if self.verbose:
            self.print(f"    {self.paint(text, 'quiet')}")
        elif text:
            self._last = text
        self._draw()

    def tick(self) -> None:
        self._draw()

    def end(self, result: Result) -> None:
        name = result.name.ljust(_NAMES)
        time_ = duration(result.seconds)
        note = safe_text(result.note)
        if result.status == "fixed":
            note = f"{note} with the fix" if note else "only with the fix"
        room = self.width - 4 - _NAMES - 1 - len(time_) - 2 - (len(note) + 3 if note else 0)
        text = truncate_middle(" ".join(safe_text(result.text).split()), max(16, room))
        used = 4 + _NAMES + 1 + len(text)
        shown = f"  {self.mark(result.status)} {name} {text}"
        if note:
            style = "bad" if result.status in {"failed", "fixed"} else "bold"
            shown += "   " + self.paint(note, style)
            used += 3 + len(note)
        self.print(self._row(shown, time_, used))
        self._name = ""

    def say(self, text: str) -> None:
        self.print(f"    {self.paint(safe_text(text), 'quiet')}")

    def _draw(self, *, force: bool = False) -> None:
        if not self.live or not self._name:
            return
        now = time.monotonic()
        if not force and now - self._painted < _LEAST_WAIT:
            return
        self._painted = now
        self._frame += 1
        frame = _FRAMES[self._frame % len(_FRAMES)] if self.unicode else "|/-\\"[self._frame % 4]
        waited = duration(now - self._started) if now - self._started >= 1 else ""
        width = min(terminal_width(self.moving), _MAX_WIDTH)
        room = width - 4 - _NAMES - 1 - len(waited) - 2
        text = truncate_middle(self._text, max(8, room))
        used = 4 + _NAMES + 1 + len(text)
        gap = " " * max(1, width - 1 - used - len(waited))
        first = f"  {self.paint(frame, 'accent')} {self._name.ljust(_NAMES)} {text}{gap}{waited}"
        second = " " * (4 + _NAMES + 1)
        second += self.paint(truncate_middle(self._last, max(8, width - len(second) - 2)), "quiet")
        self._clear()
        self.moving.write(first + "\n" + second.rstrip())
        self.moving.flush()
        self._drawn = 2

    def _erase(self) -> None:
        if self._drawn:
            self.moving.write("\r\x1b[2K\x1b[1A\x1b[2K\r")
            self._drawn = 0

    def _clear(self) -> None:
        if self._greeting:
            self._greeting = False
            self.moving.write("\r" + " " * 24 + "\r")
            self.moving.flush()
        if self._drawn:
            self._erase()
            self.moving.flush()

    # --- the answer --------------------------------------------------------------------

    def paragraph(self, text: str, indent: str = "  ", *styles: str) -> None:
        for line in wrap(text, self.width, indent, " " * len(indent)):
            self.print(self.paint(line, *styles) if styles else line)

    def field(self, name: str, text: str, *styles: str) -> None:
        """``  Fix     git add -f helper.py``"""

        indent = "  " + name.ljust(8)
        room = self.width - len(indent)
        for number, line in enumerate(_unbroken(text, room) or wrap(text, room)):
            label = self.paint(indent, "bold") if number == 0 else " " * len(indent)
            self.print(label + (self.paint(line, *styles) if styles else line))

    def verdict(self, report: PartReport) -> None:
        word = WORDS[report.verdict][0]
        size = len(word) + (2 if self.color else 0)
        indent = " " * (2 + size + 2)
        lines = wrap(report.headline, self.width, indent)
        self.print()
        self.print(f"  {self.badge(report.verdict)}  {lines[0].strip()}")
        for line in lines[1:]:
            self.print(line)
        self.print()

    def _cause(self, cause: Cause, number: str) -> None:
        indent = "  " + (number.ljust(3) if number else "")
        self.paragraph(cause.headline, indent)
        rest = " " * len(indent)
        for detail in cause.details:
            self.paragraph(detail, rest, "quiet")
        for place, fix in enumerate(cause.fix):
            label = "Fix   " if place == 0 else "      "
            shown = self.paint(fix, "accent") if is_command(fix) else fix
            if len(rest) + len(label) + len(fix) <= self.width:
                self.print(rest + self.paint(label, "bold") + shown)
            else:
                lines = wrap(fix, self.width - len(rest) - len(label))
                for index, line in enumerate(lines):
                    head = self.paint(label, "bold") if index == 0 else " " * len(label)
                    self.print(rest + head + line)

    def _quote(self, lines: Iterable[str], limit: int = 8) -> None:
        bar = self.paint("│" if self.unicode else "|", "quiet")
        for line in list(lines)[:limit]:
            self.print(f"  {bar} {truncate_middle(line, self.width - 5)}")
        self.print()

    def judged(self, report: PartReport) -> None:
        """The answer for one part, with the reasons."""

        self.verdict(report)
        many = len(report.causes) > 1
        for number, cause in enumerate(report.causes, 1):
            self._cause(cause, f"{number}" if many else "")
            self.print()
        if report.verified and (text := verified_text(report)):
            self.paragraph(text, "  ")
            self.print()
        if report.failures:
            for name in report.failures[:5]:
                self.print(f"  {self.mark('failed')} {truncate_middle(name, self.width - 5)}")
            if len(report.failures) > 5:
                self.print(f"    and {len(report.failures) - 5} more")
            self.print()
        elif report.excerpt:
            self._quote(report.excerpt)
        blocked = report.blocked
        if blocked is not None:
            for detail in blocked.details:
                self.paragraph(detail, "  ")
            for fix in blocked.fix:
                self.field("Try", fix, "accent" if is_command(fix) else "bold")
            if blocked.details or blocked.fix:
                self.print()
        for text in report.warnings:
            self.field("Warning", text)
        for text in report.notes:
            self.field("Note", text)

    def report(self, report: Report) -> None:
        """After all parts: what concerns the whole project, and the next step."""

        if len(report.parts) > 1:
            self.gap()
            works = sum(part.verdict is Verdict.WORKS for part in report.parts)
            self.paragraph(f"{works} of {len(report.parts)} projects in it work.", "  ", "bold")
            self.gap()
        for text in report.notes:
            self.field("Note", text)
        self.gap()
        if report.verdict is Verdict.WORKS:
            if report.kind == "git" and report.room != "this computer":
                self.field("Next", "worksthere ci     runs this on every push", "quiet")
            return
        mine = report.kind in {"git", "folder"}
        if mine and any(cause.automatic for part in report.parts for cause in part.causes):
            self.field("Next", "worksthere fix     makes these changes for you", "quiet")
        self.field("Log", "worksthere log     shows everything that was printed", "quiet")

    # --- other screens -----------------------------------------------------------------

    def plan(self, title: str, plan: Plan) -> None:
        """``--dry-run``: what would happen, and which file said so."""

        self.header(title)
        for part in plan.parts:
            self.part(part)
            if part.refusal:
                self.paragraph(part.refusal)
                continue
            if part.image:
                self.field("Image", part.image)
            if part.packages:
                self.field("Adds", ", ".join(part.packages))
            for service in part.services:
                self.field("Starts", f"{service.name} ({service.image})")
            for number, step in enumerate(part.steps):
                label = "Runs" if number == 0 else ""
                command = " ".join(step.command.split())
                self.field(label, truncate_middle(command or step.text, self.width - 12), "accent")
                where = f"in {step.folder}, " if step.folder != "." else ""
                if step.source:
                    self.print(" " * 12 + self.paint(f"{where}from {step.source}", "quiet"))
            for text in part.notes:
                self.field("Note", text)
        for text in [*plan.notes, *([not_checked(plan.others)] if plan.others else [])]:
            self.field("Note", text)
        self.print()
        self.paragraph("Nothing was run.", "  ", "quiet")

    def names(self, names: list[str]) -> None:
        """Prepare a table with one row for each of these projects."""

        self._widest = min(max(map(len, names), default=0), 34)

    def row(self, name: str, report: Report) -> None:
        if self.quiet:
            return
        word, style = WORDS[report.verdict]
        part = next((p for p in report.parts if p.verdict is report.verdict), None)
        reason = report.problem
        if part is not None:
            reason = part.causes[0].headline if part.causes else part.headline
            if report.verdict is Verdict.WORKS and part.counts is not None:
                reason = part.counts.text()
        name = truncate_middle(name, self._widest).ljust(self._widest)
        time_ = duration(report.seconds)
        room = self.width - 2 - 15 - self._widest - 2 - len(time_) - 2
        reason = shorten(safe_text(reason), max(12, room), placeholder="...")
        left = f"  {self.paint(word.ljust(15), style)}{name}  {reason}"
        self._print(self._row(left, time_, 2 + 15 + self._widest + 2 + len(reason)))

    def summary(self, reports: list[Report]) -> None:
        if self.quiet:
            return
        counts = {verdict: sum(r.verdict is verdict for r in reports) for verdict in Verdict}
        text = f"{counts[Verdict.WORKS]} of {len(reports)} work"
        if counts[Verdict.UNKNOWN]:
            text += f", {counts[Verdict.UNKNOWN]} could not be checked"
        self._print()
        self._print(f"  {self.paint(text + '.', 'bold')}")
        self._print("  worksthere log NAME shows everything that one of them printed.")

    def problem(self, message: str, hint: str = "") -> None:
        """Nothing was checked: say why and what to do."""

        self.print(self.paint(message, "bold"))
        if hint:
            self.print(self.paint(hint, "accent") if is_command(hint) else hint)


def _is_terminal(stream: TextIO) -> bool:
    try:
        return stream.isatty() and os.environ.get("TERM", "") != "dumb"
    except (AttributeError, ValueError):
        return False


def _unbroken(text: str, width: int) -> list[str] | None:
    """Commands stay on one line, so that they can be copied."""

    return [safe_text(text)] if len(text) <= width or is_command(text) else None


def is_command(text: str) -> bool:
    return bool(
        re.match(
            r"(?:git|npm|npx|yarn|pnpm|bun|uv|poetry|pdm|pipenv|pip|cargo|go|bundle|composer|"
            r"dotnet|echo|worksthere|sudo|podman|docker) \S",
            text,
        )
    ) and not text.endswith(".")


def verified_text(report: PartReport) -> str:
    """What happened in the clean room once the fixes were applied there."""

    fixes = len(report.causes)
    names = report.passed
    done = [word for name, word in _DONE if name in names]
    if report.counts is not None and report.counts.passed:
        done.append(f"passes {plural(report.counts.passed, 'test')}")
    elif "test" in names:
        done.append("passes its tests")
    elif "start" in names:
        done.append("starts")
    elif "imports" in names:
        done.append("finds everything it imports")
    if not done:
        return ""
    listed = done[0] if len(done) == 1 else f"{', '.join(done[:-1])} and {done[-1]}"
    what = "this fix" if fixes == 1 else f"these {fixes} fixes"
    return f"Checked: with {what} it {listed}."


def enable_terminal() -> None:
    """Older Windows consoles need to be told to understand colors and cursor moves."""

    if sys.platform != "win32":
        return
    import ctypes

    kernel = ctypes.windll.kernel32
    for number in (-11, -12):
        handle = kernel.GetStdHandle(number)
        mode = ctypes.c_uint32()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel.SetConsoleMode(handle, mode.value | 4)


__all__ = ["Screen", "WORDS", "duration", "enable_terminal", "is_command", "verified_text"]
