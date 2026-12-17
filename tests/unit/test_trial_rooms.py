"""The clean rooms: what a container may do, and what this computer hands over."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from worksthere.trial import rooms
from worksthere.trial.plan import Part
from worksthere.trial.rooms import (
    ContainerRoom,
    Engine,
    LocalRoom,
    Outcome,
    RoomError,
    find_engine,
    run_program,
)
from worksthere.trial.tree import CONTAINER_USER

from .trial_projects import MemoryTree

DOCKER = Engine("docker", "Docker", memory=8 * 1024**3)
PODMAN = Engine("podman", "Podman")
PERSON = f"{CONTAINER_USER}:{CONTAINER_USER}"
PART = Part(".", "python", "Python 3.12", "pip", "python:3.12", env={"MODE": "test"})


class Recorded(ContainerRoom):
    """A container whose engine only takes notes."""

    answers: list[Outcome]
    calls: list[tuple[str, ...]]

    def _call(self, *arguments: str, **options: Any) -> Outcome:
        self.calls.append(arguments)
        return self.answers.pop(0) if self.answers else Outcome(0, 0.1, "")


def room(*answers: Outcome, engine: Engine = DOCKER, **options: Any) -> Recorded:
    made = Recorded(engine, "python:3.12", "/home/dev/app", **options)
    made.answers, made.calls = list(answers), []
    return made


# --- containers ------------------------------------------------------------------------


def test_a_container_gets_nothing_of_this_computer() -> None:
    made = room()
    made.open()
    start = " ".join(made.calls[0])

    assert "--cap-drop ALL" in start and "--security-opt no-new-privileges" in start
    assert "--privileged" not in start
    assert not any(word in start for word in ("--volume", "--mount", " -v ", "docker.sock"))
    # A hungry test must not stop the engine itself.
    assert f"--memory {8 * 1024**3 * 85 // 100}" in start


def test_only_the_download_cache_is_shared() -> None:
    made = room(cache=True)
    made.open()

    assert [a for a in made.calls[0] if ":" in a and "/" in a] == ["worksthere-cache:/cache"]
    assert made.environment(PART)["PIP_CACHE_DIR"] == "/cache/pip"


def test_two_checks_at_once_do_not_share_the_cache() -> None:
    made = room(Outcome(0, 0.1, "id"), Outcome(0, 0.1, "cache is busy\n"), cache=True)
    made.open()

    assert "PIP_CACHE_DIR" not in made.environment(PART)
    assert made.environment(PART)["MODE"] == "test"


def test_a_container_that_does_not_start_is_removed_again() -> None:
    made = room(Outcome(125, 0.1, "docker: no space left on device"))
    with pytest.raises(RoomError, match="did not start") as error:
        made.open()
    assert "no space left" in error.value.hint
    assert made.calls[-1][:2] == ("rm", "--force")


def test_commands_run_as_an_ordinary_person() -> None:
    made = room()
    made.run("pytest", folder="api", env={"A": "1"}, path=["/home/dev/venv/bin"])
    call = made.calls[0]

    assert call[: call.index("--env")] == (
        "exec", "--user", PERSON, "--workdir", "/home/dev/app/api",
    )  # fmt: skip
    assert "A=1" in call
    assert call[-1] == 'export PATH="/home/dev/venv/bin:/home/dev/.local/bin:$PATH"\npytest'


def test_an_administrator_gets_none_of_the_projects_variables() -> None:
    made = room()
    made.run("apt-get update", env={"SECRET": "1"}, root=True)

    assert made.calls[0][:3] == ("exec", "--user", "0:0")
    assert not any("SECRET" in part for part in made.calls[0])


def test_a_program_that_is_stopped_does_not_live_on_in_the_container() -> None:
    made = room(Outcome(1, 15.0, "", timed_out=True))
    made.run("python app.py", env={}, limit=15)

    assert "kill -9 -1" in made.calls[1][-1]
    assert made.calls[1][:3] == ("exec", "--user", PERSON)


def test_the_memory_of_the_container_is_noticed_once() -> None:
    kills = Outcome(0, 0.1, "oom 2\noom_kill 1\n")
    made = room(Outcome(137, 1.0, ""), kills, Outcome(1, 1.0, ""), kills)

    assert made.run("a", env={}).out_of_memory
    assert not made.run("b", env={}).out_of_memory


def test_settings_that_a_step_leaves_for_the_next_ones() -> None:
    text = "/opt/tool/bin\nnot a folder\n----\nA=1\nLONG<<EOF\nB=2\nEOF\nC=x=y\n"

    assert room(Outcome(0, 0.1, text)).settings_from_steps() == (
        {"A": "1", "C": "x=y"},
        ["/opt/tool/bin"],
    )


def test_podman_needs_the_name_of_the_registry() -> None:
    assert DOCKER.image("python:3.12") == "python:3.12"
    assert PODMAN.image("python:3.12") == "docker.io/library/python:3.12"
    assert PODMAN.image("bitnami/redis") == "docker.io/bitnami/redis"
    assert PODMAN.image("ghcr.io/astral-sh/uv:latest") == "ghcr.io/astral-sh/uv:latest"


# --- finding an engine -----------------------------------------------------------------


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[int, Any]]:
    """Pretend that these programs are installed and answer like this."""

    installed: dict[str, tuple[int, Any]] = {}
    monkeypatch.delenv("WORKSTHERE_ENGINE", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name, **_: name if name in installed else None)

    def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        code, answer = installed[argv[0]]
        return subprocess.CompletedProcess(argv, code, json.dumps(answer).encode(), b"")

    monkeypatch.setattr(subprocess, "run", run)
    return installed


RUNNING = {"ServerVersion": "29.0", "OSType": "linux", "MemTotal": 1000}


def test_no_engine(engines: dict[str, Any]) -> None:
    assert find_engine() is None


def test_docker_comes_first_and_podman_can_be_chosen(
    engines: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    engines["docker"] = (0, RUNNING)
    engines["podman"] = (0, {"host": {"memTotal": 500}})
    first = find_engine()
    monkeypatch.setenv("WORKSTHERE_ENGINE", "podman")
    second = find_engine()

    assert first == Engine("docker", "Docker", 1000)
    assert second == Engine("podman", "Podman", 500)


def test_podman_under_the_name_of_docker(engines: dict[str, Any]) -> None:
    engines["docker"] = (0, {"host": {"memTotal": 500}})
    found = find_engine()
    assert found is not None and found.podman


def test_windows_containers_are_not_linux(engines: dict[str, Any]) -> None:
    engines["docker"] = (0, {**RUNNING, "OSType": "windows"})
    found = find_engine()
    assert found is not None and not found.linux


def test_an_engine_that_is_not_running(engines: dict[str, Any]) -> None:
    engines["docker"] = (1, {})
    with pytest.raises(RoomError, match="Docker is installed but not running") as error:
        find_engine()
    assert "Start Docker Desktop" in error.value.hint


# --- programs and their output ---------------------------------------------------------


def python(code: str, **options: Any) -> Outcome:
    return run_program([sys.executable, "-c", code], **options)


def test_output_as_a_person_would_see_it() -> None:
    seen: list[str] = []
    code = (
        "import sys; print('\\x1b[31mred\\x1b[0m'); "
        "sys.stdout.write('10%\\r50%\\r100%\\n'); sys.stderr.write('last'); sys.exit(3)"
    )
    outcome = python(code, listen=seen.append)

    assert (outcome.code, outcome.ok) == (3, False)
    assert sorted(outcome.output.splitlines()) == ["100%", "last", "red"]
    assert sorted(seen) == ["100%", "last", "red"]


def test_a_program_is_stopped_at_its_limit() -> None:
    outcome = python("import time; print('up', flush=True); time.sleep(60)", limit=3)

    assert outcome.timed_out and not outcome.ok
    assert outcome.seconds < 30


def test_a_very_long_output_keeps_its_start_and_its_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rooms, "_KEPT_START", 50)
    monkeypatch.setattr(rooms, "_KEPT_END", 50)
    lines = python("for i in range(1000): print('line', i)").output.splitlines()

    assert lines[0] == "line 0" and lines[-1] == "line 999"
    assert "[... output left out ...]" in lines and len(lines) < 60


# --- this computer ---------------------------------------------------------------------


def test_a_missing_program_is_named() -> None:
    part = Part(".", "zig", "Zig", "", "", programs=("surely-not-installed",))
    with pytest.raises(RoomError, match="surely-not-installed is not installed") as error:
        LocalRoom(part, "/home/dev/app").open()
    assert "use Docker or Podman" in error.value.hint


def test_a_copy_with_an_empty_home() -> None:
    part = Part(".", "python", "Python", "", "", programs=("python",), env={"HERE": "/home/dev/x"})
    local = LocalRoom(part, "/home/dev/app")
    local.open()
    try:
        assert local.send(MemoryTree({"sub/a.txt": "hello\n"})) == 1
        env = local.environment(part)
        outcome = local.run("python -c \"print(open('a.txt').read())\"", folder="sub", env=env)
        home = local.home

        assert outcome.output.strip() == "hello"
        assert env["HERE"] == str(home) + "/x"
        assert Path(env["TEMP"]).is_relative_to(home)
        # A reader sees the usual names instead of a temporary folder.
        shown = local.run(f"python -c \"print(r'{local.root}')\"", env=env).output.strip()
        assert shown == "/home/dev/app"
    finally:
        local.close()
    assert not home.exists()
