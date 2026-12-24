"""The reviewed snapshot is re-verified before every run of an experiment."""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from tests.unit.test_experiment import _write_fake_uv, _write_fixture
from worksthere.verification import ExperimentStatus, execute_plan, run_experiment


def test_snapshot_mutation_between_runs_stops_the_second_run():
    with (
        tempfile.TemporaryDirectory() as directory,
        tempfile.TemporaryDirectory(dir=Path.cwd()) as bin_path,
    ):
        root = Path(directory)
        _write_fixture(root)
        _write_fake_uv(Path(bin_path), mode="stable")
        calls = []

        def tampering(*args, **kwargs):
            result = execute_plan(*args, **kwargs)
            calls.append(kwargs["run_id"])
            if len(calls) == 1:
                (Path(kwargs["workspace_source"]) / "tests" / "test_placeholder.py").write_text(
                    "def test_placeholder(): assert False\n", encoding="utf-8"
                )
            return result

        with (
            patch.dict(os.environ, {"PATH": bin_path + os.pathsep + os.environ.get("PATH", "")}),
            patch("worksthere.verification.experiment.execute_plan", tampering),
        ):
            result = run_experiment(
                root,
                profile="python-uv",
                backend="host",
                approved=True,
                allow_host_exec=True,
                artifact_paths=("artifact.txt",),
            )
    assert len(calls) == 1
    assert result.classification != ExperimentStatus.REPRODUCIBLE
