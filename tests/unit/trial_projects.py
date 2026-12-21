"""Small projects for the tests: in memory, or as real git repositories."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path

from worksthere.trial.causes import Cause, Evidence, diagnose
from worksthere.trial.counts import count_tests
from worksthere.trial.facts import Facts
from worksthere.trial.plan import Part, Step
from worksthere.trial.planner import Options, make_plan, project_folder
from worksthere.trial.rooms import Outcome
from worksthere.trial.tree import Entry, Tree


class MemoryTree(Tree):
    """A project that exists only as a dictionary."""

    kind = "git"

    def __init__(
        self,
        files: Mapping[str, str | bytes],
        *,
        left_out: Iterable[str] = (),
        executable: Iterable[str] = (),
        submodules: Iterable[str] = (),
        name: str = "app",
        own: bool = True,
        day: date | None = None,
    ) -> None:
        self.content = {
            path: text if isinstance(text, bytes) else text.encode("utf-8")
            for path, text in files.items()
        }
        marked = set(executable)
        super().__init__(
            name, (Entry(path, len(data), path in marked) for path, data in self.content.items())
        )
        self.left_out = tuple(left_out)
        self.absent_submodules = tuple(submodules)
        self.own = own
        self.day = day

    def last_change(self) -> date | None:
        return self.day

    def read(self, path: str) -> bytes:
        return self.content[path]


def notebook(*cells: str, language: str = "python") -> str:
    """A notebook with these code cells; one that starts with "#md " is a text."""

    made = []
    for text in cells:
        kind = "markdown" if text.startswith("#md ") else "code"
        made.append({"cell_type": kind, "metadata": {}, "source": text.splitlines(True)})
    spec = {"kernelspec": {"display_name": language, "language": language, "name": language}}
    return json.dumps({"cells": made, "metadata": spec, "nbformat": 4, "nbformat_minor": 4})


def plan_part(tree: Tree, folder: str = ".", **options: object) -> Part:
    plan = make_plan(tree, folder, Options(**options))  # type: ignore[arg-type]
    assert plan.parts, "nothing recognised"
    return plan.parts[0]


def explain(
    files: Mapping[str, str],
    output: str,
    *,
    step: str = "",
    command: str = "",
    left_out: Iterable[str] = (),
    executable: Iterable[str] = (),
    submodules: Iterable[str] = (),
    local: bool = False,
    code: int = 1,
    timed_out: bool = False,
    added: Iterable[str] = (),
    unknown: Iterable[str] = (),
    own: bool = True,
) -> Cause | None:
    """What the check says about a project whose step printed ``output``."""

    tree = MemoryTree(
        files, left_out=left_out, executable=executable, submodules=submodules, own=own
    )
    part = plan_part(tree)
    chosen = next((item for item in part.steps if item.name == step), part.steps[-1])
    if command:
        chosen = Step(step or "test", command, "README.md", folder=part.folder)
    project = project_folder(tree)
    text = output.replace("$PROJECT", project)
    evidence = Evidence(
        Facts(tree, part.folder),
        part,
        chosen,
        Outcome(code, 1300.0 if timed_out else 1.0, text, timed_out),
        project,
        count_tests(text) if chosen.name == "test" else None,
        local,
        added=frozenset(added),
        unknown=frozenset(unknown),
    )
    return diagnose(evidence)


def git(root: Path, *arguments: str) -> str:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    done = subprocess.run(
        ["git", "-C", str(root), *arguments], env=environment, capture_output=True, check=True
    )
    return done.stdout.decode("utf-8", "replace").strip()


def write(root: Path, files: Mapping[str, str | bytes]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def make_repo(root: Path, files: Mapping[str, str], later: Mapping[str, str] | None = None) -> Path:
    """A committed project, and files that exist only on this computer."""

    root.mkdir(parents=True, exist_ok=True)
    write(root, files)
    git(root, "init", "--quiet", "--initial-branch=main")
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "--message", "first")
    write(root, later or {})
    return root
