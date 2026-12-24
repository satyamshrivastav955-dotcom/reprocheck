"""Runs, repairs and verdicts, with a room that answers from a script."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from worksthere.trial import runner
from worksthere.trial.planner import Options, make_plan
from worksthere.trial.rooms import ContainerRoom, Engine, Outcome
from worksthere.trial.runner import Report, Settings, Verdict, Watch, check
from worksthere.trial.tree import FolderTree, Tree

from .trial_projects import MemoryTree, make_repo

ENGINE = Engine("docker", "Docker")
Answer = str | tuple[int, str] | Callable[["ScriptedRoom"], Outcome]
OK = (0, "")


class ScriptedRoom(ContainerRoom):
    """Pretends to be a container; commands are answered from a table, in order."""

    answers: dict[str, list[Any]] = {}
    rooms: list[ScriptedRoom] = []

    def __init__(self, image: str) -> None:
        super().__init__(ENGINE, image, "/home/dev/app")
        self.commands: list[str] = []
        self.sent: list[list[str]] = []
        self.started: list[str] = []
        self.closed = False
        ScriptedRoom.rooms.append(self)

    def has_image(self, image: str | None = None) -> bool:
        return True

    def open(self) -> None:
        pass

    def send(self, tree: Tree) -> int:
        self.sent.append(sorted(tree.entries))
        return len(tree.entries)

    def start_services(self, services: Any, tick: Any = None) -> list[str]:
        self.started += [service.name for service in services]
        return []

    def settings_from_steps(self) -> tuple[dict[str, str], list[str]]:
        return {}, []

    def run(self, command: str, **options: Any) -> Outcome:
        self.commands.append(command)
        for text, answers in ScriptedRoom.answers.items():
            if text in command and answers:
                answer = answers.pop(0) if len(answers) > 1 else answers[0]
                code, output = answer
                timed_out = code == -1
                return Outcome(1 if timed_out else code, 1.0, output, timed_out)
        return Outcome(0, 0.1, "")

    def close(self) -> None:
        self.closed = True


class Recorder(Watch):
    def __init__(self) -> None:
        self.said: list[str] = []
        self.steps: list[tuple[str, str]] = []

    def say(self, text: str) -> None:
        self.said.append(text)

    def end(self, result: runner.Result) -> None:
        self.steps.append((result.name, result.status))


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Report]:
    def make_room(self: Any) -> ScriptedRoom:
        return ScriptedRoom(self.part.image)

    monkeypatch.setattr(runner._Attempt, "_make_room", make_room)
    ScriptedRoom.rooms = []

    def run(
        tree: Tree, answers: dict[str, list[Any]], watch: Watch | None = None, **options: Any
    ) -> Report:
        ScriptedRoom.answers = answers
        chosen = Options(**options)
        settings = Settings(ENGINE, chosen)
        plan = make_plan(tree, ".", chosen)
        return check(tree, plan, settings, watch or Watch(), title="app", argument=".")

    return run


PY = {
    "requirements.txt": "pytest\n",
    "app.py": "import helper\n",
    "test_app.py": "import app\n\n\ndef test_total():\n    pass\n",
}
MISSING = (
    1,
    'Traceback (most recent call last):\n  File "/home/dev/app/app.py", line 1, in <module>\n'
    "ModuleNotFoundError: No module named 'helper'\n",
)
PASSED = (0, "==== 4 passed in 0.10s ====\n")


def test_a_healthy_project_works(scripted: Callable[..., Report]) -> None:
    watch = Recorder()
    report = scripted(MemoryTree(PY), {"pytest": [PASSED]}, watch)
    part = report.parts[0]

    assert report.verdict is Verdict.WORKS
    assert part.headline == "A fresh clone installs and passes its tests."
    assert part.counts is not None and part.counts.passed == 4
    assert watch.steps == [("copy", "ok"), ("set up", "ok"), ("install", "ok"), ("test", "ok")]
    assert ScriptedRoom.rooms[0].closed


def test_a_fix_is_tried_in_the_room_and_proven(
    scripted: Callable[..., Report], tmp_path: Path
) -> None:
    root = make_repo(tmp_path / "app", {**PY, ".gitignore": "helper.py\n"}, {"helper.py": "X = 1"})
    watch = Recorder()

    report = scripted(FolderTree(root), {"pytest": [MISSING, PASSED]}, watch)
    part = report.parts[0]

    assert report.verdict is Verdict.BROKEN
    assert part.headline == "Works here, fails for everyone else."
    assert [cause.id for cause in part.causes] == ["not-committed"]
    assert part.verified
    # Only the missing file was sent later, and the step still counts as failed.
    assert ScriptedRoom.rooms[0].sent[1] == ["helper.py"]
    assert watch.steps[-1] == ("test", "fixed")
    assert part.passed >= {"install", "test"}


def test_one_run_finds_several_problems(scripted: Callable[..., Report]) -> None:
    requests = (1, "ModuleNotFoundError: No module named 'requests'\n")
    numpy = (1, "ModuleNotFoundError: No module named 'numpy'\n")
    files = {**PY, "app.py": "import requests\nimport numpy\n"}

    report = scripted(MemoryTree(files), {"pytest": [requests, numpy, PASSED]})
    part = report.parts[0]

    assert [cause.subject for cause in part.causes] == ["requests", "numpy"]
    assert part.verified
    assert "pip install requests" in ScriptedRoom.rooms[0].commands
    assert part.headline == "A fresh clone does not work without changes."


def test_failing_tests_are_broken_and_listed(scripted: Callable[..., Report]) -> None:
    failing = (
        1,
        "FAILED test_app.py::test_total - assert 1 == 2\n==== 1 failed, 3 passed in 0.12s ====\n",
    )

    part = scripted(MemoryTree(PY), {"pytest": [failing]}).parts[0]

    assert part.verdict is Verdict.BROKEN
    assert part.headline == "A fresh clone installs, but 1 of 4 tests fails."
    assert part.failures == ["test_app.py::test_total: assert 1 == 2"]
    assert not part.causes


def test_a_test_that_passes_when_repeated_is_a_warning(scripted: Callable[..., Report]) -> None:
    failing = (1, "FAILED test_app.py::test_a - boom\n==== 1 failed, 30 passed in 1s ====\n")
    passed = (0, "==== 31 passed in 1s ====\n")

    part = scripted(MemoryTree(PY), {"pytest": [failing, passed]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.warnings == ["1 test failed at first and passed when repeated: test_app.py::test_a"]


def test_an_unexplained_failure_is_never_called_broken(scripted: Callable[..., Report]) -> None:
    strange = (1, "collecting\nError: the frobnicator is not aligned\n")

    part = scripted(MemoryTree(PY), {"pip install -r": [strange]}).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.excerpt == ["Error: the frobnicator is not aligned"]
    assert part.headline == "pip install -r requirements.txt failed, and the reason is not clear."


def test_a_failed_download_says_nothing_about_the_project(scripted: Callable[..., Report]) -> None:
    offline = (1, "Temporary failure in name resolution\n")

    part = scripted(MemoryTree(PY), {"pip install -r": [offline]}).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.blocked is not None and part.blocked.id == "network"


def test_a_missing_runtime_version_starts_a_new_room(scripted: Callable[..., Report]) -> None:
    refused = (1, "ERROR: Package 'app' requires a different Python: 3.12.1 not in '<3.12'\n")
    watch = Recorder()

    part = scripted(MemoryTree(PY), {"pip install -r": [refused, OK], "pytest": [PASSED]}, watch)

    report = part.parts[0]
    assert [cause.id for cause in report.causes] == ["runtime-version"]
    assert report.verified
    assert [room.image.split("python")[1][:4] for room in ScriptedRoom.rooms] == ["3.12", "3.11"]
    assert "Starting again with Python 3.11" in watch.said
    assert all(room.closed for room in ScriptedRoom.rooms)


def test_a_documented_database_is_started_quietly(scripted: Callable[..., Report]) -> None:
    refused = (1, "redis.exceptions.ConnectionError: Error 111 connecting to localhost:6379.\n"
        "Connection refused.\n")  # fmt: skip
    files = {**PY, "README.md": "You need Redis.\n"}

    part = scripted(MemoryTree(files), {"pytest": [refused, PASSED]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert ScriptedRoom.rooms[0].started == ["Redis"]
    assert "It needs Redis on port 6379, as README.md says." in part.notes


def test_a_missing_variable_stops_the_check_without_blame(scripted: Callable[..., Report]) -> None:
    files = {
        **PY,
        "app.py": "import os\nKEY = os.environ['API_KEY']\n",
        "README.md": "Set API_KEY first.\n",
    }
    failed = (1, "    KEY = os.environ['API_KEY']\nKeyError: 'API_KEY'\n")

    part = scripted(MemoryTree(files), {"pytest": [failed]}).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.headline == "app.py:2 needs the variable API_KEY, as README.md says."
    assert part.blocked is not None and part.blocked.fix == ("worksthere --env API_KEY=...",)


def test_the_example_env_is_used_like_the_readme_says(scripted: Callable[..., Report]) -> None:
    files = {**PY, ".env.example": "PORT=3000\n"}
    strange = (1, "the settings are incomplete\n")

    part = scripted(MemoryTree(files), {"pytest": [strange, PASSED]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert ".env.example was copied to .env." in part.notes


def test_values_given_by_the_person_are_hidden(scripted: Callable[..., Report]) -> None:
    printed = (1, "Error: login with hunter2hunter2 was refused\n")

    report = scripted(
        MemoryTree(PY), {"pytest": [printed]}, env=(("TOKEN", "hunter2hunter2"), ("DEBUG", "1"))
    )

    output = report.parts[0].results[-1].output
    assert "hunter2" not in output and "***" in output


def test_a_workflow_that_cannot_be_followed_gives_way_to_the_projects_files(
    scripted: Callable[..., Report],
) -> None:
    files = {
        **PY,
        ".github/workflows/ci.yml": (
            "name: CI\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - uses: actions/setup-python@v5\n"
            "        with: {python-version: '3.12'}\n      - run: pip install -e .[special]\n"
            "      - run: pytest --forked\n"
        ),
    }
    answers = {
        "pytest --forked": [(1, "the special machine is not here\n")],
        "pytest": [PASSED],
    }
    watch = Recorder()

    part = scripted(MemoryTree(files), answers, watch).parts[0]

    assert part.verdict is Verdict.WORKS
    assert any("could not be followed" in text for text in watch.said)


def test_changes_that_are_not_committed_are_mentioned(
    scripted: Callable[..., Report], tmp_path: Path
) -> None:
    root = make_repo(tmp_path / "app", PY, {"app.py": "import helper  # new\n"})

    report = scripted(FolderTree(root), {"pytest": [PASSED]})

    assert report.notes == [
        "1 file has changes that are not committed. They were checked as they are now."
    ]
