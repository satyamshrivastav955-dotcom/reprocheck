"""What people see, character by character."""

from __future__ import annotations

import io

import pytest

from worksthere.trial.causes import Cause
from worksthere.trial.counts import Counts
from worksthere.trial.plan import Part, Plan, Service, Step
from worksthere.trial.runner import PartReport, Report, Result, Verdict
from worksthere.trial.screen import Screen, duration, is_command


class Terminal(io.StringIO):
    encoding = "utf-8"  # type: ignore[assignment]
    columns = 80

    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def plain_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("NO_COLOR", "FORCE_COLOR", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm")


def show(report: Report, *, plain: bool = False, color: bool = False) -> str:
    out = Terminal()
    screen = Screen(out, io.StringIO(), plain=plain)
    screen.color = color
    screen.header(report.title)
    for part in report.parts:
        screen.part(part.part)
        for result in part.results:
            screen.begin(result.name, result.text)
            screen.end(result)
        screen.judged(part)
    screen.report(report)
    return out.getvalue()


def make(verdict: Verdict, headline: str, results: list[Result], **more: object) -> Report:
    part = Part(".", "python", "Python 3.11", "pip", "python:3.11")
    report = PartReport(part, "container", results, verdict, headline)
    for name, value in more.items():
        setattr(report, name, value)
    return Report("my-app", ".", "git", 14, "Docker", parts=[report])


def broken() -> Report:
    cause = Cause(
        "not-committed",
        "app.py:1 imports helper, but helper.py is not in git.",
        details=(".gitignore line 1 excludes it.",),
        fix=("git add -f helper.py",),
        subject="helper.py",
    )
    return make(
        Verdict.BROKEN,
        "Works here, fails for everyone else.",
        [
            Result("copy", "14 committed files", seconds=0.1),
            Result("install", "pip install -r requirements.txt", seconds=6.2),
            Result("test", "pytest", "fixed", 1.4, counts=Counts(4), note="4 passed"),
        ],
        causes=[cause],
        verified=True,
        counts=Counts(4),
    )


def row(left: str, right: str) -> str:
    return left + " " * (80 - len(left) - len(right)) + right


def test_a_broken_project() -> None:
    assert show(broken()).splitlines() == [
        row("worksthere  my-app", "Python 3.11 · pip"),
        "",
        row("  ✓ copy       14 committed files", "0.1s"),
        row("  ✓ install    pip install -r requirements.txt", "6.2s"),
        row("  ✗ test       pytest   4 passed with the fix", "1.4s"),
        "",
        "  BROKEN  Works here, fails for everyone else.",
        "",
        "  app.py:1 imports helper, but helper.py is not in git.",
        "  .gitignore line 1 excludes it.",
        "  Fix   git add -f helper.py",
        "",
        "  Checked: with this fix it installs and passes 4 tests.",
        "",
        "  Next    worksthere fix     makes these changes for you",
        "  Log     worksthere log     shows everything that was printed",
    ]


@pytest.mark.parametrize(
    ("step", "text"),
    [
        ("imports", "\n\n  Checked: with this fix it finds everything it imports.\n\n  Next"),
        ("check", "\n  Fix   git add -f helper.py\n\n  Next"),
    ],
)
def test_what_was_checked_after_the_fix(step: str, text: str) -> None:
    report = broken()
    report.parts[0].counts = None
    report.parts[0].results = [Result(step, "", "fixed", 1.4)]
    assert text in show(report)


def test_a_working_project() -> None:
    report = make(
        Verdict.WORKS,
        "A fresh clone installs and passes its tests.",
        [Result("test", "go test ./...", seconds=9.3, counts=Counts(148), note="148 passed")],
    )

    text = show(report)

    assert "  ✓ test       go test ./...   148 passed" in text
    assert "  WORKS  A fresh clone installs and passes its tests.\n" in text
    assert "  Next    worksthere ci     runs this on every push\n" in text


def test_an_unclear_failure_shows_the_real_lines() -> None:
    report = make(
        Verdict.UNKNOWN,
        "make failed, and the reason is not clear.",
        [Result("build", "make", "failed", 2.0)],
        excerpt=["ld: cannot find the thing"],
    )

    text = show(report)

    assert "  COULDN'T TELL  make failed, and the reason is not clear.\n" in text
    assert "  │ ld: cannot find the thing\n" in text


def test_plain_output_is_ascii() -> None:
    text = show(broken(), plain=True)

    assert text.isascii()
    assert "  + copy       14 committed files" in text
    assert "  x test       pytest" in text


def test_words_carry_the_meaning_without_color() -> None:
    colored = show(broken(), color=True)

    assert "\x1b[1;7;31m BROKEN \x1b[0m" in colored
    assert "BROKEN" in show(broken())


def test_text_from_a_project_cannot_control_the_terminal() -> None:
    report = make(
        Verdict.UNKNOWN,
        "It failed.",
        [Result("test", "pytest \x1b[2J\x07", "failed", 1.0)],
        excerpt=["\x1b]0;title\x07oops\x1b[31m"],
    )

    text = show(report)

    assert "\x1b" not in text and "\x07" not in text


def test_no_line_is_wider_than_the_terminal() -> None:
    long = "a/very/long/path/" * 12
    report = make(
        Verdict.BROKEN,
        "Something with a rather long explanation that has to go over more than one line here.",
        [Result("install", f"pip install {long}", seconds=1.0, note="12 passed")],
        causes=[Cause("x", f"{long} is not there.", fix=(f"Look at {long} again.",))],
        warnings=["A long warning. " * 12],
    )

    assert max(len(line) for line in show(report).splitlines()) <= 80


def test_the_moving_part_never_reaches_a_file() -> None:
    out, live = io.StringIO(), io.StringIO()
    screen = Screen(out, live)
    screen.begin("test", "pytest")
    screen.line("working")
    screen.tick()
    screen.end(Result("test", "pytest", seconds=1.0))

    assert live.getvalue() == ""
    assert "\x1b" not in out.getvalue() and "\r" not in out.getvalue()


def test_the_moving_part_is_removed_before_a_finished_line() -> None:
    out, live = Terminal(), Terminal()
    screen = Screen(out, live)
    screen.begin("test", "pytest")
    screen.end(Result("test", "pytest", seconds=1.0))

    assert "pytest" in live.getvalue()
    assert live.getvalue().endswith("\r\x1b[2K\x1b[1A\x1b[2K\r")


def test_a_dry_run_says_where_each_command_comes_from() -> None:
    part = Part(
        ".",
        "node",
        "Node 22",
        "npm",
        "node:22",
        steps=[Step("install", "npm ci", "package-lock.json"), Step("test", "npm test", "ci.yml")],
        packages=["libvips-dev"],
        services=[Service("PostgreSQL", "postgres:17")],
    )
    out = Terminal()
    screen = Screen(out, io.StringIO())
    screen.color = False
    screen.plan("shop", Plan([part]))
    text = out.getvalue()

    assert "  Image   node:22\n" in text
    assert "  Adds    libvips-dev\n" in text
    assert "  Starts  PostgreSQL (postgres:17)\n" in text
    assert "  Runs    npm ci\n            from package-lock.json\n" in text
    assert text.endswith("  Nothing was run.\n")


def test_many_projects_make_a_table() -> None:
    out = Terminal()
    screen = Screen(out, io.StringIO(), compact=True)
    screen.color = False
    works = make(Verdict.WORKS, "Fine.", [Result("test", "x", seconds=3.0)], counts=Counts(12))
    screen.names(["alice.zip", "bob.zip"])
    screen.header("alice")
    screen.part(works.parts[0].part)
    screen.row("alice.zip", works)
    screen.row("bob.zip", broken())
    screen.summary([works, broken()])

    assert out.getvalue().splitlines() == [
        row("  WORKS          alice.zip  12 passed", "3.0s"),
        row("  BROKEN         bob.zip    app.py:1 imports helper, but helper.py is...", "7.7s"),
        "",
        "  1 of 2 work.",
        "  worksthere log NAME shows everything that one of them printed.",
    ]


@pytest.mark.parametrize(
    ("seconds", "text"), [(0.04, "0.0s"), (59.94, "59.9s"), (60, "1m00s"), (3725, "62m05s")]
)
def test_durations(seconds: float, text: str) -> None:
    assert duration(seconds) == text


def test_only_real_commands_look_like_commands() -> None:
    assert is_command("git add -f helper.py")
    assert is_command("npm install lodash")
    assert not is_command("Add requests to requirements.txt.")
    assert not is_command("Go to a project first, or name one: worksthere path/to/project")
