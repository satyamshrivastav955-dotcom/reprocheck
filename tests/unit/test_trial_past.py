"""Repeating a failed check with the packages of the day a project was last changed."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest

from worksthere.trial import past
from worksthere.trial.causes import Cause, Edit
from worksthere.trial.past import Move
from worksthere.trial.runner import Report, Verdict
from worksthere.trial.tree import Folder

from .test_trial_runner import OK, PASSED, Recorder, ScriptedRoom, scripted
from .trial_projects import MemoryTree, plan_part

__all__ = ["scripted"]
DAY = date(2021, 6, 1)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("pip install -r requirements.txt", "uv pip install -r requirements.txt"),
        ("python -m pip install --user --progress-bar off flask", "uv pip install flask"),
        ("pip install --upgrade pip && pip install -e .", "uv pip install --upgrade pip && uv pip "
         "install -e ."),
        ("uv pip install flask", "uv pip install flask"),
        ("pip freeze", "pip freeze"),
        ("./tools/pip install flask", "./tools/pip install flask"),
    ],
)  # fmt: skip
def test_pip_commands_are_given_to_uv(command: str, expected: str) -> None:
    assert past.with_uv(command) == expected


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"requirements.txt": "flask\n"}, "3.9"),
        ({"setup.py": "from setuptools import setup\nsetup(python_requires='>=3.10')\n"}, "3.10"),
        ({"requirements.txt": "flask\n", ".python-version": "3.12\n"}, "3.12"),
        ({"requirements.txt": "flask\n", ".python-version": "3.10\n"}, "3.10"),
        ({"package.json": '{"scripts": {"test": "jest"}}'}, "16"),
        ({"package.json": '{"scripts": {"test": "jest"}, "engines": {"node": ">=22"}}'}, "22"),
    ],
)
def test_the_runtime_of_that_day(files: dict[str, str], expected: str) -> None:
    tree = MemoryTree({"app.py": "", **files} if "package.json" not in files else files)

    assert past.runtime(Folder(tree, "."), plan_part(tree), DAY) == expected


def test_only_projects_without_a_lockfile_go_back() -> None:
    pip = plan_part(MemoryTree({"requirements.txt": "flask\n", "app.py": ""}), day=DAY)
    npm = plan_part(MemoryTree({"package.json": '{"scripts": {"test": "jest"}}'}), day=DAY)
    locked = MemoryTree({"package.json": '{"scripts": {"test": "jest"}}', "package-lock.json": ""})

    assert pip.env["UV_EXCLUDE_NEWER"] == "2021-06-01T23:59:59Z"
    assert pip.steps[0].command == "uv pip install -r requirements.txt"
    assert npm.env["npm_config_before"] == "2021-06-01T23:59:59Z"
    assert past.rewound(pip) and past.rewound(npm)
    assert not past.rewound(plan_part(locked, day=DAY))


def test_a_new_project_does_not_go_back() -> None:
    part = plan_part(MemoryTree({"requirements.txt": "flask\n", "app.py": ""}))
    network = Cause("network", "A download failed.", "room")
    left_out = Cause("not-committed", "helper.py is not in git.")

    assert past.may_help(part, DAY, None)
    assert not past.may_help(part, None, None)
    assert not past.may_help(part, date.today() - timedelta(days=5), None)
    assert not past.may_help(part, DAY, network)
    assert not past.may_help(part, DAY, left_out)


def test_what_changed_starts_with_the_packages_that_the_project_uses() -> None:
    files = {"requirements.txt": "flask\nrequests\n", "app.py": "import flask, yaml\n"}
    tree = MemoryTree(files)
    then = {"flask": "2.0.1", "requests": "2.25.1", "werkzeug": "2.0.1", "pyyaml": "5.4.1",
            "six": "1.16.0"}  # fmt: skip
    now = {"flask": "3.1.2", "requests": "2.32.5", "werkzeug": "3.1.3", "pyyaml": "5.4.1"}

    found = past.moves(Folder(tree, "."), plan_part(tree), then, now)

    assert [move.name for move in found] == ["flask", "requests", "six", "werkzeug"]
    assert found[0].big and not found[1].big and not found[3].direct


FAILS = (1, "Error: the wheel does not turn\n")
BEFORE = "flask==2.0.1\nwerkzeug==2.0.1\npytest==6.2.4\n"
AFTER = "flask==3.1.2\nwerkzeug==3.1.3\npytest==6.2.4\n"
PROJECT = {
    "requirements.txt": "# what it needs\nflask>=1  # the server\npytest\n",
    "test_app.py": "import flask\n\n\ndef test_total():\n    pass\n",
}


def test_a_failure_goes_away_with_the_packages_of_that_day(
    scripted: Callable[..., Report],
) -> None:
    answers: dict[str, list[Any]] = {
        "uv pip freeze": [(0, AFTER), (0, BEFORE)],
        "pytest": [FAILS, PASSED],
    }
    watch = Recorder()

    part = scripted(MemoryTree(PROJECT, day=DAY), answers, watch).parts[0]

    assert part.verdict is Verdict.BROKEN and part.verified
    assert part.headline == "A fresh clone does not pass its tests."
    assert len(part.causes) == 1
    cause = part.causes[0]
    assert cause.id == "dependency-changed"
    assert cause.headline == (
        "It works with the packages of 1 June 2021, but not with those of today."
    )
    assert cause.details == (
        "That was the day of the project's last change.",
        "Changed since then: flask 2.0.1 → 3.1.2, werkzeug 2.0.1 → 3.1.3.",
        "It ran with Python 3.9 instead of Python 3.12.",
    )
    assert cause.fix == (
        "Write the versions that work into requirements.txt: flask==2.0.1, werkzeug==2.0.1.",
        "echo 3.9 > .python-version",
    )
    assert cause.edits == (
        Edit("replace", "requirements.txt", "flask==2.0.1  # the server", 2,
             "flask>=1  # the server"),
        Edit("append", "requirements.txt", "werkzeug==2.0.1"),
        Edit("write", ".python-version", "3.9"),
    )  # fmt: skip
    assert watch.steps[-1] == ("rewind", "ok")
    second = ScriptedRoom.rooms[1]
    assert "python3.9" in second.image
    assert "uv pip install -r requirements.txt" in second.commands


def test_a_failure_that_older_packages_do_not_change(scripted: Callable[..., Report]) -> None:
    watch = Recorder()

    part = scripted(MemoryTree(PROJECT, day=DAY), {"pytest": [FAILS]}, watch).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.excerpt == ["Error: the wheel does not turn"]
    assert "With the packages of 1 June 2021 it does not work either." in part.notes
    assert watch.steps[-1] == ("rewind", "failed")


def test_a_project_for_a_container_is_not_compared_with_older_packages(
    scripted: Callable[..., Report],
) -> None:
    files = {
        "main.py": "import flask\n\nflask.run()\n",
        "Dockerfile": "FROM python:3.7\nRUN pip install flask==1.0\n",
        "README.md": "Start it with docker compose up.\n",
    }
    bad = (1, "ImportError: cannot import name 'run' from 'flask'\n")
    watch = Recorder()

    part = scripted(MemoryTree(files, day=DAY), {"python -c": [bad] * 4}, watch).parts[0]

    assert part.verdict is Verdict.UNKNOWN and not part.causes
    assert part.headline == (
        "The project runs in the container of Dockerfile, and it does not start without it."
    )
    assert "rewind" not in dict(watch.steps)


def test_a_project_that_works_is_not_checked_twice(scripted: Callable[..., Report]) -> None:
    part = scripted(MemoryTree(PROJECT, day=DAY), {"pytest": [PASSED]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert len(ScriptedRoom.rooms) == 1
    assert "uv pip freeze" not in ScriptedRoom.rooms[0].commands


def test_only_the_older_runtime_helps(scripted: Callable[..., Report]) -> None:
    answers: dict[str, list[Any]] = {
        "uv pip freeze": [(0, BEFORE), (0, BEFORE)],
        "pytest": [FAILS, PASSED],
    }

    cause = scripted(MemoryTree(PROJECT, day=DAY), answers).parts[0].causes[0]

    assert cause.id == "runtime-version"
    assert cause.headline == "It works with Python 3.9, but not with Python 3.12."
    assert cause.fix == ("echo 3.9 > .python-version",)


def test_npm_projects_go_back_too(scripted: Callable[..., Report]) -> None:
    files = {"package.json": '{"scripts": {"test": "jest"}, "dependencies": {"chalk": "*"}}'}

    def listing(version: str) -> tuple[int, str]:
        return 0, '{"dependencies": {"chalk": {"version": "%s"}}}' % version

    answers: dict[str, list[Any]] = {
        "npm ls": [listing("5.6.2"), listing("4.1.1")],
        "npm test": [FAILS, OK],
    }

    part = scripted(MemoryTree(files, day=DAY), answers).parts[0]

    assert part.verdict is Verdict.BROKEN and part.verified
    assert part.causes[0].details[1] == "Changed since then: chalk 4.1.1 → 5.6.2."
    assert part.causes[0].fix == (
        "npm install --before=2021-06-01",
        "git add package-lock.json",
        "echo 16 > .nvmrc",
    )


def test_uv_projects_get_a_date_and_a_lockfile() -> None:
    tree = MemoryTree({"pyproject.toml": '[project]\nname = "app"\ndependencies = ["flask"]\n'})
    part = plan_part(tree)

    cause = past.changed(
        Folder(tree, "."), part, part, None, DAY, [Move("flask", "2.0.1", "3.1.2")]
    )

    assert cause.fix == (
        'Add exclude-newer = "2021-06-01" to [tool.uv] in pyproject.toml, then run: uv lock',
    )
    assert not cause.edits
