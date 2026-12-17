"""Regression coverage for execution boundaries and the terminal workflow."""

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.unit.test_experiment import _write_fake_uv, _write_fixture
from worksthere.application.contracts import execution_contract, freeze_plan, plan_digest
from worksthere.application.storage import atomic_write, evidence_path
from worksthere.cli import main, scan_repository, verify_repository
from worksthere.comparisons import capture_text_artifacts, compare_artifact_details
from worksthere.fingerprint import fingerprint_repository
from worksthere.models import CommandSpec, Ecosystem, ResultState
from worksthere.receipts import build_receipt, compare_receipts, validate_receipt
from worksthere.terminal.render import render_findings, render_plan, render_summary
from worksthere.terminal.session import _arguments, guided_run, launch_session, split_input
from worksthere.terminal.style import color_enabled, safe_text
from worksthere.verification import (
    AcquisitionPolicy,
    PlannedCommand,
    PlanPhase,
    ProfileError,
    VerificationPlan,
    execute_plan,
    plan_verification,
)
from worksthere.verification.artifacts import ArtifactError, collect_artifacts
from worksthere.verification.executor import _ProcessOutcome


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "repository"
    root.mkdir()
    _write_fixture(root)
    return root


def test_tool_storage_is_excluded_in_v2_and_legacy_receipts_keep_v1(repository):
    before = fingerprint_repository(repository)
    legacy = fingerprint_repository(repository, algorithm="filesystem-v1")
    receipt = build_receipt(repository, content_fingerprint=legacy)
    path = evidence_path(repository, "runs", "fixture", "receipt.json")
    atomic_write(path, "evidence")
    assert fingerprint_repository(repository) == before
    assert fingerprint_repository(repository, algorithm="filesystem-v1") != legacy
    assert not validate_receipt(receipt, repository=repository).valid
    assert validate_receipt(build_receipt(repository), repository=repository).valid


