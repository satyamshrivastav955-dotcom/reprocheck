"""Phase 1 trust boundaries, independent of a live Docker daemon."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from unittest.mock import patch

import pytest

from worksthere.application.contracts import execution_contract, freeze_plan
from worksthere.cli import main
from worksthere.models import CommandExecution, CommandSpec, ResultState
from worksthere.receipts import build_receipt, receipt_from_dict, validate_receipt
from worksthere.verification import ProfileError, execute_plan, plan_verification, run_experiment
from worksthere.verification.executor import SubprocessExecutor, VerificationStatus, _ProcessOutcome
from worksthere.verification.workspace import MaterializedWorkspace


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0.1'\n")
    (root / "uv.lock").write_text("version = 1\n")
    (root / "tests").mkdir()
    (root / "tests/test_fixture.py").write_text("def test_fixture(): pass\n")
    return root


def cli(*args):
    output, errors = io.StringIO(), io.StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        code = main(list(args))
    return code, output.getvalue(), errors.getvalue()


@pytest.mark.parametrize("command", ["verify", "experiment"])
def test_preview_is_not_execution(repository, command):
    receipt = repository.parent / "receipt.json"
    with (
        patch("worksthere.cli.execute_plan") as execute,
        patch("worksthere.cli.run_experiment") as experiment,
    ):
        code, output, _ = cli(
            command, str(repository), "--format", "json", "--receipt", str(receipt)
        )
    payload = json.loads(output)
    assert code == 1  # compatibility: use `plan` for a successful exit-0 preview
    assert payload["assessment"] == "info"
    assert payload["summary"]["workflow_state"] == "plan_only"
    assert payload["summary"]["approval_status"] == "awaiting_approval"
    assert payload["verification_runs"] == []
    assert payload["evidence_receipt"] is None
    assert not receipt.exists()
    execute.assert_not_called()
    experiment.assert_not_called()
    _, markdown, _ = cli(command, str(repository), "--format", "markdown")
    assert "plan_only" in markdown and "awaiting_approval" in markdown


def test_cross_invocation_approval_rejects_stale_plan(repository):
    code, output, _ = cli("plan", str(repository), "--backend", "host", "--format", "json")
    assert code == 0
    digest = json.loads(output)["digest"]
    with patch(
        "worksthere.verification.executor._run_argv", return_value=_ProcessOutcome(0, "", "", False)
    ) as run:
        assert (
            cli(
                "verify",
                str(repository),
                "--backend",
                "host",
                "--allow-host-exec",
                "--approve-plan",
                digest,
                "--fail-on",
                "critical",
            )[0]
            == 0
        )
        assert run.call_count == 2
    (repository / "uv.lock").write_text("version = 2\n")
    with patch("worksthere.cli.execute_plan") as run:
        code, _, errors = cli(
            "verify",
            str(repository),
            "--backend",
            "host",
            "--allow-host-exec",
            "--approve-plan",
            digest,
        )
        assert code == 2 and "fresh plan" in errors
        run.assert_not_called()


@pytest.mark.parametrize(
    "destination", ["receipt.json", "tests/test_fixture.py", ".worksthere/artifact.json"]
)
def test_source_and_artifact_outputs_rejected_before_execution(repository, destination):
    with patch("worksthere.cli.run_experiment") as run:
        code, _, _ = cli(
            "experiment",
            str(repository),
            "--approve",
            "--artifact",
            ".worksthere",
            "--receipt",
            str(repository / destination),
        )
    assert code == 2
    run.assert_not_called()


@pytest.mark.parametrize("count", [1, 2])
def test_nested_projects_require_explicit_root(tmp_path, count):
    for index in range(count):
        nested = tmp_path / f"package-{index}"
        nested.mkdir()
        (nested / "package.json").write_text('{"scripts":{"test":"node test.js"}}')
        (nested / "package-lock.json").write_text("{}")
    with pytest.raises(ProfileError, match="project root"):
        plan_verification(tmp_path)


def test_mixed_root_profiles_are_ambiguous(repository):
    (repository / "package.json").write_text("{}")
    (repository / "package-lock.json").write_text("{}")
    with pytest.raises(ProfileError, match="--profile"):
        plan_verification(repository)


def test_bare_command_receipt_cannot_infer_verification(repository):
    command = CommandExecution(CommandSpec("npm", ("ci",)), exit_code=0)
    receipt = build_receipt(repository, commands=(command,))
    assert receipt.verification_runs[0].state is ResultState.NOT_VERIFIED


def test_environment_is_frozen_for_all_commands(repository):
    plan = plan_verification(repository)
    seen = []

    def run(*args, **kwargs):
        seen.append(kwargs["environment"].get("CI"))
        os.environ["CI"] = "mutated-during-acquisition"
        return _ProcessOutcome(0, "", "", False)

    with (
        patch.dict(os.environ, {"CI": "reviewed"}),
        patch("worksthere.verification.executor._run_argv", side_effect=run),
    ):
        result = execute_plan(plan, approved=True, backend="host", allow_host_exec=True)
    assert result.status is VerificationStatus.PASS
    assert seen == ["reviewed", "reviewed"]


def test_workspace_cleanup_preserves_original_error(tmp_path):
    workspace = MaterializedWorkspace(tmp_path, tmp_path)
    error = ValueError("original execution error")
    with patch(
        "worksthere.verification.workspace.shutil.rmtree", side_effect=OSError("cleanup failure")
    ):
        with pytest.raises(ValueError, match="original execution error") as raised:
            with workspace:
                raise error
    assert "cleanup" in " ".join(raised.value.__notes__)


def test_contract_binds_repository_location(repository, tmp_path):
    with freeze_plan(repository) as frozen:
        original = execution_contract(frozen, backend="host", mode="verify")
        moved = replace(frozen, repository=tmp_path / "different-location")
        assert (
            original["digest"] != execution_contract(moved, backend="host", mode="verify")["digest"]
        )


@pytest.mark.parametrize("change", ["environment", "backend", "artifact", "mode"])
def test_changed_execution_input_rejects_review(repository, change):
    _, output, _ = cli(
        "plan",
        str(repository),
        "--format",
        "json",
        "--mode",
        "experiment",
        "--artifact",
        "out.json",
    )
    digest = json.loads(output)["digest"]
    args = ["experiment", str(repository), "--approve-plan", digest, "--artifact", "out.json"]
    if change == "backend":
        args.extend(["--backend", "host", "--allow-host-exec"])
    elif change == "artifact":
        args.extend(["--artifact", "other.json"])
    elif change == "mode":
        args = ["verify", str(repository), "--approve-plan", digest]
    with (
        patch.dict(os.environ, {"CI": "changed"} if change == "environment" else {}),
        patch("worksthere.cli.run_experiment") as execute,
    ):
        assert cli(*args)[0] == 2
        execute.assert_not_called()


@pytest.mark.parametrize("relative", [False, True])
def test_safe_receipt_location_preserves_snapshot(repository, relative):
    path = (
        repository / ".worksthere/receipt.json" if relative else repository.parent / "receipt.json"
    )
    with patch(
        "worksthere.verification.executor._run_argv", return_value=_ProcessOutcome(0, "", "", False)
    ):
        code, output, _ = cli(
            "verify",
            str(repository),
            "--backend",
            "host",
            "--allow-host-exec",
            "--approve",
            "--receipt",
            str(path),
            "--format",
            "json",
            "--fail-on",
            "critical",
        )
    assert code == 0 and path.is_file()
    payload = json.loads(output)
    assert validate_receipt(
        receipt_from_dict(payload["evidence_receipt"]), repository=repository
    ).valid


def test_source_mutation_does_not_establish_verification(repository):
    def run(*args, **kwargs):
        (repository / "mutation.txt").write_text("external modification")
        return _ProcessOutcome(0, "", "", False)

    with patch("worksthere.verification.executor._run_argv", side_effect=run):
        code, output, _ = cli(
            "verify",
            str(repository),
            "--backend",
            "host",
            "--allow-host-exec",
            "--approve",
            "--format",
            "json",
        )
    payload = json.loads(output)
    assert code == 1 and payload["summary"]["source_unchanged"] is False
    assert payload["state"] == "not_verified"


@pytest.mark.parametrize(
    "outcome, expected, code",
    [
        (_ProcessOutcome(0, "", "", False), "pass", 0),
        (_ProcessOutcome(1, "", "", False), "fail", 1),
        (_ProcessOutcome(None, "", "", True), "timeout", 1),
        (_ProcessOutcome(None, "", "", False, "startup failed"), "infra_error", 1),
        (_ProcessOutcome(None, "", "", False, canceled=True), "canceled", 130),
    ],
)
def test_cli_execution_exit_contract(repository, outcome, expected, code):
    with patch(
        "worksthere.verification.executor._run_argv",
        side_effect=[_ProcessOutcome(0, "acquired", "", False), outcome],
    ):
        actual, output, _ = cli(
            "verify",
            str(repository),
            "--approve",
            "--backend",
            "host",
            "--allow-host-exec",
            "--format",
            "json",
            "--fail-on",
            "critical",
        )
    assert actual == code
    assert json.loads(output)["summary"]["verification_status"] == expected


def test_interruption_retains_partial_experiment_evidence(repository):
    with patch(
        "worksthere.verification.executor._run_argv",
        side_effect=[_ProcessOutcome(0, "acquired", "", False), KeyboardInterrupt],
    ):
        code, output, _ = cli(
            "experiment",
            str(repository),
            "--approve",
            "--backend",
            "host",
            "--allow-host-exec",
            "--format",
            "json",
            "--artifact",
            "out.json",
        )
    payload = json.loads(output)
    assert code == 130 and payload["summary"]["experiment_status"] == "incomplete"
    assert len(payload["verification_runs"]) == 1
    assert len(payload["verification_runs"][0]["commands"]) == 2
    assert payload["verification_runs"][0]["state"] == "not_verified"
    assert payload["evidence_receipt"] is not None


def test_unknown_docker_environment_is_not_equivalence(repository):
    def run(*args, **kwargs):
        (kwargs["cwd"] / "out.json").write_text("{}")
        return _ProcessOutcome(0, "", "", False)

    with (
        patch("worksthere.verification.executor.shutil.which", return_value="docker"),
        patch("worksthere.verification.executor._run_argv", side_effect=run),
    ):
        result = run_experiment(
            repository,
            profile=None,
            backend="docker",
            approved=True,
            artifact_paths=("out.json",),
            executor_options={"docker_image": "fixture:image"},
        )
    assert all(item.status is VerificationStatus.PASS for item in result.results)
    assert result.comparison["artifact_equal"] is True
    assert result.comparison["environment_evidence"] == "unavailable"
    assert result.classification == "incomplete"
    assert result.to_receipt_details()["image"] == "fixture:image"


def test_container_cleanup_failure_preserves_timeout(repository):
    with (
        patch("worksthere.verification.executor.shutil.which", return_value="docker"),
        patch(
            "worksthere.verification.executor._run_argv",
            return_value=_ProcessOutcome(None, "partial", "original timeout", True),
        ),
        patch.object(SubprocessExecutor, "_stop_container", return_value="cleanup failed"),
    ):
        result = execute_plan(plan_verification(repository), backend="docker", approved=True)
    assert result.status is VerificationStatus.TIMEOUT
    assert "original timeout" in result.commands[0].stderr
    assert "cleanup failed" in result.run.error


def test_workspace_cleanup_is_idempotent(tmp_path):
    owned = tmp_path / "owned"
    owned.mkdir()
    workspace = MaterializedWorkspace(owned, tmp_path)
    workspace.__exit__(None, None, None)
    workspace.__exit__(None, None, None)


def test_acquisition_only_never_passes(repository):
    plan = plan_verification(repository, include_tests=False)
    with patch(
        "worksthere.verification.executor._run_argv",
        return_value=_ProcessOutcome(0, "installed", "", False),
    ):
        result = execute_plan(plan, approved=True, backend="host", allow_host_exec=True)
    assert result.status is VerificationStatus.PREPARED
    assert result.run.state is ResultState.NOT_VERIFIED


def test_root_node_profile_ignores_unrelated_nested_package(repository):
    (repository / "package.json").write_text('{"scripts":{"test":"node root.js"}}')
    (repository / "package-lock.json").write_text("{}")
    nested = repository / "nested"
    nested.mkdir()
    (nested / "package.json").write_text('{"scripts":{"build":"node unrelated.js"}}')
    plan = plan_verification(repository, profile="node-npm")
    assert [item.argv for item in plan.commands] == [("npm", "ci"), ("npm", "test")]


def test_python_nested_lock_does_not_satisfy_root(repository):
    (repository / "uv.lock").unlink()
    nested = repository / "nested"
    nested.mkdir()
    (nested / "uv.lock").write_text("version = 1")
    with pytest.raises(ProfileError):
        plan_verification(repository, profile="python-uv")


def test_failed_install_is_not_failed_verification(repository):
    with patch(
        "worksthere.verification.executor._run_argv",
        return_value=_ProcessOutcome(1, "", "installation failed", False),
    ):
        code, output, _ = cli(
            "verify",
            str(repository),
            "--approve",
            "--backend",
            "host",
            "--allow-host-exec",
            "--format",
            "json",
        )
    payload = json.loads(output)
    assert code == 1
    assert payload["summary"]["verification_status"] == "acquisition_failed"
    assert payload["state"] == "not_verified"
    assert len(payload["verification_runs"][0]["commands"]) == 1


def test_snapshot_permissions_are_bound_to_review(repository):
    with freeze_plan(repository) as frozen:
        path = frozen.workspace / "tests/test_fixture.py"
        path.chmod(0o444)
        with pytest.raises(ValueError, match="permissions"):
            frozen.validate()
        path.chmod(0o666)


def test_outputs_must_be_distinct_and_not_redirected(repository):
    destination = repository.parent / "out.json"
    assert (
        cli(
            "verify",
            str(repository),
            "--approve",
            "--receipt",
            str(destination),
            "--output",
            str(destination),
        )[0]
        == 2
    )
    linked = repository.parent / "linked"
    try:
        linked.symlink_to(repository, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlinks unavailable: {error}")
    assert (
        cli("verify", str(repository), "--approve", "--receipt", str(linked / "out.json"))[0] == 2
    )


def test_portable_report_and_receipt_do_not_store_host_values(repository):
    with (
        patch.dict(os.environ, {"HOME": "private-host-home", "USERNAME": "private-host-user"}),
        patch(
            "worksthere.verification.executor._run_argv",
            return_value=_ProcessOutcome(0, "", "", False),
        ),
    ):
        _, output, _ = cli(
            "verify",
            str(repository),
            "--approve",
            "--backend",
            "host",
            "--allow-host-exec",
            "--format",
            "json",
        )
    assert "private-host-home" not in output and "private-host-user" not in output


def test_plan_environment_override_values_are_digest_bound_and_not_exported(repository):
    from worksthere.application.contracts import plan_digest, plan_payload

    plan = plan_verification(repository)
    command = plan.commands[0]
    first = replace(
        plan,
        commands=(
            replace(
                command, command=replace(command.command, env={"SECRET_TOKEN": "private-value"})
            ),
        ),
    )
    second = replace(
        first,
        commands=(
            replace(
                first.commands[0],
                command=replace(first.commands[0].command, env={"SECRET_TOKEN": "changed"}),
            ),
        ),
    )
    assert plan_digest(first) != plan_digest(second)
    assert "private-value" not in json.dumps(plan_payload(first))


def test_host_executable_bytes_change_invalidates_review(repository, tmp_path):
    directory = tmp_path / "bin"
    directory.mkdir()
    executable = directory / ("uv.exe" if os.name == "nt" else "uv")
    executable.write_bytes(b"reviewed-launcher")
    executable.chmod(0o755)
    with freeze_plan(repository) as frozen:
        first = execution_contract(
            frozen, backend="host", mode="verify", launch_environment={"PATH": str(directory)}
        )
        executable.write_bytes(b"changed-launcher")
        second = execution_contract(
            frozen, backend="host", mode="verify", launch_environment={"PATH": str(directory)}
        )
    assert first["digest"] != second["digest"]
