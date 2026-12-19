"""The real command against real containers.

Switched on by ``WORKSTHERE_CONTAINERS``: a comma-separated list of groups, or ``all``.
``WORKSTHERE_CONTAINERS_LOCAL=1`` runs the same projects with ``--local`` instead, for a
quick look on a computer without a container engine.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from worksthere.trial import system
from worksthere.trial.languages.base import BASE_IMAGE

from ..unit.trial_projects import git, write
from .samples import GROUPS, SAMPLES, Sample

CHOSEN = [name for name in os.environ.get("WORKSTHERE_CONTAINERS", "").split(",") if name]
LOCAL = os.environ.get("WORKSTHERE_CONTAINERS_LOCAL") == "1"
RESULTS = os.environ.get("WORKSTHERE_CONTAINERS_RESULTS", "")

chosen = pytest.mark.skipif(not CHOSEN, reason="set WORKSTHERE_CONTAINERS to run these")


def _wanted(group: str) -> bool:
    return "all" in CHOSEN or group in CHOSEN


def _tool(home: Path, *arguments: str, limit: int = 900) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "WORKSTHERE_HOME": str(home), "NO_COLOR": "1"}
    environment.pop("GITHUB_ACTIONS", None)
    return subprocess.run(
        [sys.executable, "-m", "worksthere", *arguments],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=limit,
        check=False,
    )


def _check(home: Path, target: str, *options: str, name: str = "", limit: int = 900) -> Any:
    """Run a check; return its JSON result."""

    how = ["--local"] if LOCAL else []
    done = _tool(home, target, "--json", "--yes", *how, *options, limit=limit)
    log = _tool(home, "log", target).stdout
    if RESULTS and name:
        folder = Path(RESULTS)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.json").write_text(done.stdout, encoding="utf-8")
        (folder / f"{name}.log").write_text(done.stderr + log, encoding="utf-8")
    assert done.stdout.startswith("{"), done.stderr + done.stdout
    data = json.loads(done.stdout)
    assert done.returncode == data["exit_code"]
    data["log"] = log
    return data


def _story(data: Any) -> str:
    """What happened, for a person who reads the failed test."""

    lines = [f"verdict {data['verdict']}"]
    for project in data["projects"]:
        lines += [f"problem {project['problem']}"] if project["problem"] else []
        for part in project["parts"]:
            lines.append(f"{part['runtime']} {part['manager']}: {part['headline']}")
            for step in part["steps"]:
                text = f"  {step['status']:7} {step['name']}: {step['command'][:100]}"
                lines.append(f"{text}  {step['note']}")
            lines += [f"  cause {cause['id']}: {cause['message']}" for cause in part["causes"]]
            if part["blocked_by"]:
                blocked = part["blocked_by"]
                lines.append(f"  blocked by {blocked['id']}: {blocked['message']}")
            for key in ("errors", "warnings", "notes"):
                lines += [f"  {key}: {text}" for text in part[key]]
        lines += [f"note {text}" for text in project["notes"]]
    lines.append("--- end of the log ---")
    lines += data["log"].splitlines()[-40:]
    return "\n".join(lines)


def _make(folder: Path, sample: Sample) -> None:
    folder.mkdir()
    write(folder, sample.files)
    git(folder, "init", "--quiet", "--initial-branch=main")
    # The files are stored exactly as they are written here, also on Windows.
    git(folder, "config", "core.autocrlf", "false")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@example.com")
    git(folder, "add", "--all")
    for path in sample.executable:
        git(folder, "update-index", "--chmod=+x", path)
        (folder / path).chmod(0o755)
    git(folder, "commit", "--quiet", "--message", "first")
    write(folder, sample.only_here)


@chosen
@pytest.mark.parametrize(
    "sample",
    [pytest.param(s, id=s.id) for s in SAMPLES if not CHOSEN or _wanted(s.group)],
)
def test_sample(sample: Sample, tmp_path: Path) -> None:
    home, folder = tmp_path / "home", tmp_path / sample.name
    _make(folder, sample)
    data = _check(home, str(folder), *sample.options, name=sample.id, limit=sample.limit)
    story = _story(data)
    part = data["projects"][0]["parts"][0]
    found = [cause["id"] for cause in part["causes"]]

    assert data["verdict"] == sample.verdict, story
    assert tuple(found) == sample.causes, story
    if sample.says:
        explained = part["causes"][0] if part["causes"] else part["blocked_by"]
        assert explained and sample.says in explained["message"], story
    if sample.headline:
        assert part["headline"].startswith(sample.headline), story
    if sample.blocked:
        assert part["blocked_by"]["id"] == sample.blocked, story
    if sample.passed is not None:
        tests = [step["tests"] for step in part["steps"] if step["tests"]]
        assert sum(item["passed"] for item in tests) == sample.passed, story
        assert not any(item["failed"] for item in tests), story
    for text in sample.notes:
        assert any(text in note for note in part["notes"]), story
    if sample.verdict == "works":
        # A healthy project gets no advice it does not need.
        assert len(part["warnings"]) == len(sample.warns), story
    for text in sample.warns:
        assert any(text in warning for warning in part["warnings"]), story
    if not LOCAL:
        assert part["room"] in {"container", "none"} or part["language"] == "pages", story
    if sample.verdict == "broken":
        _repair(sample, home, folder, story)


def _repair(sample: Sample, home: Path, folder: Path, before: str) -> None:
    """Follow the advice, as a person would, and check again."""

    missing = [name for name in sample.needs if shutil.which(name) is None]
    if missing:
        return
    done = _tool(home, "fix", str(folder), "--yes")
    assert done.returncode in {0, 1}, done.stdout + done.stderr
    write(folder, sample.by_hand)
    git(folder, "add", "--all")
    if git(folder, "status", "--porcelain"):
        git(folder, "commit", "--quiet", "--message", "repaired")
    options = sample.options_afterwards
    data = _check(home, str(folder), *options, name=f"{sample.id}-repaired", limit=sample.limit)
    story = "\n".join([before, "--- fix ---", done.stdout, "--- after ---", _story(data)])
    assert data["verdict"] == sample.afterwards, story
    if sample.afterwards == "works":
        assert not data["projects"][0]["parts"][0]["causes"], story


# --- other ways to hand over a project -------------------------------------------------

targets = pytest.mark.skipif(
    LOCAL or not any(_wanted(name) for name in ("targets", "room")), reason="not chosen"
)


@targets
def test_a_zip_file(tmp_path: Path) -> None:
    sample = next(item for item in SAMPLES if item.id == "python-pip")
    archive = tmp_path / "homework.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for name, text in sample.files.items():
            output.writestr(f"homework/{name}", text)
    data = _check(tmp_path / "home", str(archive), name="target-zip")
    assert data["verdict"] == "works", _story(data)
    assert data["projects"][0]["kind"] == "zip"


@targets
def test_a_link(tmp_path: Path) -> None:
    data = _check(tmp_path / "home", "github.com/pypa/sampleproject", name="target-link")
    assert data["verdict"] == "works", _story(data)
    assert data["projects"][0]["kind"] == "link"
    assert data["projects"][0]["commit"]


@targets
def test_several_at_once(tmp_path: Path) -> None:
    folders = []
    for name in ("python-pip", "causes-module-not-committed"):
        sample = next(item for item in SAMPLES if item.id == name)
        folder = tmp_path / sample.name
        _make(folder, sample)
        folders.append(str(folder))
    done = _tool(tmp_path / "home", *folders, "--yes", "--plain")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "WORKS" in done.stdout and "BROKEN" in done.stdout


@targets
def test_nothing_is_left_behind(tmp_path: Path) -> None:
    sample = next(item for item in SAMPLES if item.id == "python-standard-library")
    folder = tmp_path / sample.name
    _make(folder, sample)
    before = {path.relative_to(folder): path.stat().st_mtime for path in folder.rglob("*")}
    data = _check(tmp_path / "home", str(folder), name="target-clean")
    after = {path.relative_to(folder): path.stat().st_mtime for path in folder.rglob("*")}
    assert data["verdict"] == "works", _story(data)
    own = {path for path in before if path.parts[0] != ".git"}
    assert {path: after[path] for path in own} == {path: before[path] for path in own}
    assert set(before) == set(after)


@targets
def test_the_packages_we_suggest_exist() -> None:
    tables = (system._HEADERS, system._LIBRARIES, system._PROGRAMS, system._PKG_CONFIG)
    names = {name for table in tables for name in table.values()}
    images = (BASE_IMAGE, "buildpack-deps:bookworm")
    known: set[str] = set()
    for image in images:
        done = subprocess.run(
            [
                os.environ.get("WORKSTHERE_ENGINE") or "docker",
                *("run", "--rm", f"docker.io/library/{image}", "sh", "-c"),
                "apt-get update -qq && apt-cache pkgnames",
            ],
            capture_output=True,
            encoding="utf-8",
            timeout=300,
            check=True,
        )
        # Since 2024, many libraries have "t64" at the end of their name.
        known |= {name.removesuffix("t64") for name in done.stdout.split()}
    absent = sorted(names - known)
    assert not absent


def test_every_group_is_run_by_the_workflow() -> None:
    workflow = Path(__file__).parents[2] / ".github" / "workflows" / "containers.yml"
    text = workflow.read_text(encoding="utf-8")
    missing = [group for group in GROUPS if group not in text]
    assert not missing
