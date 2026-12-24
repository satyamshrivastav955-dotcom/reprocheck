"""Docker or Podman, and local runs that need neither."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from worksthere import cli
from worksthere.application.contracts import freeze_plan, launch_environment_for
from worksthere.terminal.render import render_plan
from worksthere.verification import docker_identity, engine
from worksthere.verification import executor as executor_module
from worksthere.verification.executor import (
    SubprocessExecutor,
    _is_podman_startup_error,
    sanitize_environment,
)
from worksthere.verification.workspace import retry_after_making_writable

IMAGE_ID = "a" * 64
PROFILE = ("--profile", "generic")


def install(monkeypatch, *names):
    """Pretend that exactly these container engines are installed."""

    real = shutil.which

    def which(name, *args, **kwargs):
        if name in engine.ENGINES:
            return name if name in names else None
        return real(name, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", which)


@pytest.fixture
def project(tmp_path):
    """A project whose own command records what a local run can see."""

    root = tmp_path / "project"
    root.mkdir()
    (root / "look.py").write_text(
        "import json, os, pathlib, sys\n"
        "home = pathlib.Path.home()\n"
        "print(json.dumps({'home': home.name, 'entries': sorted(p.name for p in home.iterdir()),\n"
        "                  'names': sorted(os.environ), 'prefix': sys.prefix}))\n"
        "(home / 'left-behind').write_text('x')\n",
        encoding="utf-8",
    )
    (root / "worksthere.toml").write_text(
        '[generic]\n[[generic.commands]]\nargv = ["python", "look.py"]\n', encoding="utf-8"
    )
    return root


def local_report(root, capsys):
    code = cli.main(["verify", str(root), *PROFILE, "--local", "--approve", "--format", "json"])
    return code, json.loads(capsys.readouterr().out)


# --- choosing an engine ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("installed", "chosen"),
    [(("docker", "podman"), "docker"), (("podman",), "podman"), ((), None)],
)
def test_docker_is_used_first_then_podman(monkeypatch, installed, chosen):
    install(monkeypatch, *installed)
    assert engine.container_engine() == chosen


@pytest.mark.parametrize(
    ("reference", "podman"),
    [
        ("node:22-slim", "docker.io/library/node:22-slim"),
        ("rust:1-bookworm", "docker.io/library/rust:1-bookworm"),
        ("someone/tool:1", "docker.io/someone/tool:1"),
        ("ghcr.io/astral-sh/uv:python3.12-bookworm-slim",) * 2,
        ("localhost/mine", "localhost/mine"),
        ("registry:5000/mine", "registry:5000/mine"),
        ("sha256:" + IMAGE_ID, IMAGE_ID),
    ],
)
def test_images_are_spelled_the_way_each_engine_needs(reference, podman):
    assert engine.engine_image("docker", reference) == reference
    assert engine.engine_image("podman", reference) == podman
    assert engine.engine_image("C:/Program Files/RedHat/Podman/podman.exe", reference) == podman


@pytest.mark.parametrize(
    ("name", "printed"), [("docker", "sha256:" + IMAGE_ID), ("podman", IMAGE_ID)]
)
def test_both_engines_report_the_same_image_identity(monkeypatch, name, printed):
    install(monkeypatch, name)
    seen = []

    def run(argv, **kwargs):
        seen.append(argv)
        value = {"id": printed, "os": "linux", "architecture": "amd64"}
        return subprocess.CompletedProcess(argv, 0, json.dumps(value).encode(), b"")

    monkeypatch.setattr(docker_identity.subprocess, "run", run)
    found = docker_identity.inspect_image("node:22-slim")
    assert found == {"id": "sha256:" + IMAGE_ID, "os": "linux", "architecture": "amd64"}
    assert seen[0][0] == name
    assert seen[0][-1] == engine.engine_image(name, "node:22-slim")


def test_podman_runs_with_the_same_limits_and_its_own_spelling(monkeypatch, project):
    monkeypatch.setattr(executor_module, "container_user", lambda engine: None)

    def argv(name):
        install(monkeypatch, name)
        executor = SubprocessExecutor(backend="docker")
        with freeze_plan(project, "generic") as frozen:
            return executor._docker_argv(
                frozen.plan.commands[0],
                workspace=project,
                environment={},
                image="node:22-slim",
            )

    docker, podman = argv("docker"), argv("podman")
    assert (docker[0], podman[0]) == ("docker", "podman")
    assert "docker.io/library/node:22-slim" in podman and "node:22-slim" in docker
    # Podman's is Docker's, plus the SELinux setting, minus nothing.
    assert set(docker[1:]) - set(podman) == {"node:22-slim"}
    assert set(podman[1:]) - set(docker) == {
        "docker.io/library/node:22-slim",
        "--security-opt=label=disable",
    }


@pytest.mark.skipif(sys.platform != "linux", reason="other systems translate file owners")
@pytest.mark.parametrize(
    ("name", "printed", "code", "translated"),
    [
        ("docker", "Ubuntu 24.04 LTS [name=apparmor name=seccomp,profile=builtin]", 0, False),
        ("docker", "Ubuntu 24.04 LTS [name=seccomp,profile=builtin name=rootless]", 0, True),
        ("docker", "Docker Desktop [name=seccomp,profile=unconfined]", 0, True),
        ("docker", "", 1, True),
        ("podman", "unused", 0, True),
    ],
)
def test_a_container_may_open_the_workspace(monkeypatch, name, printed, code, translated):
    engine.container_user.cache_clear()
    monkeypatch.setattr(os, "getuid", lambda: 1001)
    monkeypatch.setattr(os, "getgid", lambda: 118)
    monkeypatch.setattr(
        engine.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, code, printed, ""),
    )
    assert engine.container_user(name) == (None if translated else "1001:118")
    engine.container_user.cache_clear()


def test_a_container_with_a_user_gets_a_home_it_may_write_to(monkeypatch, project):
    monkeypatch.setattr(executor_module, "container_user", lambda engine: "1001:118")
    install(monkeypatch, "docker")
    with freeze_plan(project, "generic") as frozen:
        argv = SubprocessExecutor(backend="docker")._docker_argv(
            frozen.plan.commands[0], workspace=project, environment={}, image="node:22-slim"
        )
    assert argv[argv.index("--user") + 1] == "1001:118"
    assert "HOME=/workspace/.worksthere-cache/home" in argv


@pytest.mark.parametrize(
    ("code", "stderr", "expected"),
    [
        (125, "Error: short-name resolution failed", True),
        (127, "Error: crun: executable file `nope` not found in $PATH", True),
        (126, "Error: OCI runtime error: permission denied", True),
        (127, "Error: something the project printed", False),
        (1, "Error: crun is mentioned by a failing test", False),
        (125, "exit 125 without Podman's own message", False),
        (0, "Error: harmless", False),
    ],
)
def test_podman_failures_are_not_blamed_on_the_project(code, stderr, expected):
    assert _is_podman_startup_error(stderr, code) is expected


def test_pull_uses_the_installed_engine_on_this_computer(monkeypatch):
    install(monkeypatch, "podman")
    monkeypatch.setenv("DOCKER_HOST", "tcp://elsewhere:2375")
    monkeypatch.setenv("CONTAINER_HOST", "ssh://elsewhere")
    seen = {}

    def run(argv, **kwargs):
        seen.update(argv=argv, env=kwargs["env"])
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(engine.subprocess, "run", run)
    assert engine.pull_image("podman", "node:22-slim") == 0
    assert seen["argv"] == ["podman", "pull", "docker.io/library/node:22-slim"]
    assert not {"DOCKER_HOST", "CONTAINER_HOST"} & set(seen["env"])


def test_without_an_engine_the_plan_offers_what_works_now(monkeypatch, project, capsys):
    install(monkeypatch)
    assert cli.main(["plan", str(project), *PROFILE]) == 0
    text = capsys.readouterr().out
    assert "Docker and Podman are not installed" in text
    # The suggestion has to work when pasted, so it repeats the chosen profile.
    assert "--profile generic --local" in " ".join(text.split())
    assert "docker pull" not in text and "--approve-plan" not in text
    assert cli.main(["pull", str(project), *PROFILE]) == 2
    assert "neither docker nor podman was found" in capsys.readouterr().err


def test_a_missing_engine_never_turns_into_a_local_run(monkeypatch, project, capsys):
    install(monkeypatch)
    code = cli.main(["verify", str(project), *PROFILE, "--approve", "--format", "json"])
    report = json.loads(capsys.readouterr().out)
    assert code != 0
    assert report["summary"]["verification_status"] == "blocked"
    assert report["summary"]["execution_started"] is False


def test_the_plan_names_podman_when_that_is_what_runs(monkeypatch, project):
    install(monkeypatch, "podman")
    monkeypatch.setattr(docker_identity, "inspect_image", lambda reference: None)
    with freeze_plan(project, "generic") as frozen:
        text = render_plan(frozen.plan, width=200)
    assert "podman pull " in text and "docker pull" not in text


# --- --local ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["verify", "experiment", "plan", "run"])
def test_local_is_the_host_backend_with_consent(command):
    parsed = cli._argument_parser().parse_args([command, ".", "--local"])
    assert (parsed.backend, parsed.allow_host_exec) == ("host", True)
    plain = cli._argument_parser().parse_args([command, "."])
    assert plain.backend == "docker"
    assert getattr(plain, "allow_host_exec", False) is False


def test_local_and_a_named_backend_contradict_each_other(project, capsys):
    assert cli.main(["plan", str(project), *PROFILE, "--local", "--backend", "docker"]) == 2
    assert cli.main(["plan", str(project), *PROFILE, "--backend", "docker", "--local"]) == 2
    assert "not allowed with" in capsys.readouterr().err


def test_local_still_needs_approval(project, capsys):
    code = cli.main(["verify", str(project), *PROFILE, "--local", "--format", "json"])
    report = json.loads(capsys.readouterr().out)
    assert code == 1
    assert report["summary"]["execution_started"] is False


def test_a_local_run_has_an_empty_home_that_is_removed(monkeypatch, project, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "must-not-be-seen")
    monkeypatch.setenv("NPM_CONFIG_USERCONFIG", "must-not-be-seen")
    code, report = local_report(project, capsys)
    assert report["summary"]["verification_status"] == "pass", report["verification_runs"]
    assert code == 0
    seen = json.loads(report["verification_runs"][0]["commands"][0]["stdout"])
    # Evidence hides full paths, so the script reports only the folder's name.
    assert seen["home"].startswith("worksthere-home-")
    assert seen["entries"] in ([], ["AppData"])
    assert not {"GITHUB_TOKEN", "NPM_CONFIG_USERCONFIG"} & set(seen["names"])
    assert not (Path(tempfile.gettempdir()) / seen["home"]).exists()
    assert engine.LOCAL_LIMITATION in report["summary"]["verification_limitations"]


def test_the_approval_command_works_from_any_folder(project, capsys):
    cli.main(["verify", str(project), *PROFILE, "--local"])
    shown = "".join(capsys.readouterr().err.split())
    command = shown[shown.index("Approveworksthere") :]
    assert project.name in command
    assert "--profilegeneric--local--approve-plan" in command


def test_the_reviewed_local_plan_can_be_approved_by_digest(project, capsys):
    assert cli.main(["plan", str(project), *PROFILE, "--local", "--format", "json"]) == 0
    digest = json.loads(capsys.readouterr().out)["digest"]
    # The random home must not make the reviewed plan look different from the run.
    assert cli.main(["verify", str(project), *PROFILE, "--local", "--approve-plan", digest]) == 0


def test_the_result_says_what_a_local_run_cannot_show(project, capsys):
    assert cli.main(["verify", str(project), *PROFILE, "--local", "--approve"]) == 0
    assert "cannot catch" in " ".join(capsys.readouterr().out.split())


def test_the_projects_own_tools_and_active_environment_leave_the_path(monkeypatch, tmp_path):
    project, active, base = tmp_path / "project", tmp_path / "venv", tmp_path / "conda"
    (base / "condabin").mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(active))
    monkeypatch.setenv("CONDA_PREFIX", str(base))
    kept = [str(tmp_path / "tools"), str(base / "bin"), str(tmp_path / "project-two")]
    dropped = [
        str(project / "node_modules" / ".bin"),
        str(project),
        str(active / "Scripts"),
        "relative",
        "",
    ]
    path = os.pathsep.join([*dropped, *kept])
    assert engine.clean_path(path, project).split(os.pathsep) == kept
    environment = launch_environment_for(project, "host", {"PATH": path})
    assert environment["PATH"].split(os.pathsep) == kept
    assert launch_environment_for(project, "host", environment) == environment
    assert launch_environment_for(project, "docker", {"PATH": path})["PATH"] == path


def test_an_environment_named_by_conda_is_dropped(monkeypatch, tmp_path):
    named = tmp_path / "conda" / "envs" / "work"
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setenv("CONDA_PREFIX", str(named))
    assert engine.clean_path(str(named / "bin"), tmp_path / "project") == ""


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (("python", "-m", "pip", "install", "-r", "requirements.txt"), True),
        (("pip", "install", "."), True),
        (("python", "-m", "pytest"), False),
        (("uv", "sync"), False),
    ],
)
def test_only_pip_needs_a_throwaway_python(argv, expected):
    assert engine.installs_with_pip([argv]) is expected


def test_pip_installs_go_to_a_throwaway_python(tmp_path):
    launch = sanitize_environment()
    launch["PATH"] = str(Path(sys.executable).parent) + os.pathsep + launch["PATH"]
    with engine.local_home(tmp_path / "project", launch) as home:
        # Tests may run inside a virtual environment, which local_home rightly drops.
        home.environment["PATH"] = launch["PATH"]
        assert home.use_virtualenv(launch) is None
        environment = {**launch, **home.environment}
        python = shutil.which("python", path=environment["PATH"])
        completed = subprocess.run(
            [python, "-c", "import pip, sys; print(sys.prefix)"],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        assert Path(completed.stdout.strip()).resolve() == home.path / "venv"
        assert home.path.is_dir()
    assert not home.path.exists() and home.warnings == []


def test_a_missing_tool_is_named_and_is_not_the_projects_fault(project, capsys):
    (project / "worksthere.toml").write_text(
        '[generic]\n[[generic.commands]]\nargv = ["worksthere-no-such-tool"]\n',
        encoding="utf-8",
    )
    code, report = local_report(project, capsys)
    assert code != 0
    assert report["summary"]["verification_status"] == "infra_error"
    stderr = report["verification_runs"][0]["commands"][0]["stderr"]
    assert "worksthere-no-such-tool was not found on this computer" in stderr
    cli.main(["verify", str(project), *PROFILE, "--local", "--approve"])
    screen = " ".join(capsys.readouterr().out.split())
    assert "worksthere-no-such-tool was not found on this computer" in screen


@pytest.mark.skipif(os.name == "nt", reason="Windows ignores folder permissions here")
def test_read_only_folders_can_be_removed(tmp_path):
    cache = tmp_path / "home" / "go" / "pkg"
    cache.mkdir(parents=True)
    (cache / "module.go").write_text("package x\n", encoding="utf-8")
    (cache / "module.go").chmod(0o444)
    cache.chmod(0o555)
    shutil.rmtree(tmp_path / "home", onexc=retry_after_making_writable)
    assert not (tmp_path / "home").exists()


@pytest.mark.skipif(os.name != "nt", reason="only Windows searches the current directory first")
def test_programs_planted_in_the_current_folder_do_not_run(monkeypatch, tmp_path):
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    system = Path(os.environ["SYSTEMROOT"]) / "System32" / "whoami.exe"
    shutil.copy(system, tmp_path / "docker.exe")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert shutil.which("docker") is not None
    engine.refuse_planted_programs()
    assert shutil.which("docker") is None
    assert engine.container_engine() is None
    # Windows also looks in its own folders, where a computer may have the real Docker.
    try:
        done = subprocess.run(["docker"], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return
    assert os.environ["USERNAME"].lower() not in done.stdout.lower()
