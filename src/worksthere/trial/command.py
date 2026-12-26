"""The command people type: ``worksthere``."""

from __future__ import annotations

import argparse
import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

from ..helptext import HELP
from .plan import Plan
from .planner import ConfigError, Options, make_plan
from .report import (
    EXIT_CODES,
    as_dict,
    as_log,
    as_markdown,
    github_marks,
    overall,
    plan_as_dict,
)
from .rooms import Engine, RoomError, find_engine
from .runner import Report, Settings, Verdict, check
from .screen import Screen, enable_terminal
from .targets import Target, TargetError, open_target

USAGE_ERROR: Final[int] = 2
COULD_NOT_TELL: Final[int] = EXIT_CODES[Verdict.UNKNOWN]
STOPPED: Final[int] = 130


class Refusal(Exception):
    """Nothing was checked; the message says why and the hint what to do."""

    def __init__(self, message: str, hint: str = "", code: int = COULD_NOT_TELL) -> None:
        super().__init__(message)
        self.hint = hint
        self.code = code


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        message = message[:1].upper() + message[1:]
        raise Refusal(f"{message}.", "worksthere --help", USAGE_ERROR)


def _parser() -> Parser:
    parser = Parser(prog="worksthere", add_help=False, allow_abbrev=False)
    parser.add_argument("targets", nargs="*")
    parser.add_argument("--run", action="append", default=[], metavar="COMMAND")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--twice", action="store_true")
    parser.add_argument("--env", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--timeout", type=float, metavar="SECONDS")
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--markdown", metavar="FILE")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--help", "-h", action="store_true")
    return parser


def _variables(items: list[str]) -> tuple[tuple[str, str], ...]:
    found = []
    for item in items:
        name, equals, value = item.partition("=")
        if not equals:
            # Like "docker run --env NAME": take the value from this terminal.
            if name not in os.environ:
                raise Refusal(f"The variable {name} is not set here.", f"--env {name}=value", 2)
            value = os.environ[name]
        if not name.replace("_", "a").isalnum():
            raise Refusal(f"{name or item} is not a variable name.", "--env NAME=VALUE", 2)
        found.append((name, value))
    return tuple(found)


def _targets(texts: list[str]) -> list[str]:
    """Expand patterns, because Windows shells leave that to the program."""

    import glob

    found: list[str] = []
    for text in texts or ["."]:
        if any(sign in text for sign in "*?[") and not Path(text).exists():
            matches = sorted(glob.glob(text))
            if not matches:
                raise Refusal(f"Nothing matches {text}.", code=USAGE_ERROR)
            found += matches
        else:
            found.append(text)
    return list(dict.fromkeys(found))


class _Search:
    """Ask for a container engine while the project is being read."""

    def __init__(self) -> None:
        self.engine: Engine | None = None
        self.error: RoomError | None = None
        self._thread = threading.Thread(target=self._look, daemon=True)
        self._thread.start()

    def _look(self) -> None:
        try:
            self.engine = find_engine()
        except RoomError as error:
            self.error = error

    def result(self) -> Engine | None:
        self._thread.join()
        if self.error is not None:
            raise self.error
        return self.engine


