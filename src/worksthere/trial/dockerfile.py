"""Projects that are described by nothing but a Dockerfile."""

from __future__ import annotations

import os
import time
from typing import IO

from .causes import Cause, Evidence, diagnose, essence
from .facts import Facts
from .plan import Part
from .planner import project_folder
from .rooms import LABEL, run_program
from .runner import DEFAULT_LIMIT, PartReport, Result, Settings, Verdict, Watch, judge
from .tree import Entry, Shipment, Tree, write_tar


class _Below(Tree):
    """One folder of a tree, as if it were the whole project."""

    def __init__(self, tree: Tree, folder: str) -> None:
        prefix = "" if folder == "." else folder + "/"
        super().__init__(
            tree.name,
            (
                Entry(path[len(prefix) :], entry.size, entry.executable, entry.link)
                for path, entry in tree.entries.items()
                if path.startswith(prefix)
            ),
        )
        self.kind, self.own, self.commit = tree.kind, tree.own, tree.commit
        self._tree, self._prefix = tree, prefix

    def read(self, path: str) -> bytes:
        return self._tree.read(self._prefix + path)

    def stream(self, path: str) -> tuple[int, IO[bytes]]:
        return self._tree.stream(self._prefix + path)


def check_dockerfile(tree: Tree, part: Part, settings: Settings, watch: Watch) -> PartReport:
    """Build the image from the files somebody else would have."""

    report = PartReport(part, "container")
    engine = settings.engine
    if engine is None or engine.podman:
        report.blocked = Cause("docker", "Building this project's Dockerfile needs Docker.", "room")
        report.headline = report.blocked.headline
        return report
    step = part.steps[0]
    name = f"worksthere-build-{os.urandom(5).hex()}"
    context = _Below(tree, part.folder)

    def send(stream: IO[bytes]) -> None:
        write_tar(context, stream, Shipment(""))

    watch.begin("build", step.text)
    started = time.monotonic()
    command = [
        engine.program, "build", "--progress=plain", "--tag", name, "--label", f"{LABEL}=1", "-",
    ]  # fmt: skip
    outcome = run_program(
        command,
        limit=step.limit or 2 * DEFAULT_LIMIT,
        feed=send,
        listen=watch.line,
        tick=watch.tick,
    )
    run_program([engine.program, "image", "rm", "--force", name], limit=120)
    result = Result(
        "build",
        step.text,
        "ok" if outcome.ok else "failed",
        time.monotonic() - started,
        "docker build .",
        step.source,
        part.folder,
        outcome.output,
        outcome.code,
    )
    report.results.append(result)
    watch.end(result)
    if not outcome.ok:
        facts = Facts(tree, part.folder)
        cause = diagnose(Evidence(facts, part, step, outcome, project_folder(tree)))
        if cause is None:
            report.excerpt = essence(outcome.output)
        elif cause.fault == "project":
            report.causes = [cause]
        else:
            report.blocked = cause
    judge(tree, report)
    if report.verdict is Verdict.WORKS:
        report.headline = "The Dockerfile builds from a fresh copy. The image was not started."
    return report


__all__ = ["check_dockerfile"]