def test_nested_npm_lock_cannot_authorize_root_npm_ci(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts":{"test":"node test.js"}}')
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested/package-lock.json").write_text('{"lockfileVersion":3}')
    for profile in (None, "node-npm"):
        with pytest.raises(ProfileError):
            plan_verification(tmp_path, profile=profile)


def test_stale_review_prevents_execution(repository):
    with freeze_plan(repository) as frozen:
        (repository / "new-source.txt").write_text("changed")
        with patch("worksthere.cli.execute_plan") as execute:
            with pytest.raises(ValueError, match="Source changed"):
                verify_repository(
                    repository,
                    profile=None,
                    backend="host",
                    approved=True,
                    allow_host_exec=True,
                    receipt_path=None,
                    frozen=frozen,
                )
            execute.assert_not_called()


def test_contract_binds_commands_settings_source_and_artifacts(repository):
    with freeze_plan(repository) as frozen:
        original = execution_contract(frozen, backend="docker", mode="verify")
        assert original != execution_contract(frozen, backend="host", mode="verify")
        assert original != execution_contract(
            frozen, backend="docker", mode="experiment", artifacts=("out.json",)
        )
        command = frozen.plan.commands[0]
        modified = replace(
            frozen.plan,
            commands=(replace(command, command=replace(command.command, cwd="nested")),),
        )
        assert plan_digest(modified) != frozen.digest
        with pytest.raises(ValueError, match="Commands changed"):
            replace(frozen, plan=modified).validate()
        with patch.dict(os.environ, {"CI": "changed-after-review"}):
            with pytest.raises(ValueError, match="settings changed"):
                verify_repository(
                    repository,
                    profile=None,
                    backend="docker",
                    approved=True,
                    allow_host_exec=False,
                    receipt_path=None,
                    frozen=frozen,
                    reviewed_contract=original,
                )


def test_receipt_comparison_reports_changed_reviewed_settings(repository):
    with freeze_plan(repository) as frozen:
        first = build_receipt(
            repository,
            plan=frozen.plan,
            reviewed_contract=execution_contract(frozen, backend="docker", mode="verify"),
        )
        second = build_receipt(
            repository,
            plan=frozen.plan,
            reviewed_contract=execution_contract(frozen, backend="host", mode="verify"),
        )
    comparison = compare_receipts(first, second)
    assert comparison.contract_changed
    assert "contract" in comparison.changed
    assert not comparison.equal


def test_guided_run_never_executes_unapproved_input(repository):
    with patch("worksthere.cli.execute_plan") as execute, redirect_stderr(io.StringIO()):
        assert guided_run(repository, interactive=False) is None
        with patch("builtins.input", return_value="no"):
            assert guided_run(repository, interactive=True) is None
        with patch("builtins.input", return_value="yes"):
            assert guided_run(repository, interactive=True, backend="host") is None
        execute.assert_not_called()
    assert not (repository / ".worksthere").exists()


def test_guided_experiment_saves_actual_drift_and_valid_receipt(repository):
    # An offline executable fixture runs through the real executor on Windows and POSIX.
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
        _write_fake_uv(Path(directory), mode="drift")
        environment = {"PATH": directory + os.pathsep + os.environ.get("PATH", "")}
        before = fingerprint_repository(repository)
        with patch.dict(os.environ, environment), redirect_stderr(io.StringIO()):
            report = guided_run(
                repository,
                backend="host",
                mode="experiment",
                artifacts=("artifact.txt",),
                approved=True,
                allow_host_exec=True,
            )
        assert report.summary["experiment_status"] == "drift_detected"
        assert report.summary["experiment_runs_passed"] == 2
        differences = report.summary["experiment_comparison"]["differences"]
        assert differences[0]["path"] == "artifact.txt"
        assert "Run A" in differences[0]["text_diff"]
        assert Path(report.summary["receipt_path"]).is_file()
        assert validate_receipt(report.evidence_receipt, repository=repository).valid
        assert fingerprint_repository(repository) == before
        assert len(list((repository / ".worksthere/runs").glob("*/report.json"))) == 1


def test_json_drift_explanations_do_not_change_exact_equality(tmp_path):
    path = tmp_path / "out.json"
    path.write_text('{"generated_at":"first", "value":1, "password":"secret-one"}')
    first = collect_artifacts(tmp_path, ("out.json",))
    left = capture_text_artifacts(tmp_path, first)
    path.write_text('{"generated_at":"second", "value":1, "password":"secret-two"}')
    second = collect_artifacts(tmp_path, ("out.json",))
    right = capture_text_artifacts(tmp_path, second)
    difference = compare_artifact_details(first, second, left, right)[0]
    assert first.digest != second.digest
    assert "$.generated_at" in difference["changed_fields"]
    assert "hypothesis" in difference
    assert "secret-one" not in difference["text_diff"]
    assert "secret-two" not in difference["text_diff"]
    # A stale preview is discarded rather than attached to a different hash.
    assert capture_text_artifacts(tmp_path, first) == {}


def test_artifact_budget_stops_traversal_and_reads(tmp_path):
    (tmp_path / "out").mkdir()
    for number in range(4):
        (tmp_path / f"out/{number}.txt").write_bytes(b"12345")
    with patch("worksthere.verification.artifacts.MAX_ARTIFACT_ENTRIES", 2):
        with pytest.raises(ArtifactError, match="entry limit"):
            collect_artifacts(tmp_path, ("out",))
    with patch("worksthere.verification.artifacts.MAX_ARTIFACT_BYTES", 2):
        with pytest.raises(ArtifactError, match="read limit"):
            collect_artifacts(tmp_path, ("out",))


def _cancel_once_there(mark: Path, cancellation: threading.Event) -> threading.Timer:
    """Cancel as soon as the command has written this file, so it has really started."""

    def wait() -> None:
        deadline = time.monotonic() + 240
        while not mark.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        cancellation.set()

    timer = threading.Timer(0.1, wait)
    timer.start()
    return timer


def test_cancellation_cleans_workspace_and_records_partial_evidence(tmp_path):
    cancel = threading.Event()
    mark = tmp_path / "started.txt"
    plan = VerificationPlan(
        repository=tmp_path,
        profile="fixture",
        ecosystem=Ecosystem.PYTHON,
        commands=(
            PlannedCommand(
                command=CommandSpec(
                    executable=sys.executable,
                    args=(
                        "-c",
                        "import time; print('started', flush=True); "
                        f"open({str(mark)!r}, 'w').close(); time.sleep(600)",
                    ),
                    cwd=".",
                    timeout_seconds=300,
                ),
                phase=PlanPhase.VERIFICATION,
                network_required=False,
                purpose="Cancellation fixture",
            ),
        ),
        acquisition=AcquisitionPolicy(network_required=False),
    )
    workspace = []
    timer = _cancel_once_there(mark, cancel)
    try:
        result = execute_plan(
            plan,
            approved=True,
            backend="host",
            allow_host_exec=True,
            cancellation=cancel,
            workspace_observer=lambda path: workspace.append(path),
        )
    finally:
        timer.join()
    assert result.status.value == "canceled"
    assert result.run.state is ResultState.NOT_VERIFIED
    assert "started" in result.commands[0].stdout
    assert workspace and not workspace[0].exists()


def test_cancellation_stops_spawned_children(tmp_path):
    # A child ignores cooperative termination; cancellation must clean its tree.
    child_script = (
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"
    )
    parent_script = (
        "import subprocess,sys,time; "
        f"child=subprocess.Popen([sys.executable,'-c',{child_script!r}]); "
        f"__import__('pathlib').Path({str(tmp_path / 'child.pid')!r}).write_text(str(child.pid)); "
        "print(child.pid,flush=True); time.sleep(600)"
    )
    command = PlannedCommand(
        command=CommandSpec(
            executable=sys.executable, args=("-c", parent_script), cwd=".", timeout_seconds=300
        ),
        phase=PlanPhase.VERIFICATION,
        network_required=False,
        purpose="Child cleanup fixture",
    )
    plan = VerificationPlan(
        repository=tmp_path,
        profile="fixture",
        ecosystem=Ecosystem.PYTHON,
        commands=(command,),
        acquisition=AcquisitionPolicy(network_required=False),
    )
    cancellation = threading.Event()
    timer = _cancel_once_there(tmp_path / "child.pid", cancellation)
    try:
        result = execute_plan(
            plan, approved=True, backend="host", allow_host_exec=True, cancellation=cancellation
        )
    finally:
        timer.join()
    assert result.status.value == "canceled"
    pid = int(result.commands[0].stdout.strip())
    if sys.platform == "win32":
        processes = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        assert f'"{pid}"' not in processes.stdout
    else:
        # The system may need a moment to end a process that was killed.
        deadline = time.monotonic() + 60
        while _runs(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _runs(pid)


def _runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except ProcessLookupError:
        return False
    except FileNotFoundError:
        # Without /proc, as on macOS, or gone since the line before.
        return not Path("/proc").exists()
    return state != "Z"


def test_docker_cleanup_uses_only_a_valid_owned_container_id(tmp_path):
    from worksthere.verification.executor import DockerSubprocessExecutor

    path = tmp_path / "owned.cid"
    path.write_text("b" * 64)
    executor = DockerSubprocessExecutor()
    with patch("worksthere.verification.executor.subprocess.run") as run:
        run.return_value.returncode = 0
        executor._stop_container(path)
        assert run.call_args.args[0] == ["docker", "rm", "--force", "b" * 64]
        assert run.call_args.kwargs["timeout"] == 10
        run.reset_mock()
        path.write_text("--all")
        executor._stop_container(path)
        run.assert_not_called()


def test_docker_plan_cwd_and_unmeasured_metadata_are_honest(repository):
    (repository / "nested").mkdir()
    (repository / "nested/keep.txt").write_text("fixture")
    plan = plan_verification(repository)
    plan = replace(
        plan,
        commands=tuple(
            replace(item, command=replace(item.command, cwd="nested")) for item in plan.commands
        ),
    )
    with (
        patch("worksthere.verification.executor.shutil.which", return_value="docker"),
        patch(
            "worksthere.verification.executor._run_argv",
            return_value=_ProcessOutcome(0, "", "", False),
        ) as run,
    ):
        result = execute_plan(plan, approved=True, backend="docker")
    assert result.status.value == "pass"
    assert result.environment.os_name == "unknown"
    assert result.environment.python_version is None
    for call in run.call_args_list:
        argv = call.args[0]
        assert argv[argv.index("--workdir") + 1] == "/workspace/nested"
        assert "--cidfile" in argv


def test_json_stays_clean_even_with_color_flags(repository):
    output = io.StringIO()
    with redirect_stdout(output), redirect_stderr(io.StringIO()):
        assert main(["plan", str(repository), "--format", "json", "--color", "always"]) == 0
    payload = json.loads(output.getvalue())
    assert payload["schema_version"] == "execution-contract-v2"
    assert payload["runs"] == 1
    assert "\x1b" not in output.getvalue()


def test_terminal_handles_narrow_width_controls_and_no_color(repository):
    report = scan_repository(repository)
    for width in (20, 40, 80):
        for rendered in (
            render_summary(report, width=width),
            render_findings(report, width=width),
            render_plan(plan_verification(repository), width=width),
        ):
            assert max(map(len, rendered.splitlines())) <= width
    assert safe_text("ok\x1b[2J\x1b]0;bad\x07\u202eevil") == "okevil"
    with patch.dict(os.environ, {"NO_COLOR": ""}):
        assert not color_enabled(io.StringIO(), "always")
    assert split_input(r'/scan "C:\code with spaces\repo"') == [
        "/scan",
        r"C:\code with spaces\repo",
    ]
    assert _arguments("scan", ["nested"], repository).path == str(repository / "nested")


def test_shell_commands_run_through_prompt_and_expand_findings(repository):
    # Exercise session dispatch with a deterministic composer; no target code is run.
    with patch("prompt_toolkit.PromptSession") as prompt, redirect_stdout(io.StringIO()) as output:
        prompt.return_value.prompt.side_effect = ["/scan", "/findings", "/history", "/exit"]
        assert launch_session(repository, plain=True) == 0
    assert "SCAN  " in output.getvalue()
    assert "Static readiness" in output.getvalue()
    assert "No saved runs" in output.getvalue()


def test_real_prompt_composer_accepts_commands_and_exits(repository):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    with create_pipe_input() as input_pipe, redirect_stdout(io.StringIO()) as output:
        input_pipe.send_text("/help\n/scan\n/findings\n/exit\n")
        with create_app_session(input=input_pipe, output=DummyOutput()):
            assert launch_session(repository, plain=True) == 0
    assert "Tab completes" in output.getvalue()
    assert "SCAN  " in output.getvalue()
    assert "Static readiness" in output.getvalue()


def test_switching_repository_moves_actual_prompt_history(repository):
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    (repository / "other").mkdir()
    with create_pipe_input() as input_pipe, redirect_stdout(io.StringIO()):
        input_pipe.send_text("/open other\n/help\n/exit\n")
        with create_app_session(input=input_pipe, output=DummyOutput()):
            assert launch_session(repository, plain=True) == 0
    original = (repository / ".worksthere/input-history").read_text()
    changed = (repository / "other/.worksthere/input-history").read_text()
    assert "/open other" in original
    assert "/help" not in original
    assert "/help" in changed


def test_terminal_history_skips_credentials_and_bounds_existing_files(tmp_path):
    from worksthere.terminal.history import MAX_HISTORY_BYTES, SafeFileHistory

    path = tmp_path / "input-history"
    history = SafeFileHistory(str(path))
    history.append_string('/open "C:\\project with spaces"')
    history.append_string("/scan password=credential")
    history.append_string("/scan https://user:credential@example.com")
    assert "credential" not in path.read_text(encoding="utf-8")
    assert list(history.load_history_strings()) == ['/open "C:\\project with spaces"']
    path.write_bytes(b"x" * (MAX_HISTORY_BYTES + 1))
    history.append_string("/help")
    assert list(history.load_history_strings()) == []
    assert path.stat().st_size == MAX_HISTORY_BYTES + 1


def test_plan_renderer_uses_bound_image_without_reprobing(repository):
    from worksthere.terminal.render import render_plan

    with patch("worksthere.verification.docker_identity.inspect_image") as inspect:
        text = render_plan(
            plan_verification(repository), contract={"image_evidence": {"id": "sha256:bound"}}
        )
    assert "sha256:bound" in text
    inspect.assert_not_called()


def test_shell_and_bare_commands_respect_headless_and_tty(repository):
    class TTY(io.StringIO):
        def isatty(self):
            return True

    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert main(["shell", str(repository)]) == 2
        assert main(["--no-interactive"]) == 0
    with (
        patch("sys.stdin", TTY()),
        patch("sys.stdout", TTY()),
        patch.dict(os.environ, {"TERM": "xterm"}),
        patch("worksthere.terminal.session.launch_session", return_value=0) as session,
    ):
        # Bare ``worksthere`` prints the welcome; only ``shell`` opens the prompt.
        assert main([]) == 0
        session.assert_not_called()
        assert main(["shell"]) == 0
        session.assert_called_once()


def test_guided_cancel_saves_receipt_and_returns_130(repository):
    previous = signal.getsignal(signal.SIGINT)

    def interrupt(*args, **kwargs):
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        return _ProcessOutcome(None, "partial", "", False, canceled=True)

    output = io.StringIO()
    with (
        patch("worksthere.verification.executor._run_argv", side_effect=interrupt),
        redirect_stdout(output),
        redirect_stderr(io.StringIO()),
    ):
        result = main(
            [
                "run",
                str(repository),
                "--backend",
                "host",
                "--approve",
                "--allow-host-exec",
                "--format",
                "json",
            ]
        )
    assert result == 130
    payload = json.loads(output.getvalue())
    assert payload["summary"]["verification_status"] == "canceled"
    assert Path(payload["summary"]["receipt_path"]).exists()
    assert signal.getsignal(signal.SIGINT) == previous
