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

from .trial_projects import MemoryTree, make_repo, notebook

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


OFFLINE = (1, "Temporary failure in name resolution\n")


def test_a_failed_download_says_nothing_about_the_project(
    scripted: Callable[..., Report], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "_PAUSES", (0.0, 0.0))

    part = scripted(MemoryTree(PY), {"pip install -r": [OFFLINE]}).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.blocked is not None and part.blocked.id == "network"
    installs = [text for text in ScriptedRoom.rooms[0].commands if "pip install -r" in text]
    assert len(installs) == 3


def test_a_short_outage_of_a_server_is_waited_out(
    scripted: Callable[..., Report], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "_PAUSES", (0.0, 0.0))
    watch = Recorder()

    part = scripted(
        MemoryTree(PY | {"helper.py": ""}),
        {"pip install -r": [OFFLINE, OFFLINE, OK], "pytest": [PASSED]},
        watch,
    ).parts[0]

    assert part.verdict is Verdict.WORKS
    assert not part.causes and part.blocked is None
    assert ("install", "ok") in watch.steps
    assert watch.said.count("A download failed. Trying again in a moment") == 2


def test_a_library_that_wants_a_feature_to_be_chosen(scripted: Callable[..., Report]) -> None:
    files = {"Cargo.toml": '[package]\nname = "a"\n[features]\nadd = []\n', "src/lib.rs": ""}
    refuses = (101, "error: at least one derive feature must be enabled\n --> src/lib.rs:3:1\n")
    part = scripted(MemoryTree(files), {"--all-features": [OK], "cargo build": [refuses]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.warnings == [
        "It builds only with a feature that people choose. This worked: cargo build --all-features"
    ]


def test_features_that_exclude_each_other_say_nothing(scripted: Callable[..., Report]) -> None:
    files = {"Cargo.toml": '[package]\nname = "a"\n[features]\nadd = []\n', "src/lib.rs": ""}
    answers = {
        "--all-features": [(101, "error: other\n --> src/lib.rs:9:1\n")],
        "cargo build": [(101, "error: select a feature\n --> src/lib.rs:3:1\n")],
    }
    part = scripted(MemoryTree(files), answers).parts[0]

    assert part.causes[0].headline == "src/lib.rs:3 does not compile: select a feature"


def test_wrong_types_do_not_decide(scripted: Callable[..., Report]) -> None:
    files = {
        "package.json": '{"scripts": {"start": "tsx a.ts"}, "devDependencies": {"typescript": "5",'
        ' "tsx": "4"}}',
        "tsconfig.json": "{}",
        "a.ts": "",
    }
    wrong = (2, "a.ts(3,1): error TS2304: Cannot find name 'Headers'.\n")
    part = scripted(MemoryTree(files), {"tsc": [wrong], "npm start": [(-1, "ready")]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.warnings[0].startswith("npx tsc --noEmit ends with an error: a.ts(3,1)")


def test_the_browsers_of_playwright_are_added(scripted: Callable[..., Report]) -> None:
    files = {"requirements.txt": "pytest\nplaywright\n", "test_a.py": "def test_a(): pass\n"}
    absent = (
        1,
        "Executable doesn't exist at /h/ms-playwright/webkit-1/x\n=== 1 failed in 1s ===\n",
    )
    part = scripted(MemoryTree(files), {"pytest": [absent, PASSED]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert "python -m playwright install-deps webkit" in ScriptedRoom.rooms[0].commands
    assert "python -m playwright install webkit" in ScriptedRoom.rooms[0].commands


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


# --- packages that nobody declared -----------------------------------------------------

LOOSE = {"main.py": "import numpy\nimport yaml\n"}
UNDECLARED = (
    1,
    "ModuleNotFoundError: No module named 'numpy'\nModuleNotFoundError: No module named 'yaml'\n",
)


def test_undeclared_packages_are_one_problem(scripted: Callable[..., Report]) -> None:
    answers = {
        "pip freeze": [(0, "numpy==2.4.0\nPyYAML==6.0.3\nsix==1.17.0\n")],
        '"import numpy" "import yaml"': [UNDECLARED, OK],
    }

    part = scripted(MemoryTree(LOOSE), answers).parts[0]

    assert part.verdict is Verdict.BROKEN and part.verified
    assert [cause.headline for cause in part.causes] == [
        "Nothing says which packages the project needs: numpy and PyYAML."
    ]
    assert part.causes[0].details == (
        "main.py imports them.",
        "It worked with numpy 2.4.0 and PyYAML 6.0.3.",
    )
    assert "pip install numpy PyYAML" in ScriptedRoom.rooms[0].commands


def test_a_name_that_pypi_does_not_have_is_no_package(scripted: Callable[..., Report]) -> None:
    files = {"main.py": "import numpy\nimport frobnicate\n"}
    first = (
        1,
        "ModuleNotFoundError: No module named 'numpy'\n"
        "ModuleNotFoundError: No module named 'frobnicate'\n",
    )
    nothing = "ERROR: No matching distribution found for frobnicate (from versions: none)\n"
    answers = {
        "pip install numpy frobnicate": [(1, nothing)],
        "pip install frobnicate": [(1, nothing)],
        '"import frobnicate" "import numpy"': [first],
    }

    part = scripted(MemoryTree(files), answers).parts[0]

    assert part.verdict is Verdict.BROKEN and not part.verified
    assert [cause.headline for cause in part.causes] == [
        "main.py:1 imports numpy, but the project does not declare it.",
        "main.py:2 imports frobnicate, which is neither in the project nor on PyPI.",
    ]


# --- notebooks and programs ------------------------------------------------------------

STOPS = (
    1,
    "nbclient.exceptions.CellExecutionError: An error occurred while executing the following "
    "cell:\n------------------\nprices['total']\n------------------\n\n\n"
    "KeyError                                  Traceback (most recent call last)\n"
    "Cell In[1], line 1\n----> 1 prices['total']\n\nKeyError: 'total'\n",
)


def test_one_broken_notebook_does_not_stop_the_others(scripted: Callable[..., Report]) -> None:
    files = {f"{name}.ipynb": notebook("prices = {}") for name in "abc"}
    watch = Recorder()

    part = scripted(MemoryTree(files), {" b.ipynb": [STOPS]}, watch).parts[0]

    assert part.verdict is Verdict.BROKEN
    assert part.headline == "A fresh clone cannot run 1 of its 3 notebooks."
    assert [cause.headline for cause in part.causes] == [
        "b.ipynb cell [1] stops with KeyError: 'total'"
    ]
    assert [status for name, status in watch.steps if name == "notebook"] == ["ok", "failed", "ok"]


def test_notebooks_that_run_to_the_end_work(scripted: Callable[..., Report]) -> None:
    files = {"requirements.txt": "numpy\n", "a.ipynb": notebook("import numpy")}

    part = scripted(MemoryTree(files), {}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.headline == "A fresh clone installs and runs its notebook."


def test_a_notebook_that_cannot_end_here_is_no_problem(scripted: Callable[..., Report]) -> None:
    files = {"a.ipynb": notebook("train()"), "b.ipynb": notebook("input()")}
    asks = "StdinNotImplementedError: raw_input was called, but this frontend does not support\n"

    part = scripted(MemoryTree(files), {" a.ipynb": [(-1, "")], " b.ipynb": [(1, asks)]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.notes == [
        "a.ipynb was still running after 300 seconds, so its last cells were not checked. "
        "Allow more time with --timeout.",
        "b.ipynb asks for typed input, so the cells after it were not checked.",
    ]


GO = {"go.mod": "module example.com/a\n\ngo 1.24\n", "main.go": "package main\nfunc main() {}\n"}


def test_a_program_that_only_starts_works(scripted: Callable[..., Report]) -> None:
    part = scripted(MemoryTree(GO), {}).parts[0]

    assert part.headline == "A fresh clone builds and starts. It has no tests."


@pytest.mark.parametrize(
    ("says", "headline"),
    [
        ("[INFO] Tests are skipped.\n", "A fresh clone builds. Its settings skip the tests."),
        ("[INFO] No tests to run.\n", "A fresh clone builds. Its tests were not run."),
        (
            "[INFO] No tests to run.\n[WARNING] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0\n",
            "A fresh clone builds. 1 of 3 tests fails, and its own command accepts that.",
        ),
        (
            "[INFO] No tests to run.\n[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0\n",
            "A fresh clone builds and passes its tests.",
        ),
    ],
)
def test_maven_without_tests(scripted: Callable[..., Report], says: str, headline: str) -> None:
    files = {"pom.xml": "<project/>", "src/test/java/ATest.java": "class ATest {}"}

    part = scripted(MemoryTree(files), {"mvn": [(0, says)] * 4}).parts[0]

    assert (part.verdict, part.headline) == (Verdict.WORKS, headline)


def test_one_module_without_tests_does_not_hide_the_failures_of_another(
    scripted: Callable[..., Report],
) -> None:
    files = {"pom.xml": "<project/>", "src/test/java/ATest.java": "class ATest {}"}
    says = (
        "[INFO] Tests are skipped.\n[INFO] No tests to run.\n"
        "[ERROR] Tests run: 1402, Failures: 3, Errors: 45, Skipped: 0\n[INFO] BUILD FAILURE\n"
    )

    part = scripted(MemoryTree(files), {"mvn": [(0, "")] + [(1, says)] * 4}).parts[0]

    assert part.verdict is Verdict.BROKEN
    assert part.headline == "A fresh clone builds, but 48 of 1,402 tests fail."


def test_a_module_that_cannot_be_built_is_not_a_module_without_tests(
    scripted: Callable[..., Report],
) -> None:
    files = {"pom.xml": "<project/>", "src/test/java/ATest.java": "class ATest {}"}
    says = "[INFO] No tests to run.\n[INFO] BUILD FAILURE\n"

    part = scripted(MemoryTree(files), {"mvn": [(0, "")] + [(1, says)] * 4}).parts[0]

    assert part.verdict is Verdict.UNKNOWN


def test_cargo_without_tests(scripted: Callable[..., Report]) -> None:
    files = {
        "Cargo.toml": "[package]\nname = 'a'\n",
        "src/main.rs": "fn main() {}\n",
        "src/a.rs": "// #[test]\n",
    }
    says = "    Finished `test` profile [unoptimized + debuginfo] target(s) in 0.13s\n"

    part = scripted(MemoryTree(files), {"cargo test": [(0, says)]}).parts[0]

    assert part.no_tests
    assert "passes its tests" not in part.headline


def test_a_program_that_waits_for_a_download_gets_as_far_as_it_can(
    scripted: Callable[..., Report],
) -> None:
    files = {
        "requirements.txt": "torch\n",
        "train.py": "import torch\nopen('data/set.csv')\n",
        "README.md": "Download data/set.csv from https://example.com, then run: python train.py\n",
    }
    says = (
        'Traceback (most recent call last):\n  File "/home/dev/app/train.py", line 2, in <module>\n'
        "FileNotFoundError: [Errno 2] No such file or directory: 'data/set.csv'\n"
    )

    part = scripted(MemoryTree(files), {"python train.py": [(1, says)] * 3}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.headline == (
        "A fresh clone installs, and everything it imports is there. "
        "It has no tests, and it was not started."
    )
    assert "train.py:2 needs data/set.csv, which README.md tells people to get first." in part.notes


def test_tests_that_start_only_as_a_module(scripted: Callable[..., Report]) -> None:
    files = {
        "requirements.txt": "pytest\n",
        "scripts/check.py": "",
        "tests/test_check.py": "from scripts.check import a\n\n\ndef test_a():\n    pass\n",
    }
    fails = (2, "E   ModuleNotFoundError: No module named 'scripts'\n=== 1 error in 0.12s ===\n")

    part = scripted(MemoryTree(files), {"python -m pytest": [PASSED], "pytest": [fails]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.warnings == ["pytest cannot start the tests. This can: python -m pytest"]


def test_a_guess_is_no_proof_when_the_project_knows_a_better_way(
    scripted: Callable[..., Report],
) -> None:
    files = {
        **PY,
        ".github/workflows/ci.yml": "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
        "    steps:\n      - uses: actions/checkout@v4\n      - run: make everything\n"
        "      - run: python -m pytest -x\n",
    }
    fails = (1, "E   assert 1 == 2\n==== 3 failed, 1 passed in 0.10s ====\n")

    part = scripted(
        MemoryTree(files), {"make everything": [(2, "strange\n")] * 3, "pytest": [fails] * 5}
    ).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert "the steps in ci.yml, job test could not be followed here" in part.headline


def test_a_strange_end_of_a_program_is_only_a_warning(scripted: Callable[..., Report]) -> None:
    ends = (1, "panic: the moon is not full\n")

    part = scripted(MemoryTree(GO), {"go run": [ends]}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.warnings == ["go run . ends with an error: panic: the moon is not full"]
    assert part.headline == "A fresh clone builds. It has no tests."


def test_a_program_that_ends_for_a_known_reason_is_broken(
    scripted: Callable[..., Report], tmp_path: Path
) -> None:
    files = {**GO, "main.go": 'package main\nfunc main() { os.Open("words.txt") }\n'}
    root = make_repo(tmp_path / "app", {**files, ".gitignore": "words.txt\n"}, {"words.txt": "a\n"})
    ends = (1, "panic: open words.txt: no such file or directory\n")

    part = scripted(FolderTree(root), {"go run": [ends, OK]}).parts[0]

    assert part.verdict is Verdict.BROKEN and part.verified
    assert [cause.id for cause in part.causes] == ["not-committed"]


def test_a_new_room_keeps_only_the_better_explanation(scripted: Callable[..., Report]) -> None:
    files = {**PY, "requirements.txt": "torch==1.9.0\npytest\n"}
    refused = (
        1,
        "ERROR: Could not find a version that satisfies the requirement torch==1.9.0 "
        "(from versions: 2.2.0, 2.2.1, 2.3.0)\nERROR: No matching distribution found\n",
    )
    answers = {
        "pip install -r": [refused, OK],
        "pypi.org": [(0, "6 7 8 9\n")],
        "pytest": [PASSED],
    }

    part = scripted(MemoryTree(files), answers).parts[0]

    assert [cause.headline for cause in part.causes] == [
        "requirements.txt:1 asks for torch 1.9.0, which exists only for Python 3.9 and older."
    ]
    assert part.causes[0].fix == ("echo 3.9 > .python-version",)
    assert part.verified
    assert [room.image.split("python")[1][:4] for room in ScriptedRoom.rooms] == ["3.12", "3.9-"]


def test_what_the_files_prove_is_no_guess(scripted: Callable[..., Report], tmp_path: Path) -> None:
    workflow = (
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
        "    steps:\n      - uses: actions/checkout@v4\n      - run: make everything\n"
        "      - run: python -m pytest -x\n"
    )
    files = {**PY, ".gitignore": "helper.py\n", ".github/workflows/ci.yml": workflow}
    root = make_repo(tmp_path / "app", files, {"helper.py": "X = 1"})
    fails = (1, MISSING[1] + "==== 3 failed, 1 passed in 0.10s ====\n")

    part = scripted(
        FolderTree(root), {"make everything": [(2, "strange\n")] * 3, "pytest": [fails] * 6}
    ).parts[0]

    assert part.verdict is Verdict.BROKEN
    assert [cause.id for cause in part.causes] == ["not-committed"]


def test_a_version_that_nobody_published_is_not_blamed_on_python(
    scripted: Callable[..., Report],
) -> None:
    files = {
        **PY,
        "requirements.txt": "diffusers==0.36.0.dev0\npytest\n",
        ".python-version": "3.10",
    }
    first = (
        "ERROR: Package 'diffusers==0.36.0.dev0' requires a different Python: "
        "3.10.19 not in '>=3.11'"
    )
    second = (
        "ERROR: Could not find a version that satisfies the requirement diffusers==0.36.0.dev0 "
        "(from versions: 0.35.1, 0.36.0)\nERROR: No matching distribution found\n"
    )

    answers = {"pip install -r": [(1, first + "\n"), (1, second)]}
    part = scripted(MemoryTree(files), answers).parts[0]

    assert [cause.id for cause in part.causes] == ["no-such-version"]


def test_the_readme_at_the_top_names_the_python_of_a_folder() -> None:
    files = {
        "README.md": "- Python 3.9.18\n",
        "tracking/requirements.txt": "numpy\n",
        "tracking/main.py": "import numpy\n",
    }

    part = make_plan(MemoryTree(files), "tracking", Options()).parts[0]

    assert part.runtime == "Python 3.9"


def test_a_repair_is_made_again_in_a_new_room(scripted: Callable[..., Report]) -> None:
    files = {
        "pom.xml": "<project><properties><java.version>17</java.version></properties></project>",
        "mvnw": "#!/bin/sh\n",
        ".mvn/wrapper/maven-wrapper.properties": "",
        "src/test/java/ATest.java": "class ATest {}\n",
    }
    refused = (126, "sh: 1: ./mvnw: Permission denied\n")
    older = (1, "error: invalid target release: 25\n")

    part = scripted(MemoryTree(files), {"./mvnw": [refused, older, refused, PASSED]}).parts[0]

    assert part.verdict is Verdict.BROKEN and part.verified
    assert [cause.id for cause in part.causes] == ["runtime-version", "not-executable"]
    assert [sum("chmod" in text for text in room.commands) for room in ScriptedRoom.rooms] == [1, 1]


def test_a_program_that_fails_does_not_ask_for_input(scripted: Callable[..., Report]) -> None:
    files = {"main.py": "print(input())\n"}
    broken = (1, "Error: the wheel does not turn\n")

    part = scripted(MemoryTree(files), {"python main.py": [broken]}).parts[0]

    assert part.failed is not None and part.failed.note == ""


def test_a_package_that_cannot_be_loaded_does_not_work(scripted: Callable[..., Report]) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "app"\n[project.scripts]\napp = "app:main"\n'
        '[build-system]\nrequires = ["hatchling"]\n',
        "app/__init__.py": "def main(): ...\n",
    }
    broken = (1, "Traceback (most recent call last):\nImportError: the wheel does not turn\n")
    ends = (2, "Error: no such option\n")

    assert scripted(MemoryTree(files), {"app --help": [ends]}).verdict is Verdict.WORKS
    assert scripted(MemoryTree(files), {"app --help": [broken]}).verdict is Verdict.UNKNOWN


def test_changes_that_are_not_committed_are_mentioned(
    scripted: Callable[..., Report], tmp_path: Path
) -> None:
    root = make_repo(tmp_path / "app", PY, {"app.py": "import helper  # new\n"})

    report = scripted(FolderTree(root), {"pytest": [PASSED]})

    assert report.notes == [
        "1 file has changes that are not committed. They were checked as they are now."
    ]


def test_when_most_tests_fail_something_around_them_is_missing(
    scripted: Callable[..., Report],
) -> None:
    most = (1, "E   assert 1 == 2\n==== 3 failed, 1 passed in 0.10s ====\n")
    some = (1, "E   assert 1 == 2\n==== 1 failed, 3 passed in 0.10s ====\n")

    part = scripted(MemoryTree(PY), {"pytest": [most] * 4}).parts[0]
    assert part.verdict is Verdict.UNKNOWN
    assert part.headline == "3 of 4 tests fail, and the reason is not clear."

    assert scripted(MemoryTree(PY), {"pytest": [some] * 4}).parts[0].verdict is Verdict.BROKEN


def test_a_test_file_that_cannot_be_loaded_is_not_one_test(
    scripted: Callable[..., Report],
) -> None:
    stopped = (
        2,
        "ERROR tests/test_a.py - RuntimeError: no\n"
        "!!!!!!!! Interrupted: 1 error during collection !!!!!!!!\n"
        "==== 1 error in 0.28s ====\n",
    )

    part = scripted(MemoryTree(PY), {"pytest": [stopped] * 4}).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.headline == (
        "1 test file could not be loaded, so no test ran, and the reason is not clear."
    )


def test_an_add_on_for_comfyui_is_used_without_building_it(
    scripted: Callable[..., Report],
) -> None:
    files = {
        "__init__.py": "NODE_CLASS_MAPPINGS = {}\n",
        "package.json": '{"scripts": {"build": "tsc"}}',
        "src/a.ts": "",
    }
    bad = (2, "src/a.ts(1,1): error TS2305: Module has no exported member 'A'.\n")

    parts = scripted(MemoryTree(files), {"run build": [bad] * 4}).parts

    assert [part.verdict for part in parts if part.part.language == "node"] == [Verdict.UNKNOWN]


def test_tests_that_were_not_run_are_not_called_missing(scripted: Callable[..., Report]) -> None:
    files = {"package.json": '{"scripts": {"build": "tsc"}}', "src/a.spec.ts": "", "src/a.ts": ""}

    part = scripted(MemoryTree(files), {}).parts[0]

    assert part.verdict is Verdict.WORKS
    assert part.headline == "A fresh clone builds. Its tests were not run."


def test_tests_in_a_browser_may_fail_because_of_the_room(scripted: Callable[..., Report]) -> None:
    files = {"package.json": '{"scripts": {"test": "vitest"}, "dependencies": {"a": "1"}}'}
    bad = (1, " FAIL  lib (chromium) a.spec.ts > plays\nTests  7 failed | 219 passed (226)\n")

    part = scripted(MemoryTree(files), {"npm test": [bad] * 4}).parts[0]

    assert part.verdict is Verdict.UNKNOWN
    assert part.headline == "7 of 226 tests fail, and the reason is not clear."