@dataclass
class Session:
    """One use of the command, with the person's choices."""

    arguments: argparse.Namespace
    screen: Screen
    search: _Search | None = None
    # The person agreed to run commands on this computer.
    here: bool = False
    # The person agreed to run somebody else's code in a container.
    trusted: bool = False

    @property
    def interactive(self) -> bool:
        asked = self.arguments.json or self.arguments.yes
        return not asked and sys.stdin.isatty() and sys.stdout.isatty()

    def ask(self, question: str, *, default: bool) -> bool:
        choices = "[Y/n]" if default else "[y/N]"
        try:
            answer = input(f"{question} {choices} ").strip().lower()
        except EOFError:
            return False
        return default if not answer else answer in {"y", "yes"}

    # --- where to run ------------------------------------------------------------------

    def room(self, target: Target) -> Engine | None:
        """The engine to use, or ``None`` for this computer."""

        own = target.tree.own
        if self.arguments.local:
            if own:
                return None
            raise Refusal(
                "Somebody else's project never runs directly on this computer.",
                "Leave out --local, so that it runs in a container.",
                USAGE_ERROR,
            )
        self.search = self.search or _Search()
        try:
            engine = self.search.result()
        except RoomError as error:
            hint = f"{error.hint}\nOr run on this computer: worksthere --local" if own else ""
            raise Refusal(str(error), hint or error.hint) from None
        if engine is None:
            self._without_engine(own)
            return None
        if not engine.linux:
            raise Refusal(
                "Docker is set to Windows containers.",
                'Choose "Switch to Linux containers" in the Docker menu.',
            )
        if not own and not self.trusted:
            self._trust()
        return engine

    def _without_engine(self, own: bool) -> None:
        if not own:
            raise Refusal(
                "Somebody else's project runs only in a container, and neither Docker nor "
                "Podman is installed.",
                "https://docs.docker.com/get-docker or https://podman.io",
            )
        if self.here:
            return
        if not self.interactive:
            raise Refusal(
                "Neither Docker nor Podman is installed, so there is no clean container.",
                "worksthere --local     runs on this computer, in an empty folder",
            )
        self.screen.paragraph(
            "Neither Docker nor Podman is installed. The project's own commands can run on this "
            "computer instead, in a temporary folder with an empty home. That finds most "
            "problems, but not those that appear only on another system.",
            "",
        )
        if not self.ask("\nRun them here?", default=True):
            raise Refusal("Nothing was run.")
        self.here = True
        self.screen.print()

    def _trust(self) -> None:
        if self.arguments.yes:
            self.trusted = True
            return
        if not self.interactive:
            raise Refusal(
                "This would run somebody else's code in a container.",
                "Add --yes to allow it.",
                USAGE_ERROR,
            )
        self.screen.paragraph(
            "This downloads somebody else's code and runs it in a container. The container "
            "sees the internet, but no files of this computer.",
            "",
        )
        if not self.ask("\nContinue?", default=True):
            raise Refusal("Nothing was run.")
        self.trusted = True
        self.screen.print()

    # --- one project -------------------------------------------------------------------

    def options(self, target: Target, local: bool, limit: float | None = None) -> Options:
        return Options(
            run=tuple(self.arguments.run),
            env=_variables(self.arguments.env),
            limit=limit or self.arguments.timeout,
            local=local,
            windows=local and os.name == "nt",
            repository=target.repository,
        )

    def _open(self, argument: str) -> Target:
        try:
            return open_target(argument)
        except TargetError as error:
            raise Refusal(str(error), error.hint, USAGE_ERROR) from None

    def _plan(self, target: Target, options: Options) -> Plan:
        try:
            plan = make_plan(target.tree, target.folder, options)
        except ConfigError as error:
            raise Refusal(str(error), code=USAGE_ERROR) from None
        if not plan.parts:
            raise Refusal(
                f"There is nothing in {target.title} that this tool knows how to check.",
                'Name the command yourself: worksthere --run "make test"',
            )
        return plan

    def describe(self, argument: str) -> dict[str, Any]:
        """``--dry-run``: show what would run, and return the same as data."""

        target = self._open(argument)
        try:
            plan = self._plan(target, self.options(target, local=bool(self.arguments.local)))
        finally:
            target.close()
        if not self.screen.quiet:
            self.screen.plan(target.title, plan)
        return plan_as_dict(target.title, argument, plan)

    def check(self, argument: str) -> Report:
        """Check one target."""

        from .store import save

        if not self.arguments.local:
            self.search = self.search or _Search()
        target = self._open(argument)
        try:
            options = self.options(target, local=bool(self.arguments.local))
            plan = self._plan(target, options)
            engine = None
            if any(not part.refusal and part.language != "pages" for part in plan.parts):
                engine = self.room(target)
                if engine is None and not options.local:
                    # A workflow's bash commands cannot be used on Windows.
                    options = self.options(target, local=True)
                    plan = self._plan(target, options)
            settings = Settings(
                engine, options, cache=not self.arguments.no_cache, twice=self.arguments.twice
            )
            self.screen.header(target.title)
            report = check(
                target.tree,
                plan,
                settings,
                self.screen,
                title=target.title,
                argument=target.argument,
            )
        finally:
            target.close()
        root = getattr(target.tree, "root", None) if target.tree.kind in {"git", "folder"} else None
        save(argument, as_dict([report]), as_log(report), root)
        return report


