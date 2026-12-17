"""Real approved local executables and optional real Docker acceptance.

The shim below is a deterministic test tool, not a mock of subprocess execution.
Docker tests are opt-in and require a daemon and an already installed image.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from worksthere.cli import experiment_repository
from worksthere.receipts import compare_receipts, validate_receipt
from worksthere.verification import execute_plan, plan_verification
from worksthere.verification.executor import VerificationStatus


def test_guided_preview_always_emits_json(project):
    result = run_cli(
        "run",
        str(project),
        "--mode",
        "experiment",
        "--artifact",
        "out.json",
        "--format",
        "json",
        "--no-interactive",
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["summary"]["outcome"] == "plan_only"


def run_cli(*args, environment=None):
    return subprocess.run(
        [sys.executable, "-m", "worksthere", *args],
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project with spaces"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0.1'\n")
    (root / "uv.lock").write_text("version = 1\n")
    (root / "tests").mkdir()
    (root / "tests/test_fixture.py").write_text("def test_fixture(): pass\n")
    return root


@pytest.fixture
def local_tool(tmp_path):
    directory = tmp_path / "tools"
    directory.mkdir()
    script = directory / ("uv.py" if os.name == "nt" else "uv")
    script.write_text(
        "#! /usr/bin/env python3\n"
        "from pathlib import Path\nimport sys,uuid\n"
        "args=sys.argv[1:]\n"
        "if args == ['sync','--locked']: raise SystemExit(0)\n"
        "if args != ['run','--no-sync','python','-m','pytest']: raise SystemExit(9)\n"
        "stable=Path('stable.txt').exists()\n"
        "value='fixed' if stable else uuid.uuid4().hex\n"
        "Path('out.json').write_text('{\"value\":\"'+value+'\"}')\n"
    )
    if os.name == "nt":
        (directory / "uv.cmd").write_text(f'@"{sys.executable}" "%~dp0uv.py" %*\n')
    else:
        script.chmod(0o755)
    return {**os.environ, "PATH": str(directory) + os.pathsep + os.environ.get("PATH", "")}


def test_preview_bound_approval_drift_recheck_receipts(project, local_tool):
    before, after = project.parent / "before.json", project.parent / "after.json"
    args = [str(project), "--backend", "host", "--artifact", "out.json"]
    plan = run_cli(
        "plan", *args, "--mode", "experiment", "--format", "json", environment=local_tool
    )
    assert plan.returncode == 0
    digest = json.loads(plan.stdout)["digest"]
    preview = run_cli("experiment", *args, "--format", "json", environment=local_tool)
    assert (
        preview.returncode == 1 and json.loads(preview.stdout)["summary"]["outcome"] == "plan_only"
    )
    result = run_cli(
        "experiment",
        *args,
        "--approve-plan",
        digest,
        "--allow-host-exec",
        "--detailed-exit-codes",
        "--format",
        "json",
        "--receipt",
        str(before),
        environment=local_tool,
    )
    assert result.returncode == 5, result.stderr
    payload = json.loads(result.stdout)
    assert payload["summary"]["experiment_runs_passed"] == 2
    assert (
        "$.value" in payload["summary"]["experiment_comparison"]["differences"][0]["changed_fields"]
    )
    inspect = run_cli("diff", str(before), "--format", "json")
    assert (
        inspect.returncode == 1 and json.loads(inspect.stdout)["classification"] == "drift_detected"
    )
    assert run_cli("receipt", "validate", str(before), "--repository", str(project)).returncode == 0
    # A deliberate fixture input change, not an automatic source repair.
    (project / "stable.txt").write_text("fixed input")
    stale = run_cli(
        "experiment", *args, "--approve-plan", digest, "--allow-host-exec", environment=local_tool
    )
    assert stale.returncode == 2 and "fresh plan" in stale.stderr
    fixed = run_cli(
        "experiment",
        *args,
        "--approve",
        "--allow-host-exec",
        "--format",
        "json",
        "--receipt",
        str(after),
        "--fail-on",
        "critical",
        environment=local_tool,
    )
    assert fixed.returncode == 0, fixed.stderr
    comparison = run_cli("receipt", "compare", str(before), str(after), "--format", "json")
    assert comparison.returncode == 1
    value = json.loads(comparison.stdout)
    assert value["comparable"] and value["content_changed"]
    assert "drift was absent" in value["recheck_summary"]
    incompatible = run_cli(
        "experiment",
        str(project),
        "--backend",
        "host",
        "--artifact",
        "tests/test_fixture.py",
        "--approve",
        "--allow-host-exec",
        "--receipt",
        str(project.parent / "different.json"),
        environment=local_tool,
    )
    assert incompatible.returncode in {0, 1}
    comparison = run_cli(
        "receipt",
        "compare",
        str(before),
        str(project.parent / "different.json"),
        "--format",
        "json",
    )
    assert not json.loads(comparison.stdout)["comparable"]


@pytest.mark.skipif(
    os.environ.get("WORKSTHERE_DOCKER_TESTS") != "1",
    reason="set WORKSTHERE_DOCKER_TESTS=1 for real daemon validation",
)
def test_real_docker_drift_and_receipt():
    root = Path(__file__).resolve().parents[2] / "examples/reproducibility-drift-python"
    result = experiment_repository(
        root,
        profile="python-uv",
        backend="docker",
        approved=True,
        allow_host_exec=False,
        artifact_paths=("reprocheck-demo-artifact.txt",),
        receipt_path=None,
    )
    assert result.summary["experiment_status"] == "drift_detected"
    assert all(run.state.value == "verified_pass" for run in result.verification_runs)
    assert validate_receipt(result.evidence_receipt, repository=root).valid
    assert compare_receipts(result.evidence_receipt, result.evidence_receipt).equal


@pytest.mark.skipif(
    os.environ.get("WORKSTHERE_DOCKER_TESTS") != "1",
    reason="set WORKSTHERE_DOCKER_TESTS=1 for real daemon validation",
)
def test_real_docker_pip_acquisition_persists_for_offline_verification(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0.1'\n")
    (tmp_path / "tox.ini").write_text(
        "[testenv]\ncommands = python -m unittest discover -s tests\n"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_fixture.py").write_text(
        "import unittest\nclass Example(unittest.TestCase):\n"
        " def test_ok(self): self.assertTrue(True)\n"
    )
    plan = plan_verification(tmp_path, profile="python-pip-editable")
    result = execute_plan(plan, backend="docker", approved=True)
    assert result.status is VerificationStatus.PASS, result.run.error
    assert len(result.commands) == 2


@pytest.mark.skipif(
    os.environ.get("WORKSTHERE_DOCKER_TESTS") != "1", reason="requires real daemon and node:22-slim"
)
def test_real_docker_npm_matching_outputs(tmp_path):
    package = {"name": "fixture", "version": "1.0.0", "scripts": {"test": "node test.js"}}
    (tmp_path / "package.json").write_text(json.dumps(package))
    (tmp_path / "package-lock.json").write_text(
        json.dumps(
            {
                "name": "fixture",
                "version": "1.0.0",
                "lockfileVersion": 3,
                "packages": {"": {"name": "fixture", "version": "1.0.0"}},
            }
        )
    )
    (tmp_path / "test.js").write_text(
        "require('fs').writeFileSync('output.json',JSON.stringify({value:42}));\n"
    )
    result = experiment_repository(
        tmp_path,
        profile="node-npm",
        backend="docker",
        approved=True,
        allow_host_exec=False,
        artifact_paths=("output.json",),
        receipt_path=None,
    )
    assert result.summary["experiment_status"] == "reproducible"
    assert validate_receipt(result.evidence_receipt, repository=tmp_path).valid


@pytest.mark.skipif(
    os.environ.get("WORKSTHERE_DOCKER_TESTS") != "1", reason="requires real daemon and Python image"
)
@pytest.mark.parametrize("cancel", [False, True])
def test_real_docker_timeout_and_cancellation_cleanup(tmp_path, cancel):
    import threading

    from worksthere.models import CommandSpec, Ecosystem
    from worksthere.verification import (
        AcquisitionPolicy,
        PlannedCommand,
        PlanPhase,
        VerificationPlan,
    )
    from worksthere.verification.executor import DockerSubprocessExecutor

    command = PlannedCommand(
        CommandSpec(
            "python",
            ("-c", "import time; print('started',flush=True); time.sleep(30)"),
            timeout_seconds=10 if cancel else 2,
        ),
        PlanPhase.VERIFICATION,
        False,
        "Owned cancellation fixture",
    )
    plan = VerificationPlan(
        tmp_path, "python-pip-editable", Ecosystem.PYTHON, (command,), AcquisitionPolicy()
    )
    cancellation = threading.Event()
    timer = threading.Timer(3, cancellation.set)
    if cancel:
        timer.start()
    executor = DockerSubprocessExecutor(cancellation=cancellation)
    try:
        result = executor.execute(plan, approved=True)
    finally:
        if cancel:
            timer.cancel()
            timer.join()
    assert result.status is (VerificationStatus.CANCELED if cancel else VerificationStatus.TIMEOUT)
    assert result.run.state.value == "not_verified"
    assert result.run.error is None or "cleanup" not in result.run.error.lower()
