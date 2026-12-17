"""The command line: choices, questions, exit codes and complete local runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from worksthere.main import main
from worksthere.trial import command
from worksthere.trial.rooms import Engine, RoomError

from .trial_projects import git, make_repo, write

GOOD = {
    "calc.py": "def add(a, b):\n    return a + b\n",
    "test_calc.py": (
        "import unittest\n\nfrom calc import add\n\n\nclass TestAdd(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"
    ),
}


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKSTHERE_HOME", str(tmp_path / "state"))
    for name in ("GITHUB_ACTIONS", "FORCE_COLOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_COLOR", "1")


def engine_is(monkeypatch: pytest.MonkeyPatch, answer: Engine | RoomError | None) -> None:
    def find() -> Engine | None:
        if isinstance(answer, RoomError):
            raise answer
        return answer

    monkeypatch.setattr(command, "find_engine", find)


def test_version_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.startswith("worksthere ")
    assert main(["--help"]) == 0
    text = capsys.readouterr().out
    assert "worksthere github.com/user/repo" in text
    assert max(map(len, text.splitlines())) <= 80


def test_the_help_loads_almost_nothing() -> None:
    import subprocess

    code = (
        "import sys; from worksthere.main import main; main(['--help']); "
        "print(len([m for m in sys.modules if m.startswith('worksthere')]))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert int(done.stdout.splitlines()[-1]) <= 4


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--bogus"], "Unrecognized arguments: --bogus."),
        (["--timeout", "-1"], "--timeout must be more than 0 seconds."),
        (["--timeout", "soon"], "Argument --timeout: invalid float value: 'soon'."),
        (["nosuch"], "nosuch was not found."),
        (["*.nosuch"], "Nothing matches *.nosuch."),
        (["--env", "A B=1", "."], "A B is not a variable name."),
        (["--env", "NOT_SET_HERE", "."], "The variable NOT_SET_HERE is not set here."),
        (["log"], "Nothing has been checked yet."),
        (["fix"], "There is no check to take suggestions from."),
        (["clean", "--all"], "clean has no option --all."),
    ],
)
def test_wrong_use_is_explained(
    arguments: list[str],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    engine_is(monkeypatch, None)
    write(tmp_path / "app", GOOD)
    monkeypatch.chdir(tmp_path / "app")

    assert main([*arguments]) == 2
    captured = capsys.readouterr()
    assert captured.err.splitlines()[0] == message
    assert captured.out == ""


def test_a_healthy_project_on_this_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path / "calc", GOOD)
    monkeypatch.chdir(root)

    assert main(["--local"]) == 0
    text = capsys.readouterr().out
    assert "WORKS  A fresh copy passes its tests on this computer." in text
    assert "1 passed" in text
    assert "Differences between Windows, macOS and Linux were not tested." in text
    assert git(root, "status", "--short") == ""

    assert main(["log"]) == 0
    log = capsys.readouterr().out
    assert "unittest" in log and "Ran 1 test" in log


def test_a_missing_file_on_this_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {**GOOD, "calc.py": "from helper import add\n", ".gitignore": "helper.py\n"}
    root = make_repo(tmp_path / "calc", files, {"helper.py": "def add(a, b):\n    return a + b\n"})
    monkeypatch.chdir(root)

    assert main(["--local", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    part = data["projects"][0]["parts"][0]
    assert part["causes"][0]["id"] == "not-committed"
    assert (part["causes"][0]["file"], part["causes"][0]["line"]) == ("calc.py", 1)
    assert part["fixes_verified"] is True

    assert main(["fix", "--yes"]) == 0
    assert git(root, "status", "--short") == "A  helper.py"
    capsys.readouterr()
    assert main(["--local"]) == 0


def test_values_from_the_person_reach_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path / "app", {"show.py": "import os\nprint(os.environ['GREETING'])\n"})
    monkeypatch.chdir(root)

    python = "python show.py"
    assert main(["--local", "--run", python, "--env", "GREETING=hello-there"]) == 0
    capsys.readouterr()
    main(["log"])
    log = capsys.readouterr().out
    assert "hello-there" not in log
    assert "***" in log


def test_a_dry_run_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine_is(monkeypatch, None)
    root = make_repo(tmp_path / "calc", GOOD)

    assert main([str(root), "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "python -m unittest" in text
    assert "Nothing was run." in text


def test_without_an_engine_nothing_runs_silently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine_is(monkeypatch, None)
    root = make_repo(tmp_path / "calc", GOOD)

    assert main([str(root)]) == 3
    error = capsys.readouterr().err
    assert "Neither Docker nor Podman is installed" in error
    assert "worksthere --local" in error


def test_an_engine_that_is_stopped_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine_is(monkeypatch, RoomError("Docker is installed but not running.", "Start it."))
    root = make_repo(tmp_path / "calc", GOOD)

    assert main([str(root)]) == 3
    error = capsys.readouterr().err
    assert error.splitlines()[:2] == ["Docker is installed but not running.", "Start it."]


def test_a_zip_never_runs_on_this_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from .test_trial_targets import make_zip

    path = make_zip(tmp_path / "homework.zip", {"main.py": "print(1)\n"})

    assert main([str(path), "--local"]) == 2
    assert "never runs directly on this computer" in capsys.readouterr().err
    engine_is(monkeypatch, None)
    assert main([str(path)]) == 3
    engine_is(monkeypatch, Engine("docker", "Docker"))
    # Nobody can answer the question here, so nothing runs without --yes.
    assert main([str(path)]) == 2
    assert "Add --yes to allow it." in capsys.readouterr().err


def test_web_pages_need_no_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine_is(monkeypatch, None)
    root = make_repo(
        tmp_path / "site",
        {"index.html": '<img src="Logo.png"><a href="about.html">x</a>', "logo.png": "x"},
    )

    assert main([str(root)]) == 1
    text = capsys.readouterr().out
    assert "index.html:1 uses Logo.png, but the file is named logo.png." in text
    assert "index.html:1 uses about.html, which is not in the project." in text


def test_an_empty_or_unknown_project_is_not_judged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path / "notes", {"notes.txt": "hello"})

    assert main([str(root), "--local"]) == 3
    assert 'worksthere --run "make test"' in capsys.readouterr().err


def test_several_projects_give_a_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path / "all" / "good", GOOD)
    make_repo(tmp_path / "all" / "page", {"index.html": '<img src="a.png">'})
    monkeypatch.chdir(tmp_path)

    assert main(["all/*", "nosuch", "--local"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split()[:2] == ["WORKS", "good"]
    assert lines[1].split()[:2] == ["BROKEN", "page"]
    assert "nosuch was not found." in lines[2]
    assert "  1 of 3 work, 1 could not be checked." in lines


def test_results_for_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path / "site", {"index.html": '<img src="a.png">'})
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    summary = tmp_path / "summary.md"

    assert main([str(root), "--markdown", str(summary)]) == 1
    assert "::error file=index.html,line=1::" in capsys.readouterr().out
    assert "BROKEN: site" in summary.read_text(encoding="utf-8")


def test_ci_writes_a_workflow_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(tmp_path / "app", GOOD)
    git(root, "remote", "add", "origin", "git@github.com:ann/app.git")
    monkeypatch.chdir(root)

    assert main(["ci"]) == 0
    text = (root / ".github/workflows/worksthere.yml").read_text(encoding="utf-8")
    assert "branches: [main]" in text
    assert "https://github.com/ann/app/actions/workflows/worksthere.yml/badge.svg" in (
        capsys.readouterr().out
    )
    assert main(["ci"]) == 0
    assert "is already there" in capsys.readouterr().out


def test_the_older_tools_are_still_reached(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["profiles"]) == 0
    assert "python" in capsys.readouterr().out.lower()
