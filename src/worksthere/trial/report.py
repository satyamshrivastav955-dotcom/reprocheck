"""The result for programs, logs and GitHub: JSON, plain text and Markdown."""

from __future__ import annotations

import re
import time
from collections.abc import Iterable, Iterator
from typing import Any, Final

from .._version import __version__
from .causes import Cause
from .plan import Plan
from .runner import PartReport, Report, Result, Verdict

SCHEMA: Final[str] = "worksthere-check-v1"
EXIT_CODES: Final[dict[Verdict, int]] = {
    Verdict.WORKS: 0,
    Verdict.BROKEN: 1,
    Verdict.UNKNOWN: 3,
}
WORDS: Final[dict[Verdict, str]] = {
    Verdict.WORKS: "WORKS",
    Verdict.BROKEN: "BROKEN",
    Verdict.UNKNOWN: "COULDN'T TELL",
}
# Enough of a failed step's output for a program to work with.
_TAIL: Final[int] = 8000


def overall(reports: Iterable[Report]) -> Verdict:
    """The worst verdict: one broken project makes the whole answer "broken"."""

    found = {report.verdict for report in reports}
    if Verdict.BROKEN in found:
        return Verdict.BROKEN
    return Verdict.UNKNOWN if Verdict.UNKNOWN in found or not found else Verdict.WORKS


# --- JSON ------------------------------------------------------------------------------


def _place(where: str) -> tuple[str | None, int | None]:
    match = re.fullmatch(r"(.+?)(?::(\d+))?", where)
    if match is None:
        return None, None
    return match[1], int(match[2]) if match[2] else None


def _cause(cause: Cause) -> dict[str, Any]:
    file, line = _place(cause.where)
    return {
        "id": cause.id,
        "message": cause.headline,
        "details": list(cause.details),
        "fix": list(cause.fix),
        "edits": [
            {"action": e.action, "file": e.file, "text": e.text, "line": e.line, "old": e.old}
            for e in cause.edits
        ],
        "file": file,
        "line": line,
        "subject": cause.subject,
    }


def _step(result: Result) -> dict[str, Any]:
    counts = result.counts
    data: dict[str, Any] = {
        "name": result.name,
        "command": result.command or result.text,
        "status": result.status,
        "seconds": round(result.seconds, 1),
        "exit_code": result.code,
        "folder": result.folder,
        "source": result.source,
        "note": result.note,
        "tests": None
        if counts is None
        else {"passed": counts.passed, "failed": counts.failed, "skipped": counts.skipped},
    }
    if result.status == "failed":
        data["output"] = result.output[-_TAIL:]
    return data


def _part(report: PartReport) -> dict[str, Any]:
    part = report.part
    return {
        "folder": part.folder,
        "language": part.language,
        "runtime": part.runtime,
        "manager": part.manager,
        "image": part.image if report.room == "container" else "",
        "room": report.room,
        "source": part.source,
        "verdict": report.verdict.value,
        "headline": report.headline,
        "steps": [_step(result) for result in report.results],
        "causes": [_cause(cause) for cause in report.causes],
        "fixes_verified": report.verified,
        "blocked_by": _cause(report.blocked) if report.blocked is not None else None,
        "failed_tests": report.failures,
        "errors": report.excerpt,
        "warnings": report.warnings,
        "notes": report.notes,
    }


def project(report: Report) -> dict[str, Any]:
    return {
        "title": report.title,
        "target": report.argument,
        "kind": report.kind,
        "commit": report.commit,
        "files": report.files,
        "room": report.room,
        "verdict": report.verdict.value,
        "problem": report.problem,
        "seconds": round(report.seconds, 1),
        "parts": [_part(part) for part in report.parts],
        "notes": report.notes,
        "not_checked": report.others,
    }


def plan_as_dict(title: str, argument: str, plan: Plan) -> dict[str, Any]:
    """What would run, and which file said so."""

    return {
        "title": title,
        "target": argument,
        "nothing_was_run": True,
        "parts": [
            {
                "folder": part.folder,
                "language": part.language,
                "runtime": part.runtime,
                "manager": part.manager,
                "image": part.image,
                "packages": part.packages,
                "services": [service.image for service in part.services],
                "steps": [
                    {
                        "name": step.name,
                        "command": step.command or step.text,
                        "folder": step.folder,
                        "source": step.source,
                    }
                    for step in part.steps
                ],
                "problem": part.refusal,
                "notes": part.notes,
            }
            for part in plan.parts
        ],
        "notes": plan.notes,
        "not_checked": plan.others,
    }


def as_dict(reports: list[Report]) -> dict[str, Any]:
    """The stable shape described by ``schemas/check-v1.json``."""

    verdict = overall(reports)
    return {
        "schema_version": SCHEMA,
        "tool": {"name": "worksthere", "version": __version__},
        "verdict": verdict.value,
        "exit_code": EXIT_CODES[verdict],
        "projects": [project(report) for report in reports],
    }


# --- the log ---------------------------------------------------------------------------


def _rule(title: str) -> str:
    return f"-- {title} " + "-" * max(3, 76 - len(title))


def _where(part: PartReport) -> str:
    if part.room != "container":
        return ", on this computer"
    return f", in the image {part.part.image}" if part.part.image else ""


