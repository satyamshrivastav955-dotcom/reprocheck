"""The smaller commands, projects with only a Dockerfile, and two builds."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from worksthere.trial import dockerfile, extras, twice
from worksthere.trial.command import Refusal
from worksthere.trial.planner import Options, make_plan
from worksthere.trial.rooms import Engine, Outcome, RoomError
from worksthere.trial.runner import Settings, Verdict, Watch
from worksthere.trial.store import save

from .trial_projects import MemoryTree, plan_part

DOCKER = Engine("docker", "Docker", 8 * 1024**3)


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("WORKSTHERE_HOME", str(tmp_path / "state"))
    return tmp_path / "state"


def test_clean_deletes_what_was_stored_and_nothing_else(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(extras, "find_engine", lambda: None)
    save("project", {}, "log")
    (home / "mine.txt").write_text("keep", encoding="utf-8")

    assert extras.clean([]) == 0
    assert "stored results" in capsys.readouterr().out
    assert [path.name for path in home.iterdir()] == ["mine.txt"]
    assert extras.clean([]) == 0
    assert "nothing to delete" in capsys.readouterr().out


def test_clean_removes_only_its_own_containers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **_: object) -> Outcome:
        calls.append(command)
        return Outcome(0, 0.1, "")

    monkeypatch.setattr(extras, "find_engine", lambda: DOCKER)
    monkeypatch.setattr(extras, "leftovers", lambda engine: ["worksthere-abc"])
    monkeypatch.setattr(extras, "run_program", run)

    assert extras.clean([]) == 0
    assert calls == [
        ["docker", "rm", "--force", "--volumes", "worksthere-abc"],
        ["docker", "volume", "rm", "worksthere-cache"],
    ]
    assert "Deleted 1 container that was left behind" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("engine", "says"),
    [
        (DOCKER, ["8.0 GB of memory", "Ready."]),
        (None, ["neither Docker nor Podman is installed", "--local", "docs.docker.com"]),
        (RoomError("Docker is not running.", "Start Docker."), ["not running", "Start Docker."]),
        (Engine("docker", "Docker", linux=False), ["Windows containers"]),
    ],
)
def test_the_doctor_says_what_to_do(
    engine: Engine | RoomError | None,
    says: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def find() -> Engine | None:
        if isinstance(engine, RoomError):
            raise engine
        return engine

    monkeypatch.setattr(extras, "find_engine", find)
    monkeypatch.setattr(
        extras, "_version", lambda name, arguments: "1.2" if name != "php" else None
    )

    assert extras.doctor([]) == 0
    shown = " ".join(capsys.readouterr().out.split())
    assert all(text in shown for text in says)
    assert "python 1.2" in shown and "php" not in shown


def test_the_log_of_a_target_is_shown(capsys: pytest.CaptureFixture[str]) -> None:
    save("github.com/user/repo", {}, "everything\n")

    assert extras.log(["github.com/user/repo"]) == 0
    assert capsys.readouterr().out == "everything\n"
    with pytest.raises(Refusal, match="has not been checked"):
        extras.log(["github.com/user/other"])
    with pytest.raises(Refusal, match="no option --all"):
        extras.log(["--all"])


# --- only a Dockerfile -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("outcome", "verdict", "says"),
    [
        (Outcome(0, 1.0, "done"), Verdict.WORKS, "The Dockerfile builds from a fresh copy."),
        (
            Outcome(
                1,
                1.0,
                "#5 ERROR: failed to calculate checksum of ref qsj8k::x1zz: "
                '"/start.sh": not found\n',
            ),
            Verdict.BROKEN,
            "Works here, fails for everyone else.",
        ),
        (
            Outcome(1, 1.0, "Temporary failure resolving 'deb.debian.org'\n"),
            Verdict.UNKNOWN,
            "download",
        ),
    ],
)
def test_a_project_with_only_a_dockerfile(
    outcome: Outcome, verdict: Verdict, says: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = MemoryTree(
        {"Dockerfile": "FROM alpine\nCOPY start.sh /\n", ".gitignore": "start.sh\n"},
        left_out=("start.sh",),
    )
    part = make_plan(tree, ".", Options()).parts[0]
    sent: list[str] = []

    def run(command: list[str], **options: object) -> Outcome:
        if command[1] != "build":
            return Outcome(0, 0.1, "")
        stream = io.BytesIO()
        options["feed"](stream)  # type: ignore[operator]
        stream.seek(0)
        with tarfile.open(fileobj=stream) as archive:
            sent.extend(archive.getnames())
        return outcome

    monkeypatch.setattr(dockerfile, "run_program", run)
    report = dockerfile.check_dockerfile(tree, part, Settings(DOCKER, Options()), Watch())

    assert report.verdict is verdict
    assert says in report.headline
    assert [cause.subject for cause in report.causes] == (
        ["start.sh"] if verdict is Verdict.BROKEN else []
    )
    # The image is built from what git has, without the forgotten file.
    assert sorted(sent) == [".gitignore", "Dockerfile"]


def test_a_dockerfile_needs_docker() -> None:
    tree = MemoryTree({"Dockerfile": "FROM alpine\n"})
    part = make_plan(tree, ".", Options()).parts[0]
    podman = Settings(Engine("podman", "Podman"), Options())

    report = dockerfile.check_dockerfile(tree, part, podman, Watch())

    assert report.verdict is Verdict.UNKNOWN
    assert "needs Docker" in report.headline


# --- two builds ------------------------------------------------------------------------


def test_files_of_two_builds_are_compared() -> None:
    first = {"dist/a.js": "1", "dist/b.js": "2", "dist/old.js": "3"}
    second = {"dist/a.js": "1", "dist/b.js": "x", "dist/new.js": "3"}

    assert twice.differences(first, first) == []
    assert twice.differences(first, second) == ["dist/b.js", "dist/new.js", "dist/old.js"]


@pytest.mark.parametrize(
    ("files", "command"),
    [
        ({"pyproject.toml": '[project]\nname = "a"\nversion = "1"\n', "a.py": ""}, "uv build"),
        ({"go.mod": "module a\n", "main.go": "package main\n"}, "go build -o dist/"),
        ({"pom.xml": "<project/>", "src/main/java/A.java": ""}, "mvn -B -q package"),
    ],
)
def test_two_builds_need_something_to_compare(files: dict[str, str], command: str) -> None:
    part = twice.with_packaging(plan_part(MemoryTree(files)))
    added = [step for step in part.steps if step.source == "--twice"]

    assert len(added) == 1 and command in added[0].command
    # A project that is no package is still a project.
    assert added[0].advisory
