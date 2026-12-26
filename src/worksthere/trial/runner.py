"""Run a plan in a clean room, repair what can be repaired and judge the result.

A repair changes only the copy in the clean room.  It answers two questions at once:
does the suggested fix help, and is something else wrong behind the first problem?
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import IO, Final

from .. import versions
from . import notebooks, past
from .causes import (
    Cause,
    Evidence,
    Repair,
    diagnose,
    essence,
    failed_tests,
    without_marks,
)
from .counts import Counts, count_tests, junit
from .facts import Facts
from .languages.base import HOME, listed, plural
from .languages.python import Project
from .localtools import settle
from .plan import Part, Plan, Step
from .planner import Options, make_plan, project_folder
from .pyimports import IGNORED_FOLDERS, normalized
from .review import Review, ignores_case
from .rooms import ContainerRoom, Engine, LocalRoom, Outcome, Room, RoomError
from .store import cache_folder
from .tree import Entry, Folder, FolderTree, Tree
from .twice import differences, outputs, with_packaging

DEFAULT_LIMIT: Final[float] = 1200.0
_MAX_REPAIRS: Final[int] = 8
_MAX_RESTARTS: Final[int] = 3
# A second look at a few failing tests is worth this much time.
_RETRY_SECONDS: Final[float] = 120.0
# A second run with the packages of an earlier day is worth it when the first was not longer.
_REWIND_SECONDS: Final[float] = 900.0
# Download servers have short outages, also those of GitHub and PyPI.
_PAUSES: Final = (5.0, 20.0)
# "Too many requests" ends only after a while.
_LONG_PAUSES: Final = (30.0, 90.0)


class Verdict(StrEnum):
    WORKS = "works"
    BROKEN = "broken"
    UNKNOWN = "unknown"


@dataclass
class Result:
    """What one step did."""

    name: str
    text: str
    # ok; fixed: passed, but only with the suggested changes; failed; skipped
    status: str = "ok"
    seconds: float = 0.0
    # Exactly what ran, where the command came from and what it printed.
    command: str = ""
    source: str = ""
    folder: str = "."
    output: str = ""
    code: int = 0
    counts: Counts | None = None
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status in {"ok", "fixed"}


@dataclass
class PartReport:
    """The verdict about one part of a project."""

    part: Part
    room: str
    results: list[Result] = field(default_factory=list)
    verdict: Verdict = Verdict.UNKNOWN
    headline: str = ""
    # What the project should change, in the order it was found.
    causes: list[Cause] = field(default_factory=list)
    # With all of these changes, every step passed.
    verified: bool = False
    # Why the check could not finish, when that is not the project's fault.
    blocked: Cause | None = None
    # What explains the step that failed, whoever is to blame.
    reason: Cause | None = None
    # Things to know and things worth fixing that do not decide the verdict.
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # The real error lines, when nothing explains the failure.
    excerpt: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    counts: Counts | None = None
    # The test command ran and found nothing to test.
    no_tests: bool = False
    # Its own settings tell the build tool to leave the tests out.
    skipped: bool = False
    # Files that the build made and their checksums; only for a comparison.
    outputs: dict[str, str] = field(default_factory=dict)
    # Packages with their versions; only when an earlier day may explain a failure.
    installed: dict[str, str] = field(default_factory=dict)
    # The command that would start the program, when it was left out here.
    not_started: str = ""

    @property
    def failed(self) -> Result | None:
        return next((result for result in self.results if result.status == "failed"), None)

    @property
    def seconds(self) -> float:
        return sum(result.seconds for result in self.results)

    @property
    def passed(self) -> set[str]:
        return {result.name for result in self.results if result.ok}


@dataclass
class Report:
    """The verdict about a project."""

    title: str
    argument: str
    kind: str
    files: int
    room: str
    commit: str | None = None
    parts: list[PartReport] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    # Why the project could not even be opened.
    problem: str = ""

    @property
    def verdict(self) -> Verdict:
        found = {part.verdict for part in self.parts}
        if Verdict.BROKEN in found:
            return Verdict.BROKEN
        if Verdict.UNKNOWN in found or not found:
            return Verdict.UNKNOWN
        return Verdict.WORKS

    @property
    def seconds(self) -> float:
        return sum(part.seconds for part in self.parts)


class Watch:
    """Hears about progress.  The screen overrides these."""

    def part(self, part: Part) -> None:
        pass

    def begin(self, name: str, text: str) -> None:
        pass

    def line(self, text: str) -> None:
        pass

    def tick(self) -> None:
        pass

    def end(self, result: Result) -> None:
        pass

    def say(self, text: str) -> None:
        pass

    def judged(self, report: PartReport) -> None:
        pass


@dataclass
class Settings:
    """How to run, as chosen by the person."""

    engine: Engine | None
    options: Options = field(default_factory=Options)
    # Keep downloads between runs.  Only for the person's own projects.
    cache: bool = True
    # Build a second time in another room and compare the results.
    twice: bool = False

    @property
    def local(self) -> bool:
        return self.engine is None


class _Restart(Exception):
    """The part has to start again with another runtime version."""

    def __init__(self, cause: Cause, language: str, version: str) -> None:
        super().__init__(language)
        self.cause = cause
        self.language = language
        self.version = version


# --- one attempt -----------------------------------------------------------------------


class _Picked(Tree):
    """A few files of this computer that git does not track, sent as a repair."""

    def __init__(self, tree: FolderTree, names: Iterable[str]) -> None:
        self.root = tree.root
        entries = []
        for name in names:
            location = tree.root / name
            found = sorted(location.rglob("*")) if location.is_dir() else [location]
            for path in found[:20_000]:
                if path.is_file() and not path.is_symlink():
                    relative = path.relative_to(tree.root).as_posix()
                    entries.append(Entry(relative, path.stat().st_size))
        super().__init__(tree.name, entries)

    def read(self, path: str) -> bytes:
        return (self.root / path).read_bytes()

    def stream(self, path: str) -> tuple[int, IO[bytes]]:
        stream = (self.root / path).open("rb")
        return (self.root / path).stat().st_size, stream


class _Attempt:
    """One clean room and everything that happens in it."""

    def __init__(self, tree: Tree, part: Part, settings: Settings, watch: Watch) -> None:
        self.tree = tree
        self.part = part
        self.settings = settings
        self.watch = watch
        self.project = project_folder(tree)
        self.facts = Facts(tree, part.folder)
        self.room = self._make_room()
        self.report = PartReport(part, self.room.kind)
        self.env: dict[str, str] = {}
        self.path = list(part.path)
        # Why it already started again with another version, and what was found since then.
        self.before: list[Cause] = []
        self.known: dict[tuple[str, str], Cause] = {}
        # Python packages that were added, those PyPI does not have, and how to list them all.
        self.added: set[str] = set()
        self.unknown: set[str] = set()
        self.freeze = ""
        self.no_tests = False
        self.skipped = False
        self._updated = False
        self._example_used = False

    def _make_room(self) -> Room:
        engine = self.settings.engine
        if engine is None:
            return LocalRoom(
                self.part, self.project, cache_folder() if self.settings.cache else None
            )
        return ContainerRoom(
            engine, self.part.image, self.project, cache=self.settings.cache and self.tree.own
        )

    # --- the course of events ----------------------------------------------------------

    def run(self) -> PartReport:
        try:
            try:
                self._prepare()
            except RoomError as error:
                self._block(Cause("room", str(error), "room", (error.hint,) if error.hint else ()))
                return self.report
            for step in self._steps():
                # Every notebook stands alone, so one that fails does not stop the others.
                if not self._step(step) and step.name != "notebook":
                    break
            else:
                if self.settings.twice and isinstance(self.room, ContainerRoom):
                    self.report.outputs = outputs(self.room, self.part.folder)
                self._add_versions()
            if self.settings.options.day or self._other_packages_may_help():
                self.report.installed = past.installed(self.part, self._ask)
        finally:
            self.room.close()
        self._judge()
        return self.report

    def _other_packages_may_help(self) -> bool:
        if self.report.failed is None or self.settings.local:
            return False
        return past.may_help(self.part, self.tree.last_change(), self.report.reason)

    def _ask(self, command: str) -> str:
        """The answer of a short command that belongs to the check, not to the project."""

        return self.room.run(
            command, folder=self.part.folder, env=self.env, path=self.path, limit=60
        ).output

    def _steps(self) -> list[Step]:
        if not self.settings.local:
            return self.part.steps
        kept = []
        notebooks = self.part.named("notebook")
        for step in self.part.steps:
            if step.name in {"notebook", "set up"}:
                continue
            if not step.stays_up:
                kept.append(step)
                continue
            self.report.not_started = step.command
            how = f' To start it as well: worksthere --local --run "{step.command}"'
            self.report.notes.append(
                "The program was not started, to keep this computer safe."
                + ("" if step.shown else how)
            )
            check = _syntax_check(self.part, step)
            if check is not None:
                kept.append(check)
        if notebooks:
            first = notebooks[0].source
            self.report.not_started = self.report.not_started or f"jupyter execute {first}"
            several = len(notebooks) > 1
            self.report.notes.append(
                f"The notebook{'s were' if several else ' was'} not run, to keep this computer "
                f"safe. To run {'one' if several else 'it'} as well: "
                f'worksthere --local --run "jupyter execute {first}"'
            )
        return kept

    def _record(self, result: Result) -> None:
        self.report.results.append(result)
        self.watch.end(result)

    def _block(self, cause: Cause) -> None:
        self.report.blocked = cause
        self.report.verdict = Verdict.UNKNOWN
        self.report.headline = cause.headline

    def _prepare(self) -> None:
        room, part = self.room, self.part
        if isinstance(room, ContainerRoom) and not room.has_image():
            started = time.monotonic()
            self.watch.begin("download", part.runtime)
            room.pull(self.watch.line, self.watch.tick)
            self._record(
                Result("download", f"{part.runtime} image", seconds=time.monotonic() - started)
            )
        started = time.monotonic()
        self.watch.begin("copy", "")
        room.open()
        count = room.send(self.tree)
        word = {"git": "committed file"}.get(self.tree.kind, "file")
        self._record(Result("copy", plural(count, word), seconds=time.monotonic() - started))
        if isinstance(room, LocalRoom) and part.venv:
            started = time.monotonic()
            self.watch.begin("set up", "a new Python environment")
            room.add_python()
            self._record(
                Result("set up", "a new Python environment", seconds=time.monotonic() - started)
            )
        self.env = room.environment(part)
        if isinstance(room, ContainerRoom):
            self._set_up(room)

    def _set_up(self, room: ContainerRoom) -> None:
        """Packages and tools that the plan needs, before the project's own commands."""

        part = self.part
        started = time.monotonic()
        names = [*part.packages, *(["tools"] if part.prepare or part.tools else [])]
        quiet = not names and not part.services
        if quiet:
            return
        shown = [name for name in part.packages] or [part.manager or part.runtime]
        shown += [service.name for service in part.services]
        self.watch.begin("set up", ", ".join(shown))
        output: list[str] = []
        if part.packages:
            self._install_packages(part.packages, output)
        for command, root in [(c, True) for c in part.prepare] + [(c, False) for c in part.tools]:
            outcome = room.run(
                command,
                env=self.env,
                path=self.path,
                root=root,
                limit=900,
                listen=self.watch.line,
                tick=self.watch.tick,
            )
            output += [f"$ {command}", outcome.output]
            if not outcome.ok:
                self._record(
                    Result(
                        "set up",
                        ", ".join(shown),
                        "failed",
                        time.monotonic() - started,
                        command,
                        output="\n".join(output),
                        code=outcome.code,
                    )
                )
                lines = essence(outcome.output, 1)
                raise RoomError("The clean room could not be prepared.", *lines)
        failed = room.start_services(part.services, self.watch.tick)
        for name in failed:
            self.report.notes.append(f"The service {name} did not start.")
        self._record(
            Result(
                "set up",
                ", ".join(shown),
                seconds=time.monotonic() - started,
                output="\n".join(output),
            )
        )

    def _install_packages(self, names: Iterable[str], output: list[str] | None = None) -> bool:
        """Install Debian packages; unknown names are reported and skipped."""

        room = self.room
        if not isinstance(room, ContainerRoom):
            return False
        names = list(dict.fromkeys(names))
        update = "" if self._updated else "apt-get update -qq && "
        install = "apt-get install -y -qq --no-install-recommends "

        def run(command: str) -> Outcome:
            outcome = room.run(
                command,
                env={},
                root=True,
                limit=900,
                listen=self.watch.line,
                tick=self.watch.tick,
            )
            if output is not None:
                output.extend([f"$ {command}", outcome.output])
            return outcome

        if run(update + install + " ".join(names)).ok:
            self._updated = True
            return True
        self._updated = run("apt-get update -qq").ok
        # Since 2024, many libraries have "t64" at the end of their name.
        missing = [
            name
            for name in names
            if not self._updated
            or not (
                run(install + name).ok or re.search(r"\d$", name) and run(install + name + "t64").ok
            )
        ]
        if missing and len(missing) < len(names):
            self.report.notes.append(f"Not available here: {', '.join(missing)}.")
        return len(missing) < len(names)

    # --- steps -------------------------------------------------------------------------

    def _execute(self, step: Step, command: str) -> Outcome:
        limit = step.limit or DEFAULT_LIMIT
        outcome = self.room.run(
            command,
            folder=step.folder,
            env={**self.env, **dict(step.env)},
            path=self.path,
            limit=limit,
            listen=self.watch.line,
            tick=self.watch.tick,
        )
        for value in dict(self.settings.options.env).values():
            # Values given with --env may be passwords.
            if len(value) >= 4:
                outcome.output = outcome.output.replace(value, "***")
        if "GITHUB_" in command:
            values, folders = self.room.settings_from_steps()
            self.env.update(values)
            self.path = [*folders, *(item for item in self.path if item not in folders)]
        return outcome

    def _command(self, step: Step) -> str:
        return step.windows if step.windows and self._windows else step.command

    @property
    def _windows(self) -> bool:
        return self.settings.options.windows and self.settings.local

    def _step(self, step: Step) -> bool:
        """Run one step; ``False`` ends the attempt."""

        self.watch.begin(step.name, step.text)
        command = self._command(step)
        started = time.monotonic()
        outcome = self._execute(step, command)
        if not self._good(step, outcome) and step.fallback:
            second = self._fallback(step, outcome)
            if second is not None:
                outcome, command = second, step.fallback
        repairs = pauses = 0
        cause = None
        blamed = False
        while not self._good(step, outcome):
            cause = self._explain(step, outcome)
            if cause is None and self._use_example(step):
                outcome = self._execute(step, command)
                continue
            if cause is None:
                again = self._again(step, command, outcome)
                if again is not None:
                    outcome = again
                break
            if (
                cause.id == "network"
                and pauses < len(_PAUSES)
                and (step.name != "test" or outcome.seconds < _RETRY_SECONDS)
            ):
                self.watch.say("A download failed. Trying again in a moment")
                busy = _TOO_MANY.search(outcome.output)
                time.sleep((_LONG_PAUSES if busy else _PAUSES)[pauses])
                pauses += 1
                outcome = self._execute(step, command)
                cause = None
                continue
            self._remember(cause)
            if repairs >= _MAX_REPAIRS or not self._repair(cause, step):
                if cause.key not in self.known:
                    # The repair showed that this was not the whole truth.
                    continue
                break
            repairs += 1
            blamed = blamed or cause.fault == "project"
            self.watch.begin(step.name, step.text)
            outcome = self._execute(step, command)
            cause = None
        counts = self._counts(step, outcome)
        good = self._good(step, outcome)
        result = Result(
            step.name,
            step.text,
            # Somebody without the fixes would see this step fail.
            ("fixed" if blamed else "ok") if good else "failed",
            time.monotonic() - started,
            command,
            step.source,
            step.folder,
            outcome.output,
            outcome.code,
            counts,
            self._note(step, outcome, counts),
        )
        if not good and self._personal(step, cause):
            # Everybody gets this far, and the documents say what comes next.
            result.status = "skipped"
            self.report.not_started = step.command
            self._record(result)
            return True
        if not good and step.advisory and not _NOT_LOADED.search(outcome.output):
            result.status = "skipped"
            lines = essence(outcome.output, 1)
            why = f": {lines[0]}" if lines else f" with code {outcome.code}."
            self.report.warnings.append(f"{step.text} ends with an error{why}")
            self._record(result)
            return True
        self._record(result)
        if not good:
            self._failed(step, outcome, counts, cause)
        return good

    def _personal(self, step: Step, cause: Cause | None) -> bool:
        """Whether a program waits only for what each person has to bring, such as a key."""

        return (
            step.name == "start"
            and cause is not None
            and cause.fault != "project"
            and cause.id in {"missing-file", "variable", "secret-file", "login"}
            and bool({"imports", "build", "install"} & self.report.passed)
        )

    def _good(self, step: Step, outcome: Outcome) -> bool:
        if outcome.ok:
            return True
        if step.stays_up:
            return (
                outcome.timed_out
                or _waits(step, outcome.output)
                or bool(self._on_purpose(step, outcome))
            )
        return step.name == "test" and _found_no_tests(outcome)

    def _on_purpose(self, step: Step, outcome: Outcome) -> int:
        """The cell of a lesson that shows an error, or 0."""

        path = self.facts.here.full(step.source)
        notebook = self.facts.tree.notebook(path) if step.name == "notebook" else None
        if notebook is None:
            return 0
        report = notebooks.cell_report(outcome.output, HOME) or without_marks(outcome.output)
        stop = notebooks.stop(report, notebook.cells) or notebooks.stop(
            outcome.output, notebook.cells
        )
        return stop.cell if stop is not None and notebook.expects(stop) else 0

    def _counts(self, step: Step, outcome: Outcome) -> Counts | None:
        if step.name != "test":
            return None
        counts = count_tests(outcome.output)
        if (counts is None or not counts.total) and self.part.manager == "Gradle" and outcome.ok:
            counts = self._from_reports(step)
        if counts is not None and counts.total:
            return counts
        if _found_no_tests(outcome) or counts is not None:
            self.no_tests = True
            self.skipped = "[INFO] Tests are skipped." in outcome.output
        return None

    def _from_reports(self, step: Step) -> Counts | None:
        """Gradle writes only into its report files how many tests passed."""

        room = self.room
        if isinstance(room, LocalRoom):
            reports = (room.root / step.folder).glob("**/build/test-results/**/*.xml")
            return junit("\n".join(p.read_text("utf-8", "replace") for p in reports))
        find = f"find . -path '*/build/test-results/*' -name '*.xml' -cnewer {room.marker} -print0"
        outcome = room.run(
            f"{find} | xargs -0 -r grep -h '<testsuite '", folder=step.folder, env={}, limit=60
        )
        return junit(outcome.output)

    def _note(self, step: Step, outcome: Outcome, counts: Counts | None) -> str:
        if counts is not None:
            return counts.text()
        if step.name == "test" and _found_no_tests(outcome):
            return "no tests found"
        if not self._good(step, outcome):
            return ""
        if step.stays_up and outcome.timed_out:
            if step.name == "notebook":
                self.report.notes.append(
                    f"{step.source} was still running after {step.limit:.0f} seconds, so its last "
                    "cells were not checked. Allow more time with --timeout."
                )
            return f"still running after {step.limit:.0f} s"
        if step.stays_up and not outcome.ok:
            if cell := self._on_purpose(step, outcome):
                self.report.notes.append(
                    f"{step.source} shows an error on purpose in cell [{cell}], so the cells after "
                    "it were not checked."
                )
                return "shows an error on purpose"
            if step.name == "notebook":
                self.report.notes.append(
                    f"{step.source} asks for typed input, so the cells after it were not checked."
                )
                return "asks for input"
            return "starts, then asks for input"
        return ""

    def _fallback(self, step: Step, first: Outcome) -> Outcome | None:
        """Is only the lockfile out of date, or does nothing happen until people choose?"""

        if step.name == "test" and step.fallback.endswith("python -m pytest"):
            return self._as_module(step, first)
        choose = "--all-features" in step.fallback
        pattern = _CHOOSE if choose else _LOCKFILE
        if first.timed_out or not pattern.search(first.output):
            return None
        second = self._execute(step, step.fallback)
        if choose and not second.ok:
            # Features may exclude each other, so the first message says more.
            return None
        if second.ok and step.warning:
            self.report.warnings.append(step.warning)
        return second

    def _as_module(self, step: Step, first: Outcome) -> Outcome | None:
        """Tests that import a file of the project, which pytest alone does not look for."""

        here = self.facts.here
        names = set(re.findall(r"No module named '(\w+)", first.output))
        if not any(here.has(name) or here.has(f"{name}.py") for name in names):
            return None
        second = self._execute(step, step.fallback)
        failed = [count_tests(item.output) for item in (first, second)]
        better = second.ok or (
            None not in failed and failed[1].failed < failed[0].failed  # type: ignore[union-attr]
        )
        if better and step.warning:
            self.report.warnings.append(step.warning)
        return second if better else None

    def _use_example(self, step: Step) -> bool:
        """Copy the template of the settings, as every README asks people to."""

        example = self.facts.env_example
        if self._example_used or example is None or self.settings.local:
            return False
        self._example_used = True
        if self.facts.here.has(".env"):
            return False
        outcome = self.room.run(
            f"cp {example} .env", folder=step.folder, env=self.env, path=self.path, limit=30
        )
        if outcome.ok:
            self.report.notes.append(f"{example} was copied to .env.")
        return outcome.ok

    def _again(self, step: Step, command: str, outcome: Outcome) -> Outcome | None:
        """Repeat a quick test run: a test that passes now is not reliable."""

        counts = count_tests(outcome.output) if step.name == "test" else None
        if counts is None or not counts.failed or counts.failed > max(3, counts.total // 20):
            return None
        if outcome.seconds > _RETRY_SECONDS or outcome.timed_out:
            return None
        self.watch.say("Running the tests a second time")
        second = self._execute(step, command)
        if not second.ok:
            return None
        self.report.warnings.append(
            f"{plural(counts.failed, 'test')} failed at first and passed when repeated: "
            + "; ".join(name.split(": ")[0] for name in failed_tests(outcome.output)[:3])
        )
        return second

    # --- causes and repairs ------------------------------------------------------------

    def _explain(self, step: Step, outcome: Outcome) -> Cause | None:
        counts = count_tests(outcome.output) if step.name == "test" else None
        evidence = Evidence(
            self.facts,
            self.part,
            step,
            outcome,
            self.project,
            counts,
            self.settings.local,
            set(self.known),
            frozenset(self.added),
            frozenset(self.unknown),
        )
        return diagnose(evidence)

    def _remember(self, cause: Cause) -> None:
        self.known[cause.key] = cause

    def _repair(self, cause: Cause, step: Step) -> bool:
        """Apply the suggested fix to the copy; ``False`` when that is impossible."""

        applied = bool(cause.repairs)
        for repair in cause.repairs:
            self.watch.begin("fix", _describe(cause))
            applied = applied and self._apply(repair, cause, step)
        return applied

    def _apply(self, repair: Repair, cause: Cause, step: Step) -> bool:
        room = self.room
        if repair.kind == "packages":
            if self._install_packages(repair.values):
                return True
            if cause.id == "system-package" and cause.fault == "project":
                # The name of the package was only a guess, so the cause is one too.
                self.unknown.update(repair.values)
                self.known.pop(cause.key, None)
            return False
        if repair.kind == "screen":
            return self._add_screen(repair)
        if repair.kind == "service" and repair.service and isinstance(room, ContainerRoom):
            for host in repair.values:
                entry = f"echo '127.0.0.1 {host}' >> /etc/hosts"
                room.run(entry, env={}, root=True, limit=30)
            return not room.start_services([repair.service], self.watch.tick)
        if repair.kind == "files" and isinstance(self.tree, FolderTree):
            picked = _Picked(self.tree, repair.values)
            return bool(picked.entries) and bool(room.send(picked))
        if repair.kind == "version" and not self.settings.local:
            raise _Restart(cause, *repair.values)
        if repair.kind == "python-for" and isinstance(room, ContainerRoom):
            version = self._python_for(*repair.values)
            if version is None:
                return False
            raise _Restart(_needs_python(cause, repair.values, version), "python", version)
        if repair.kind == "install":
            return self._add_packages(cause, *repair.values)
        if repair.kind == "variable":
            self.env.update(value.partition("=")[::2] for value in repair.values)
            return True
        if repair.kind == "admin" and isinstance(room, ContainerRoom):
            return all(
                room.run(
                    command,
                    folder=step.folder,
                    # What an administrator leaves behind must not be in the way of the user.
                    env={**self.env, "HOME": "/root"},
                    path=self.path,
                    root=True,
                    limit=900,
                    listen=self.watch.line,
                    tick=self.watch.tick,
                ).ok
                for command in repair.values
            )
        if repair.kind in {"run", "project"}:
            if self.settings.local and self._windows and repair.kind == "project":
                return False
            return all(
                room.run(
                    command,
                    folder=step.folder if repair.kind == "run" else ".",
                    env=self.env,
                    path=self.path,
                    limit=600,
                    listen=self.watch.line,
                    tick=self.watch.tick,
                ).ok
                for command in repair.values
            )
        return False

    def _add_packages(self, cause: Cause, command: str, *names: str) -> bool:
        """Install Python packages, and notice when PyPI has none of that name."""

        if self.settings.options.day:
            command = past.with_uv(command)

        def install(*some: str) -> Outcome:
            return self.room.run(
                f"{command} {' '.join(some)}",
                folder=self.part.folder,
                env=self.env,
                path=self.path,
                limit=900,
                listen=self.watch.line,
                tick=self.watch.tick,
            )

        self.freeze = command.replace("install", "freeze")
        first = install(*names)
        for name in names:
            outcome = first if first.ok or len(names) == 1 else install(name)
            if outcome.ok:
                self.added.add(name)
            elif _NOT_ON_PYPI.search(outcome.output) or name.startswith("-r "):
                self.unknown.add(name)
            else:
                return False
        if self.unknown.isdisjoint(names):
            return True
        self.known.pop(cause.key, None)
        return False

    def _add_versions(self) -> None:
        """Say with which versions of the missing packages everything worked."""

        added = [key for key, cause in self.known.items() if cause.id == "undeclared"]
        if not added or not self.freeze:
            return
        outcome = self.room.run(
            self.freeze, folder=self.part.folder, env=self.env, path=self.path, limit=60
        )
        versions_ = dict(re.findall(r"^([\w.-]+)==(\S+)$", outcome.output, re.MULTILINE))
        exact = {normalized(name): version for name, version in versions_.items()}
        for key in added:
            cause = self.known[key]
            names = [name for name in cause.subject.split(", ") if normalized(name) in exact]
            if names:
                shown = listed([f"{name} {exact[normalized(name)]}" for name in names])
                self.known[key] = replace(
                    cause, details=(*cause.details, f"It worked with {shown}.")
                )

    def _add_screen(self, repair: Repair) -> bool:
        """An invisible screen for programs that insist on opening a window."""

        room = self.room
        if not isinstance(room, ContainerRoom) or not self._install_packages(repair.values):
            return False
        room.run(
            "(Xvfb :99 -screen 0 1280x1024x24 > /dev/null 2>&1 &); sleep 1",
            env=self.env,
            limit=30,
        )
        self.env["DISPLAY"] = ":99"
        for name in ("SDL_VIDEODRIVER", "QT_QPA_PLATFORM"):
            self.env.pop(name, None)
        return True

    def _python_for(self, name: str, version: str) -> str | None:
        """The newest Python for which a package version is ready to install."""

        outcome = self.room.run(
            f"python -c '{_WHEELS}' {name} {version}", env=self.env, path=self.path, limit=90
        )
        current = int(re.sub(r"\D*3\.", "", self.part.runtime) or 0)
        found = [int(item) for item in outcome.output.split() if item.isdigit()]
        fitting = [n for n in found if n in versions.PYTHON_MINORS and n < current]
        return f"3.{max(fitting)}" if outcome.ok and fitting else None

    # --- the verdict -------------------------------------------------------------------

    def _failed(
        self, step: Step, outcome: Outcome, counts: Counts | None, cause: Cause | None
    ) -> None:
        self.report.counts = counts
        self.report.reason = cause
        if counts is not None and counts.failed:
            self.report.failures = failed_tests(outcome.output)
        if cause is None:
            self.report.excerpt = essence(outcome.output)
        elif cause.fault != "project":
            self.report.blocked = cause
            if counts is None:
                self.report.excerpt = []

    def _judge(self) -> None:
        report = self.report
        # A version that does not exist fails with every Python, so Python was not the reason.
        absent = {
            re.split(r"[^\w.-]", cause.subject)[0]
            for cause in self.known.values()
            if cause.id == "no-such-version"
        }
        before = [
            cause
            for cause in self.before
            if cause.id != "runtime-version"
            or not any(cause.headline.startswith(f"{name}==") for name in absent if name)
        ]
        report.causes = [
            cause for cause in (*before, *self.known.values()) if cause.fault == "project"
        ]
        for cause in self.known.values():
            if cause.fault != "project" and cause is not report.blocked:
                report.notes.append(
                    "It opens a window, so it ran with a screen that nobody can see."
                    if cause.id == "display"
                    else cause.headline
                )
        report.warnings = [*self.part.warnings, *report.warnings]
        report.notes = [*self.part.notes, *report.notes]
        failed = report.failed
        if failed is None:
            report.verified = bool(report.causes)
            tested = [result.counts for result in report.results if result.counts is not None]
            for counts in tested:
                report.counts = counts if report.counts is None else report.counts + counts
        # One command that finds nothing does not hide the tests of another one.
        report.no_tests = self.no_tests and report.counts is None
        report.skipped = self.skipped and report.no_tests
        judge(self.tree, report)


def _syntax_check(part: Part, start: Step) -> Step | None:
    """What can be said about a program without starting it."""

    if part.language == "python":
        command = "python -m compileall -q ."
        return Step("check", command, start.source, shown="the Python files", folder=start.folder)
    script = re.fullmatch(r"node (\S+\.[cm]?js)", start.command)
    if script:
        return Step("check", f"node --check {script[1]}", start.source, folder=start.folder)
    return None


_LOCKFILE: Final = re.compile(
    r"in sync|frozen|lock ?-?file|out[- ]of[- ]date|outdated|--locked|needs? to be updated|"
    r"immutable|not up[- ]to[- ]date|not in sync|does not satisfy|Pipfile\.lock|\.lock\b",
    re.IGNORECASE,
)
# "compile_error!" in a library that has to know which of its features is wanted.
_CHOOSE: Final = re.compile(
    r"at least one [^\n]{0,60}feature|features? [^\n]{0,60}(?:must|needs? to|should) be (?:enabled|"
    r"selected|set|chosen)|(?:enable|select|choose|specify) [^\n]{0,40}\bfeatures?\b|"
    r"requires the features?:|consider enabling",
    re.IGNORECASE,
)
# Python could not even load the program, so nobody else can start it either.
_NOT_LOADED: Final = re.compile(
    r"^(?:ModuleNotFoundError|ImportError|SyntaxError|IndentationError|TabError): ", re.MULTILINE
)
_TOO_MANY: Final = re.compile(r"\b429\b|[Tt]oo [Mm]any [Rr]equests|rate limit exceeded")
_NO_TESTS: Final = re.compile(
    r"^(?:=+ )?no tests ran|^NO TESTS RAN|No tests? (?:files? )?(?:were )?found|"
    r"no test files found|No tests executed|Error: No test files",
    re.IGNORECASE | re.MULTILINE,
)
# Said for each module, so it means nothing when another module fails.
_NO_TESTS_IN_MODULE: Final = re.compile(
    r"^\[INFO\] (?:No tests to run|Tests are skipped)\.|^> Task \S*[tT]est NO-SOURCE$",
    re.MULTILINE,
)
_CARGO_TESTS: Final = re.compile(
    r"^(?:running \d+ tests?|test result: )|\bSummary \[", re.MULTILINE
)
# Printed by a program that started well and then wanted something from a person.
_WAITS: Final = re.compile(
    r"EOFError|^usage: |^Usage: |the following arguments are required|"
    r"(?:Missing|Expected|Too few) (?:argument|command|option)|"
    r"sys\.argv\[\d\][^\n]*\n(?:[^\n]*\n)*?IndexError|NoSuchElementException: No line found|"
    r"^Usage of |required arguments were not provided|No such device or address|"
    r"Inappropriate ioctl for device|(?:Input|stdin) is not a (?:terminal|tty)|not a terminal|"
    r"Error opening terminal",
    re.MULTILINE | re.IGNORECASE,
)
# pip and uv, when no package has this name at all.
_NOT_ON_PYPI: Final = re.compile(
    r"\(from versions: none\)|was not found in the package registry|"
    r"Invalid requirement|not found on PyPI"
)
_WHEELS: Final = (
    "import json,re,sys,urllib.request as u;"
    'd=json.load(u.urlopen("https://pypi.org/pypi/%s/%s/json"%tuple(sys.argv[1:3]),timeout=30));'
    'f=[x["filename"] for x in d["urls"]];'
    's={int(m) for n in f if "linux" in n for m in re.findall(r"cp3(\\d+)-",n)};'
    "print(*sorted(s))"
)


def _waits(step: Step, output: str) -> bool:
    if step.name == "notebook":
        return "StdinNotImplementedError" in output
    return bool(_WAITS.search(output))


def _found_no_tests(outcome: Outcome) -> bool:
    output = outcome.output
    if outcome.timed_out or re.search(r"\b\d+ (?:failed|errors?)\b", output):
        return False
    counts = count_tests(output)
    if not outcome.ok:
        # Some tools end with an error when there are no tests. Nothing else may be wrong.
        return bool(_NO_TESTS.search(output)) and (counts is None or not counts.total)
    if _NO_TESTS.search(output) or _NO_TESTS_IN_MODULE.search(output):
        return True
    return "Finished `test` profile" in output and _CARGO_TESTS.search(output) is None


def _describe(cause: Cause) -> str:
    return cause.fix[0] if cause.fix else cause.headline


def _needs_python(cause: Cause, wanted: tuple[str, ...], version: str) -> Cause:
    name, exact = wanted
    asks = f"{cause.where} asks for" if cause.where else "The project asks for"
    return replace(
        cause,
        id="runtime-version",
        headline=f"{asks} {name} {exact}, which exists only for Python {version} and older.",
        details=(),
        fix=(f"echo {version} > .python-version",),
    )


# --- words for a verdict ---------------------------------------------------------------

_DOES: Final[tuple[tuple[str, str], ...]] = (
    ("install", "installs"),
    ("build", "builds"),
)
_CANNOT: Final[dict[str, str]] = {
    "install": "cannot be installed",
    "build": "cannot be built",
    "setup": "cannot be set up",
    "check": "has a file that is not valid",
    "test": "does not pass its tests",
    "imports": "cannot load a package it imports",
    "start": "does not start",
}
_ONLY_HERE: Final[frozenset[str]] = frozenset(
    {"not-committed", "letter-case", "own-path", "own-address", "secret-file", "own-computer-line"}
)


_TEST_FILE: Final = re.compile(
    r"(?:(?:^|/)test_[^/]*|_test|_spec|[.-](?:test|spec)|Tests?)\."
    r"(?:py|[cm]?[jt]sx?|go|rs|java|kt|cs|cpp|cc|c|rb|php|dart|swift|exs)$"
)
# Such tests look at a window and at the clock, and both are different on a server.
_IN_BROWSER: Final = re.compile(r"\((?:chromium|firefox|webkit)\)|Chrome ?Headless|HeadlessChrome")
_STOPPED_EARLY: Final = re.compile(r"^!+ Interrupted: \d+ errors? during collection", re.MULTILINE)
_NOTHING: Final = "was copied, and there was nothing to run."


def judge(tree: Tree, report: PartReport) -> None:
    """Choose the verdict and say it in one sentence."""

    cloned = tree.kind in {"git", "link"} and report.room != "local"
    thing = "A fresh clone" if cloned else "A fresh copy"
    does = [word for name, word in _DOES if name in report.passed]
    failed = report.failed
    if failed is None and not report.causes:
        report.verdict = Verdict.WORKS
        report.headline = _works(thing, does, report)
        if "It has no tests" in report.headline and _has_tests(tree, report.part.folder):
            report.headline = report.headline.replace("It has no tests", "Its tests were not run")
        if report.headline.endswith(_NOTHING):
            report.verdict = Verdict.UNKNOWN
            report.headline = "It has no tests, and nothing else of it was run."
        return
    if report.causes:
        report.verdict = Verdict.BROKEN
        only_here = tree.own and any(cause.id in _ONLY_HERE for cause in report.causes)
        if only_here:
            report.headline = "Works here, fails for everyone else."
        elif failed is not None:
            report.headline = f"{thing} {_cannot(failed, report)}."
        else:
            report.headline = f"{thing} does not work without changes."
        return
    assert failed is not None
    counts = report.counts
    tests = counts is not None and counts.failed > 0
    before = f"{thing} {listed(does)}" if does else ""
    if tests and counts is not None:
        some = f"{counts.failed:,} of {plural(counts.total, 'test')}"
        verb = "fails" if counts.failed == 1 else "fail"
        if _STOPPED_EARLY.search(failed.output):
            # Pytest counts files that it could not load as errors, and then runs no test.
            some, verb = plural(counts.failed, "test file"), "could not be loaded, so no test ran"
        if report.blocked is not None:
            report.verdict = Verdict.UNKNOWN
            report.headline = f"{some} {verb}. {report.blocked.headline}"
        elif (
            counts.failed * 2 >= counts.total
            or report.part.services
            or _IN_BROWSER.search(failed.output)
        ):
            # In a project that is alive, most tests pass.  When they do not, something around
            # them is missing, such as a program that the check did not start.
            report.verdict = Verdict.UNKNOWN
            report.headline = f"{some} {verb}, and the reason is not clear."
        else:
            report.verdict = Verdict.BROKEN
            report.headline = f"{before}, but {some} {verb}." if before else f"{some} {verb}."
        return
    report.verdict = Verdict.UNKNOWN
    if report.blocked is not None:
        report.headline = report.blocked.headline
    else:
        what = failed.text if len(failed.text) < 60 else f"The {failed.name} step"
        report.headline = f"{what} failed, and the reason is not clear."


def _cannot(failed: Result, report: PartReport) -> str:
    if failed.name != "notebook":
        return _CANNOT.get(failed.name, "does not work")
    all_ = [result.status for result in report.results if result.name == "notebook"]
    if len(all_) == 1:
        return "cannot run its notebook"
    return f"cannot run {all_.count('failed')} of its {len(all_)} notebooks"


def _has_tests(tree: Tree, folder: str) -> bool:
    return any(
        _TEST_FILE.search(path) and not IGNORED_FOLDERS.search(path)
        for path in Folder(tree, folder).files
    )


def _works(thing: str, does: list[str], report: PartReport) -> str:
    passed = report.passed
    counts = report.counts
    if "test" in passed and counts is not None and counts.failed:
        some = f"{counts.failed:,} of {plural(counts.total, 'test')}"
        verb = "fails" if counts.failed == 1 else "fail"
        start = f"{thing} {listed(does)}. " if does else ""
        return f"{start}{some} {verb}, and its own command accepts that."
    if "test" in passed and not report.no_tests:
        here = " on this computer" if report.room == "local" else ""
        return f"{thing} {listed([*does, 'passes its tests'])}{here}."
    if "test" in passed and "build" not in passed and report.part.manager in {"Maven", "Gradle"}:
        # These two compile everything before they look for tests.
        does = [*does, "builds"]
    if report.skipped:
        return f"{thing} {listed(does)}. Its settings skip the tests."
    if "start" in passed:
        does = [*does, "starts"]
    notebooks = sum(result.name == "notebook" for result in report.results)
    if notebooks:
        which = "notebook" if notebooks == 1 else f"{notebooks} notebooks"
        return f"{thing} {listed([*does, f'runs its {which}'])}."
    if "start" in passed:
        return f"{thing} {listed(does)}. It has no tests."
    if "files" in passed:
        return "Every file that the pages use is there."
    rest = "It has no tests" + (", and it was not started." if report.not_started else ".")
    if report.not_started.startswith("jupyter "):
        many = len(report.part.named("notebook")) > 1
        rest = "Its notebooks were not run." if many else "Its notebook was not run."
    if "imports" in passed:
        if does:
            return f"{thing} installs, and everything it imports is there. {rest}"
        return f"Everything it imports is there. {rest}"
    if "check" in passed and not report.not_started:
        return "Every file is valid. Nothing was run, because there are no tests."
    if does:
        return f"{thing} {listed(does)}. {rest}"
    if "check" in passed:
        return f"Every file is valid. {rest}"
    return f"{thing} {_NOTHING}"


# --- several attempts ------------------------------------------------------------------


def _try(tree: Tree, part: Part, settings: Settings, watch: Watch) -> PartReport:
    """One plan, started again when it needs another runtime version."""

    wanted = dict(settings.options.versions)
    before: list[Cause] = []
    tried: set[tuple[str, str]] = set()
    for restarts in range(_MAX_RESTARTS + 1):
        attempt = _Attempt(tree, part, settings, watch)
        attempt.before = before
        try:
            return attempt.run()
        except _Restart as restart:
            # Everything else is found again in the new room, unless the version explains it.
            # Of several versions for one language, only the last one is worth writing down.
            before = [*(_without_version(cause) for cause in before), restart.cause]
            again = (restart.language, restart.version) in tried
            tried.add((restart.language, restart.version))
            wanted[restart.language] = restart.version
            settings = replace(
                settings,
                options=replace(settings.options, versions=tuple(wanted.items())),
            )
            if again or restarts == _MAX_RESTARTS:
                # No version fits everything, so none of them is good advice.
                before = [_without_version(cause) for cause in before]
                break
            part = _replanned(tree, part, settings.options)
            watch.say(f"Starting again with {part.runtime}")
    report = attempt.report
    report.causes = [cause for cause in before if cause.fault == "project"]
    report.reason = before[-1]
    judge(tree, report)
    if not report.causes:
        # The last attempt was given up, so it proves nothing.
        report.verdict, report.headline = Verdict.UNKNOWN, before[-1].headline
    return report


def _without_version(cause: Cause) -> Cause:
    return replace(cause, fix=tuple(text for text in cause.fix if not text.startswith("echo ")))


def _replanned(tree: Tree, part: Part, options: Options) -> Part:
    plan = make_plan(tree, part.folder, options)
    if not plan.parts:
        return part
    main = plan.parts[0]
    for candidate in (main, main.alternative):
        if candidate is not None and candidate.source == part.source:
            return candidate
    return main


# Another plan does not help against these.
_FINAL: Final[frozenset[str]] = frozenset(
    {"memory", "disk", "network", "gpu", "android", "variable", "room", "secret-file"}
)


def _progress(report: PartReport) -> tuple[int, int, int]:
    rank = {Verdict.WORKS: 2, Verdict.BROKEN: 1, Verdict.UNKNOWN: 0}[report.verdict]
    passed = report.counts.passed if report.counts is not None else 0
    good = report.passed & {"install", "build", "test", "start", "notebook"}
    return rank, len(good), passed


def check_part(tree: Tree, part: Part, settings: Settings, watch: Watch) -> PartReport:
    """Check one part, and look for problems that a run does not show."""

    if settings.local:
        part = settle(part)
    watch.part(part)
    twice = settings.twice and not settings.local and part.language not in {"pages", "dockerfile"}
    if twice:
        part = with_packaging(part)
    report = _check_part(tree, part, settings, watch)
    if twice and report.verdict is Verdict.WORKS:
        _compare(tree, report, settings, watch)
    if tree.own and not part.refusal:
        _review(tree, report)
    watch.judged(report)
    return report


class _Quiet(Watch):
    """Shows a whole second run as one step."""

    def __init__(self, watch: Watch) -> None:
        self._watch = watch

    def line(self, text: str) -> None:
        self._watch.line(text)

    def tick(self) -> None:
        self._watch.tick()


def _compare(tree: Tree, report: PartReport, settings: Settings, watch: Watch) -> None:
    """Build the same part again and compare the files that come out."""

    text = "everything again in a new container"
    if not report.outputs:
        report.notes.append("The build makes no files, so there was nothing to compare.")
        return
    watch.begin("repeat", text)
    second = _try(tree, report.part, settings, _Quiet(watch))
    different = differences(report.outputs, second.outputs)
    same = len(report.outputs) - len(different)
    result = Result(
        "repeat",
        text,
        "failed" if different else "ok",
        second.seconds,
        output="\n".join(different),
        note=f"{len(different)} of {plural(len(report.outputs), 'file')} differ"
        if different
        else f"{plural(same, 'file')} identical",
    )
    report.results.append(result)
    watch.end(result)
    if not different:
        report.notes.append("Two builds gave exactly the same files.")
        return
    shown = ", ".join(different[:4]) + (f" and {len(different) - 4} more" if different[4:] else "")
    report.causes = [
        Cause(
            "not-reproducible",
            f"Two builds of the same files gave different results: {shown}",
            details=("Usual reasons are the time of the build, random names and file order.",),
            subject=different[0],
        )
    ]
    report.verdict = Verdict.BROKEN
    report.headline = "It works, but every build gives different files."


def _review(tree: Tree, report: PartReport) -> None:
    """Add what can be seen without running anything."""

    review = Review(Facts(tree, report.part.folder))
    found: list[Cause] = []
    if report.room == "local" and ignores_case(Path.cwd()):
        # Here "./Helper" finds helper.js; on Linux it does not.
        found += review.imports()
    if report.not_started:
        # Nobody saw this program run, so its text has to tell.
        found += [*review.files(report.part), *review.opened_paths()]
    known = {cause.key for cause in report.causes}
    found = [cause for cause in found if cause.key not in known]
    if found and report.verdict is not Verdict.UNKNOWN:
        report.causes += found
        report.verified = False
        judge(tree, report)
    report.warnings += [
        text for text in review.warnings(report.part, report.causes) if text not in report.warnings
    ]


def _check_part(tree: Tree, part: Part, settings: Settings, watch: Watch) -> PartReport:
    """Follow the project's workflow; when that is impossible, use its own files."""

    if part.refusal:
        blocked = Cause("unsupported", part.refusal, "room")
        return PartReport(
            part, "none", verdict=Verdict.UNKNOWN, headline=part.refusal, blocked=blocked
        )
    if part.language == "pages":
        from .webpages import check_pages

        return check_pages(tree, part, watch)
    if part.language == "dockerfile":
        from .dockerfile import check_dockerfile

        return check_dockerfile(tree, part, settings, watch)
    report = _try(tree, part, settings, watch)
    explained = report.causes or (report.blocked is not None and report.blocked.id in _FINAL)
    if report.verdict is not Verdict.WORKS and not explained and part.alternative is not None:
        source = part.source or part.steps[0].source
        other = part.alternative.source or "the project's own files"
        watch.say(f"{source} could not be followed, so trying {other}")
        second = _try(tree, part.alternative, settings, watch)
        if _progress(second) > _progress(report):
            second.notes.append(f"The commands of {source} did not work here.")
            report = second
            proven = _PROVEN | ({"not-committed"} if tree.own else set())
            certain = report.verified or any(cause.id in proven for cause in report.causes)
            unclear = report.verdict is Verdict.UNKNOWN and report.blocked is None
            if (report.verdict is Verdict.BROKEN and not certain) or (unclear and report.failed):
                # The project knows a way that works, and this was only a guess at it.
                _doubt(report, source)
    failed = report.failed
    if failed is not None and failed.name == "build" and Facts(tree).comfy_nodes:
        # Its finished files are in the repository, and people only copy it.
        report.verdict, report.causes, report.reason = Verdict.UNKNOWN, [], None
        report.headline = (
            f"{failed.text} fails, but people use this add-on for ComfyUI without building it."
        )
        return report
    return _on_that_day(tree, report, settings, watch)


# The project's own files prove these, whatever command found them.
_PROVEN: Final[frozenset[str]] = _ONLY_HERE - {"not-committed"} | {
    "conflict",
    "encoding",
    "no-such-version",
    "not-executable",
    "private-package",
    "submodule",
}


def _doubt(report: PartReport, source: str) -> None:
    """The usual commands fail, but the project's own way could not be tried to its end."""

    failed = report.failed
    what = failed.text if failed is not None and len(failed.text) < 60 else "The usual way"
    report.verdict = Verdict.UNKNOWN
    report.headline = f"{what} fails, and the steps in {source} could not be followed here."
    report.notes += [f"It may be this: {cause.headline}" for cause in report.causes[:2]]
    report.causes, report.reason = [], None


def _on_that_day(tree: Tree, report: PartReport, settings: Settings, watch: Watch) -> PartReport:
    """Repeat a failed check with the packages of the day of the project's last change."""

    failed, day, part = report.failed, tree.last_change(), report.part
    if failed is None or day is None or settings.local or report.seconds > _REWIND_SECONDS:
        return report
    if not past.may_help(part, day, report.reason):
        return report
    here = Folder(tree, part.folder)
    image = Facts(tree, part.folder).docker_environment
    if (
        part.language == "python"
        and failed.name in {"imports", "start"}
        and image
        and not Project(here).declared()
    ):
        # Only the container has the right versions, and here the newest ones were installed.
        report.verdict, report.causes, report.reason = Verdict.UNKNOWN, [], None
        report.headline = (
            f"The project runs in the container of {image}, and it does not start without it."
        )
        return report
    version = past.runtime(here, part, day)
    options = replace(
        settings.options,
        day=day,
        versions=tuple({**dict(settings.options.versions), part.language: version}.items()),
    )
    then = _replanned(tree, part, options)
    if then.runtime == part.runtime and not past.rewound(then):
        # The same packages would be installed again.
        return report
    text = f"again with the packages of {past.spoken(day)}"
    watch.begin("rewind", text)
    second = _try(tree, then, replace(settings, options=options), _Quiet(watch))
    works = second.failed is None and second.blocked is None and failed.name in second.passed
    result = Result(
        "rewind",
        text,
        "ok" if works else "failed",
        second.seconds,
        output="\n".join(f"$ {item.command}\n{item.output}" for item in second.results),
        note=second.counts.text() if second.counts is not None else "",
    )
    report.results.append(result)
    watch.end(result)
    if works:
        found = past.moves(here, then, second.installed, report.installed)
        if not found and second.part.runtime == part.runtime:
            # The same versions and another result: nothing that can be explained.
            report.warnings.append("The same check failed at first and passed when repeated.")
            return report
        cause = past.changed(here, part, second.part, report.reason, day, found)
        report.causes = [*second.causes, cause]
        report.reason, report.blocked, report.verified = cause, None, True
        judge(tree, report)
    elif not {"install", "build"} & {item.name for item in second.results if not item.ok}:
        report.notes.append(f"With the packages of {past.spoken(day)} it does not work either.")
    return report


def check(
    tree: Tree, plan: Plan, settings: Settings, watch: Watch, *, title: str, argument: str
) -> Report:
    """Check every part of a project."""

    engine = settings.engine
    report = Report(
        title,
        argument,
        tree.kind,
        len(tree.entries),
        engine.title if engine is not None else "this computer",
        tree.commit,
        notes=[*plan.notes, *tree.notes],
        others=plan.others,
    )
    for part in plan.parts:
        report.parts.append(check_part(tree, part, settings, watch))
    if isinstance(tree, FolderTree):
        report.notes += _about_folder(tree)
    if any(part.room == "local" for part in report.parts):
        report.notes.append(
            "Differences between Windows, macOS and Linux were not tested. "
            "With Docker or Podman installed, they are."
        )
    if plan.others:
        report.notes.append(not_checked(plan.others))
    return report


def not_checked(folders: list[str]) -> str:
    names = [*folders[:5], *([f"{len(folders) - 5} more"] if len(folders) > 5 else [])]
    if len(folders) == 1:
        return f"{names[0]} has a project of its own. To check it, name that folder."
    return f"{listed(names)} have projects of their own. To check one, name its folder."


def _about_folder(tree: FolderTree) -> list[str]:
    """How this copy differs from what other people receive right now."""

    notes = []
    changed = tree.changed()
    if changed:
        verb = "has" if changed == 1 else "have"
        notes.append(
            f"{plural(changed, 'file')} {verb} changes that are not committed. "
            "They were checked as they are now."
        )
    for path, names in tree.exposed.items():
        notes.append(
            f"{path} was not copied: it is in git and seems to hold real secrets "
            f"({', '.join(names[:3])})."
        )
    return notes


__all__ = [
    "PartReport",
    "Report",
    "Result",
    "Settings",
    "Verdict",
    "Watch",
    "check",
    "check_part",
    "judge",
    "not_checked",
]
