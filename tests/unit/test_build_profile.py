"""The python-build profile: planning, defaults, and wheel/sdist drift explanations."""

import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from worksthere.cli import main
from worksthere.verification import ProfileError, plan_verification
from worksthere.verification.planner import PlanPhase, default_artifacts, select_artifacts

PYPROJECT = (
    "[build-system]\n"
    'requires = ["hatchling"]\n'
    'build-backend = "hatchling.build"\n'
    "[project]\n"
    'name = "pkg"\n'
    'version = "1.0"\n'
)

FAKE_UV = """\
import sys, zipfile, tarfile, gzip, io, os
from pathlib import Path

mode = {mode!r}
if sys.argv[1:] != ["build", "--out-dir", "dist"]:
    raise SystemExit(2)
counter = Path(__file__).with_name("counter")
count = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(count + 1))
stamp = (2026, 1, 1, 0, 0, 0) if mode == "stable" else (2026, 1, 1, 0, count + 1, 0)
dist = Path("dist")
dist.mkdir(exist_ok=True)
with zipfile.ZipFile(dist / "pkg-1.0-py3-none-any.whl", "w") as wheel:
    for name, data in (
        ("pkg/__init__.py", b"X = 1\\n"),
        ("pkg-1.0.dist-info/METADATA", b"Name: pkg\\n"),
        ("pkg-1.0.dist-info/RECORD", b"pkg/__init__.py,,\\n"),
    ):
        info = zipfile.ZipInfo(name, date_time=stamp)
        info.external_attr = 0o100644 << 16
        wheel.writestr(info, data)
raw = io.BytesIO()
with tarfile.open(fileobj=raw, mode="w") as tar:
    member = tarfile.TarInfo("pkg-1.0/PKG-INFO")
    payload = b"Name: pkg\\n"
    member.size = len(payload)
    member.mtime = 0
    tar.addfile(member, io.BytesIO(payload))
mtime = 0 if mode == "stable" else count + 1
with open(dist / "pkg-1.0.tar.gz", "wb") as handle:
    with gzip.GzipFile(fileobj=handle, mode="wb", mtime=mtime) as stream:
        stream.write(raw.getvalue())
raise SystemExit(0)
"""


def _install_fake_uv(directory: Path, mode: str) -> None:
    script = directory / "uv.py"
    script.write_text(FAKE_UV.format(mode=mode), encoding="utf-8")
    if sys.platform == "win32":
        (directory / "uv.cmd").write_text(
            f'@"{sys.executable}" "%~dp0uv.py" %*\n', encoding="utf-8"
        )
    else:
        launcher = directory / "uv"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    return root


def _run(project, mode, *extra):
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as bin_path:
        _install_fake_uv(Path(bin_path), mode)
        out, err = io.StringIO(), io.StringIO()
        receipt = project.parent / "receipt.json"
        with (
            patch.dict(os.environ, {"PATH": bin_path + os.pathsep + os.environ.get("PATH", "")}),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = main(
                [
                    "experiment",
                    str(project),
                    "--profile",
                    "python-build",
                    "--backend",
                    "host",
                    "--allow-host-exec",
                    "--approve",
                    "--fail-on",
                    "critical",
                    "--receipt",
                    str(receipt),
                    *extra,
                ]
            )
    return code, out.getvalue(), err.getvalue(), receipt


def test_plan_is_a_single_network_build_command_with_honest_limitations(project):
    plan = plan_verification(project, profile="python-build")
    assert plan.profile == "python-build"
    assert [item.argv for item in plan.commands] == [("uv", "build", "--out-dir", "dist")]
    assert plan.commands[0].phase is PlanPhase.VERIFICATION
    assert plan.commands[0].network_required is True
    text = " ".join(plan.limitations)
    assert "executes project code" in text
    assert "not fully pinned (hatchling)" in text
    assert "never injected silently" in text


def test_pinned_requirements_are_not_reported_as_unpinned(project):
    (project / "pyproject.toml").write_text(
        PYPROJECT.replace('["hatchling"]', '["hatchling==1.27.0"]'), encoding="utf-8"
    )
    plan = plan_verification(project, profile="python-build")
    assert "not fully pinned" not in " ".join(plan.limitations)


def test_profile_needs_a_build_system_and_is_never_implicit(project):
    (project / "pyproject.toml").write_text("[project]\nname='p'\nversion='1'\n", encoding="utf-8")
    with pytest.raises(ProfileError, match="build-system"):
        plan_verification(project, profile="python-build")
    (project / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (project / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    assert plan_verification(project).profile == "python-uv"  # auto-detection is unchanged


def test_default_artifact_is_dist_only_for_the_build_profile():
    assert default_artifacts("python-build") == ("dist",)
    assert default_artifacts("python-uv") == ()
    assert default_artifacts(None) == ()
    assert select_artifacts("python-build", ()) == ("dist",)
    assert select_artifacts("python-build", ("other",)) == ("other",)


def test_plan_command_reports_the_default_artifact(project):
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        main(
            ["plan", str(project), "--profile", "python-build", "--mode", "experiment"]
            + ["--format", "json"]
        )
    payload = json.loads(out.getvalue())
    assert payload["artifacts"] == ["dist"]
    assert payload["plan"]["profile"] == "python-build"


def test_stable_build_matches(project):
    code, out, err, receipt = _run(project, "stable", "--format", "json")
    assert code == 0, err
    assert json.loads(out)["summary"]["experiment_status"] == "reproducible"
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert main(["receipt", "validate", str(receipt), "--repository", str(project)]) == 0


def test_timestamp_drift_is_observed_and_the_cause_is_labelled_inferred(project):
    code, out, err, receipt = _run(project, "drift", "--format", "json")
    assert code == 1, err
    summary = json.loads(out)["summary"]
    assert summary["experiment_status"] == "drift_detected"
    differences = {d["path"]: d for d in summary["experiment_comparison"]["differences"]}
    wheel = differences["dist/pkg-1.0-py3-none-any.whl"]["archive_diff"]
    assert wheel["summary"]["content_changed"] == 0
    assert wheel["summary"]["timestamp_only"] == 3
    assert [item["rule"] for item in wheel["inferred"]] == ["timestamp-only"]
    sdist = differences["dist/pkg-1.0.tar.gz"]["archive_diff"]
    assert [item["rule"] for item in sdist["inferred"]] == ["container-header"]
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert main(["receipt", "validate", str(receipt), "--repository", str(project)]) == 0


def test_terminal_screen_separates_observed_counts_from_inferred_causes(project):
    code, out, err, receipt = _run(project, "drift")
    assert code == 1, err
    assert "DRIFT" in out
    assert "entries     3 entries: 0 content changed, 3 timestamp only" in out
    assert "inferred    not verified: Only entry timestamps differ" in out
    diff = io.StringIO()
    with redirect_stdout(diff), redirect_stderr(io.StringIO()):
        assert main(["diff", str(receipt)]) == 1
    assert "not verified: Only entry timestamps differ" in diff.getvalue()
    assert "gzip header differs" in diff.getvalue()


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/test_x.py", True),
        ("test/test_x.py", True),
        ("src/pkg/test_models.py", True),
        ("src/pkg/models_test.py", True),
        ("src/pkg/models.py", False),
        ("docs/testing.md", False),
        ("src/pkg/tests_helper.txt", False),
    ],
)
def test_python_test_detection_is_static_and_layout_tolerant(path, expected):
    from worksthere.verification.planner import _is_python_test_file

    assert _is_python_test_file(path) is expected