def open_session(argv: list[str]) -> Session:
    """A session for another program: it prints nothing and asks nothing."""

    arguments = _parser().parse_intermixed_args(argv)
    return Session(arguments, Screen(quiet=True), trusted=True)


def run(argv: list[str]) -> int:
    """Entry point; returns the exit code."""

    for stream in (sys.stdout, sys.stderr):
        # Windows pipes use an old encoding that has no check marks.
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    enable_terminal()
    command = argv[0] if argv else ""
    try:
        if command in _COMMANDS:
            return _COMMANDS[command](argv[1:])
        return _check(argv[1:] if command == "check" else argv)
    except Refusal as refusal:
        sys.stdout.flush()
        screen = Screen(sys.stderr)
        screen.problem(str(refusal), refusal.hint)
        return refusal.code
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return STOPPED
    except BrokenPipeError:
        # The reader, such as "head", has seen enough.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def _check(argv: list[str]) -> int:
    parser = _parser()
    arguments = parser.parse_intermixed_args(argv)
    if arguments.help:
        print(HELP, end="")
        return 0
    if arguments.timeout is not None and arguments.timeout <= 0:
        raise Refusal("--timeout must be more than 0 seconds.", code=USAGE_ERROR)
    targets = _targets(arguments.targets)
    many = len(targets) > 1 and not arguments.dry_run
    screen = Screen(
        plain=arguments.plain,
        verbose=arguments.verbose and not arguments.json,
        quiet=arguments.json,
        compact=many and not arguments.verbose,
    )
    session = Session(arguments, screen, trusted=arguments.yes)
    if arguments.dry_run:
        plans = [session.describe(text) for text in targets]
        if arguments.json:
            import json

            print(json.dumps(plans, ensure_ascii=False, indent=2))
        return 0
    reports = _many(session, targets) if many else _one(session, targets)
    if arguments.json:
        import json

        print(json.dumps(as_dict(reports), ensure_ascii=False, indent=2))
    if arguments.markdown:
        with open(arguments.markdown, "a", encoding="utf-8") as stream:
            stream.write(as_markdown(reports))
    if os.environ.get("GITHUB_ACTIONS") == "true" and not arguments.json:
        print("\n".join(github_marks(reports)))
    return EXIT_CODES[overall(reports)]


def _one(session: Session, targets: list[str]) -> list[Report]:
    reports = [session.check(text) for text in targets]
    for report in reports:
        session.screen.report(report)
    return reports


def _many(session: Session, targets: list[str]) -> list[Report]:
    """Several projects, for example a folder of homework: one line for each."""

    screen = session.screen
    screen.names([Path(text.rstrip("/\\")).name or text for text in targets])
    reports: list[Report] = []
    for text in targets:
        name = Path(text.rstrip("/\\")).name or text
        try:
            report = session.check(text)
        except Refusal as refusal:
            if refusal.code != USAGE_ERROR and not reports:
                raise
            report = Report(name, text, "", 0, "", problem=str(refusal))
        reports.append(report)
        screen.row(name, report)
    screen.summary(reports)
    return reports


def _log(argv: list[str]) -> int:
    from .extras import log

    return log(argv)


def _fix(argv: list[str]) -> int:
    from .fix import fix

    return fix(argv)


def _ci(argv: list[str]) -> int:
    from .extras import ci

    return ci(argv)


def _doctor(argv: list[str]) -> int:
    from .extras import doctor

    return doctor(argv)


def _clean(argv: list[str]) -> int:
    from .extras import clean

    return clean(argv)


def _help(argv: list[str]) -> int:
    print(HELP, end="")
    return 0


_COMMANDS: Final[dict[str, Callable[[list[str]], int]]] = {
    "ci": _ci,
    "clean": _clean,
    "doctor": _doctor,
    "fix": _fix,
    "help": _help,
    "log": _log,
}

__all__ = ["HELP", "Parser", "Refusal", "Session", "USAGE_ERROR", "open_session", "run"]