def as_log(report: Report) -> str:
    """Everything that ran and everything it printed."""

    lines = [
        f"worksthere {__version__}, {time.strftime('%Y-%m-%d %H:%M')}",
        f"Project    {report.argument if report.argument != '.' else report.title}",
        f"Files      {report.files}" + (f" at commit {report.commit}" if report.commit else ""),
    ]
    for part in report.parts:
        inside = part.part
        lines += [
            "",
            f"Folder     {inside.folder}",
            f"Checked    {inside.title}" + _where(part),
        ]
        if inside.source:
            lines.append(f"Commands   from {inside.source}")
        for result in part.results:
            lines += ["", _rule(f"{result.name}: {result.status}, {result.seconds:.1f}s")]
            for index, command in enumerate((result.command or result.text).splitlines()):
                lines.append(("$ " if index == 0 else "  ") + command)
            if result.output.strip():
                lines += ["", result.output.strip("\n")]
        lines += ["", _rule("result"), f"{WORDS[part.verdict]}: {part.headline}"]
        if part.blocked is not None:
            lines += [*part.blocked.details, *(f"Fix: {fix}" for fix in part.blocked.fix)]
        for cause in part.causes:
            lines += ["", cause.headline, *cause.details]
            lines += [f"Fix: {fix}" for fix in cause.fix]
        lines += part.excerpt
        lines += [f"Failed: {name}" for name in part.failures]
        lines += [f"Warning: {text}" for text in part.warnings]
        lines += [f"Note: {text}" for text in part.notes]
    lines += [f"Note: {text}" for text in report.notes]
    return "\n".join(lines) + "\n"


# --- GitHub ----------------------------------------------------------------------------


def _code(text: str) -> str:
    ticks = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    return f"{ticks} {text} {ticks}" if "`" in text else f"`{text}`"


def _plain(text: str) -> str:
    """Text from a project, unable to add links, images or HTML to the page."""

    return re.sub(r"([\\`*_{}\[\]<>|#!])", r"\\\1", text).replace("@", "@\u200b")


_SYMBOLS: Final[dict[str, str]] = {"ok": "✅", "fixed": "❌", "failed": "❌", "skipped": "➖"}


def _markdown(report: Report) -> Iterator[str]:
    symbol = {Verdict.WORKS: "✅", Verdict.BROKEN: "❌", Verdict.UNKNOWN: "⚠️"}
    for part in report.parts:
        name = report.title if part.part.folder == "." else f"{report.title}/{part.part.folder}"
        yield f"### {symbol[part.verdict]} {WORDS[part.verdict]}: {_plain(name)}"
        yield ""
        yield f"{_plain(part.headline)}"
        yield ""
        for number, cause in enumerate(part.causes, 1):
            yield f"{number}. **{_plain(cause.headline)}**"
            for detail in cause.details:
                yield f"   {_plain(detail)}"
            for fix in cause.fix:
                yield f"   - Fix: {_code(fix)}"
        if part.causes:
            yield ""
        for name in part.failures[:20]:
            yield f"- {_code(name)}"
        if part.failures:
            yield ""
        if part.excerpt:
            yield "```text"
            yield from (line.replace("```", "'''") for line in part.excerpt)
            yield "```"
            yield ""
        if part.blocked is not None:
            for text in (*part.blocked.details, *part.blocked.fix):
                yield f"- {_plain(text)}"
            yield ""
        if part.results:
            yield f"| | Step | Command | Result | Time |\n|---|---|---|---|---|\n{_table(part)}"
            yield ""
        for text in part.warnings:
            yield f"- Warning: {_plain(text)}"
        for text in part.notes:
            yield f"- {_plain(text)}"
        if part.warnings or part.notes:
            yield ""


def _table(part: PartReport) -> str:
    rows = []
    for result in part.results:
        command = _code(" ".join(result.text.split())[:120].replace("|", "\\|"))
        note = result.note.replace("|", "\\|")
        rows.append(
            f"| {_SYMBOLS.get(result.status, '')} | {result.name} | {command} | {note} | "
            f"{result.seconds:.1f}s |"
        )
    return "\n".join(rows)


def as_markdown(reports: list[Report]) -> str:
    """The page GitHub shows for a workflow run."""

    lines = [line for report in reports for line in _markdown(report)]
    return "\n".join(lines).rstrip() + "\n"


def github_marks(reports: list[Report]) -> list[str]:
    """Marks that GitHub shows next to the lines of the project's code."""

    found = []
    for report in reports:
        for part in report.parts:
            for cause in part.causes:
                file, line = _place(cause.where)
                fix = f" Fix: {cause.fix[0]}" if cause.fix else ""
                spot = f"file={_property(file)}" + (f",line={line}" if line else "") if file else ""
                found.append(f"::error {spot}::{_message(cause.headline + fix)}")
            if part.verdict is not Verdict.WORKS and not part.causes:
                found.append(f"::error ::{_message(part.headline)}")
            found += [f"::warning ::{_message(text)}" for text in part.warnings]
    return found


def _message(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _property(text: str) -> str:
    return _message(text).replace(":", "%3A").replace(",", "%2C")


__all__ = [
    "EXIT_CODES",
    "SCHEMA",
    "WORDS",
    "github_marks",
    "as_dict",
    "as_log",
    "as_markdown",
    "overall",
    "project",
]
