"""Human-readable screens built from one small output grammar.

Layout: a heading, one status line (word plus a sentence), aligned label rows,
and at most one ``Next`` command.  Only the heading verb, the status word and
the ``Next`` command are styled; every state is also a plain word.
"""

from __future__ import annotations

import shlex
from pathlib import Path

from ..models import Assessment, Finding, JSONValue, Report, Severity
from ..scoring import score_report
from ..verification.planner import VerificationPlan
from .status import Status, result_status
from .style import duration, paint, safe_text, short_digest, truncate_middle, wrap

ACTIONABLE = {Assessment.FAIL, Assessment.WARN, Assessment.ERROR, Assessment.BLOCKED}
UNCERTAIN = {Assessment.UNKNOWN, Assessment.UNSUPPORTED}
SEVERITY = {severity: index for index, severity in enumerate(Severity)}
LABEL_WIDTH = 12
NARROW = 50
DIFF_LINES = 4
TAIL_LINES = 2


def impact_findings(report: Report) -> tuple[Finding, ...]:
    return tuple(
        sorted(
            (finding for finding in report.findings if finding.assessment in ACTIONABLE),
            key=lambda finding: (-SEVERITY[finding.severity], finding.check_id, finding.path or ""),
        )
    )


class _Screen:
    """Accumulates lines for one screen at a fixed width."""

    def __init__(self, width: int, color: bool) -> None:
        self.width = max(20, width)
        self.color = color
        self.lines: list[str] = []

    def blank(self) -> None:
        if self.lines and self.lines[-1] != "":
            self.lines.append("")

    def heading(self, command: str, subject: str = "") -> None:
        room = self.width - len("worksthere " + command) - 1
        tail = f" {truncate_middle(subject, room)}" if subject and room >= 6 else ""
        wrapped = wrap(f"worksthere {command}{tail}", self.width)
        wrapped[0] = paint("worksthere", "accent", self.color) + wrapped[0][len("worksthere") :]
        self.lines.extend(wrapped)
        self.blank_force()

    def blank_force(self) -> None:
        self.lines.append("")

    def status(self, status: Status) -> None:
        prefix = f"{status.word}  "
        wrapped = wrap(prefix + status.sentence, self.width, "", "  ")
        first = wrapped[0]
        wrapped[0] = paint(status.word, "strong", self.color) + first[len(status.word) :]
        self.lines.extend(wrapped)
        self.blank_force()

    def row(self, label: str, value: object, *, command: bool = False) -> None:
        text = safe_text(value)
        if self.width < NARROW:
            self.lines.append(f"  {label}")
            for line in wrap(text, self.width, "    "):
                self.lines.append(paint(line, "accent", self.color) if command else line)
            return
        indent = " " * (2 + LABEL_WIDTH)
        pad = f"  {label:<{LABEL_WIDTH}}"
        # The label column is part of the first line so continuation lines align.
        for line in wrap(pad + text, self.width, "", indent):
            if command:
                line = line[: len(indent)] + paint(line[len(indent) :], "accent", self.color)
            self.lines.append(line)

    def detail(self, text: object, indent: int = 4) -> None:
        for line in wrap(text, self.width, " " * indent):
            self.lines.append(line)

    def text(self, value: object, indent: int = 2) -> None:
        for line in wrap(value, self.width, " " * indent):
            self.lines.append(line)

    def render(self) -> str:
        while self.lines and self.lines[-1] == "":
            self.lines.pop()
        return "\n".join(self.lines) + "\n"


def _target(value: str) -> str:
    return shlex.quote(value) if value and value != "." else "."


def _word_for_run(status: object) -> str:
    return {
        "pass": "passed",
        "fail": "failed",
        "blocked": "blocked",
        "acquisition_failed": "blocked",
        "infra_error": "blocked",
        "timeout": "timed out",
        "canceled": "canceled",
        "prepared": "prepared",
        "denied": "not run",
    }.get(str(status), "not verified" if status is None else str(status))


def _tail(run: object, count: int = TAIL_LINES) -> list[str]:
    """Last meaningful lines of output from the first failing command."""

    commands = getattr(run, "commands", ())
    chosen = next(
        (c for c in commands if c.exit_code not in (0, None) or c.timed_out),
        commands[-1] if commands else None,
    )
    lines: list[str] = []
    if chosen is not None:
        text = "\n".join(part for part in (chosen.stderr, chosen.stdout) if part)
        lines = [safe_text(line).strip() for line in text.splitlines() if line.strip()]
    error = getattr(run, "error", None)
    if error:
        lines.append(safe_text(error).strip())
    return lines[-count:]


def _run_rows(screen: _Screen, report: Report) -> None:
    outcomes = report.summary.get("experiment_run_outcomes")
    statuses: list[object] = []
    if isinstance(outcomes, list):
        statuses = [o.get("status") for o in outcomes if isinstance(o, dict)]
    runs = report.verification_runs
    expected = report.summary.get("experiment_run_count")
    multi = report.summary.get("experiment_status") is not None
    for index, run in enumerate(runs):
        status = statuses[index] if index < len(statuses) else None
        if status is None:
            status = {"verified_pass": "pass", "verified_fail": "fail"}.get(run.state.value)
        word = _word_for_run(status)
        failing = next(
            (c for c in run.commands if c.exit_code not in (0, None) or c.timed_out), None
        )
        if failing is not None and failing.timed_out:
            word = "timed out"
        parts = [word]
        if failing is not None and failing.exit_code not in (0, None) and not failing.timed_out:
            parts.append(f"exit {failing.exit_code}")
        total = sum(c.duration_ms or 0 for c in run.commands)
        if run.commands:
            parts.append(duration(total))
        label = f"run {index + 1}" if multi or len(runs) > 1 else "run"
        screen.row(label, "   ".join(parts))
        if word in {"failed", "blocked", "timed out", "not verified"}:
            tail = _tail(run)
            if tail:
                screen.row("error", tail[0])
                for extra in tail[1:]:
                    screen.detail(extra, 2 + LABEL_WIDTH)
    if multi and isinstance(expected, int):
        for index in range(len(runs), 2):
            screen.row(f"run {index + 1}", "not started")


def _archive_rows(screen: _Screen, item: dict[str, JSONValue]) -> None:
    """Summarize an archive comparison: observed counts first, inferred causes labelled."""

    diff = item.get("archive_diff")
    if not isinstance(diff, dict):
        return
    if not diff.get("complete"):
        screen.row("archive", "not fully inspected; only the outer file hash is established")
        return
    summary = diff.get("summary")
    if isinstance(summary, dict):

        def count(key: str) -> int:
            value = summary.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        parts = [f"{count('content_changed')} content changed"]
        if count("timestamp_only"):
            parts.append(f"{count('timestamp_only')} timestamp only")
        other = count("metadata_only") - count("timestamp_only")
        if other > 0:
            parts.append(f"{other} other metadata")
        if count("added"):
            parts.append(f"{count('added')} added")
        if count("removed"):
            parts.append(f"{count('removed')} removed")
        if summary.get("order_changed"):
            parts.append("order differs")
        if summary.get("container_changed"):
            parts.append("container header differs")
        screen.row("entries", f"{count('entries_after')} entries: " + ", ".join(parts))
    inferred = diff.get("inferred")
    if isinstance(inferred, list):
        for hint in inferred:
            if isinstance(hint, dict) and isinstance(hint.get("text"), str):
                screen.row("inferred", f"not verified: {hint['text']}")


def _difference_rows(screen: _Screen, report: Report) -> None:
    comparison = report.summary.get("experiment_comparison")
    if not isinstance(comparison, dict):
        return
    manifests = comparison.get("artifact_manifests")
    if isinstance(manifests, list):
        for index, manifest in enumerate(manifests):
            if isinstance(manifest, dict):
                if manifest.get("missing"):
                    screen.row("missing", f"run {index + 1}: {manifest['missing']}")
                if manifest.get("errors"):
                    screen.row("errors", f"run {index + 1}: {manifest['errors']}")
    differences = comparison.get("differences")
    if not isinstance(differences, list):
        return
    for item in differences[:2]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind", "changed"))
        what = "content differs" if kind == "changed" else kind
        screen.row("changed", f"{safe_text(item.get('path'))}  {what}")
        _archive_rows(screen, item)
        fields = item.get("changed_fields")
        if isinstance(fields, list) and fields:
            screen.detail("JSON paths: " + ", ".join(str(f) for f in fields[:5]), 4)
        diff = item.get("text_diff")
        if isinstance(diff, str):
            body = [
                line
                for line in safe_text(diff).splitlines()
                if not line.startswith(("---", "+++", "@@"))
            ]
            for line in body[:DIFF_LINES]:
                screen.detail(truncate_middle(line, max(12, screen.width - 4)), 4)
            if len(body) > DIFF_LINES:
                screen.detail(f"... {len(body) - DIFF_LINES} more lines", 4)
        strings = item.get("string_diff")
        if isinstance(strings, dict):
            for key, label in (("only_in_run_a", "run 1 only"), ("only_in_run_b", "run 2 only")):
                values = strings.get(key)
                if isinstance(values, list):
                    for value in values[:2]:
                        screen.detail(
                            label
                            + ": "
                            + truncate_middle(safe_text(value), max(12, screen.width - 20)),
                            4,
                        )
    if len(differences) > 2:
        screen.row("more", f"{len(differences) - 2} more differences in the receipt")
    _cause_rows(screen, comparison)


def _cause_rows(screen: _Screen, comparison: dict[str, JSONValue]) -> None:
    variation = comparison.get("variation")
    factors = variation.get("factors") if isinstance(variation, dict) else None
    if isinstance(factors, list):
        screen.row("varied", "run 2 changed: " + ", ".join(str(f) for f in factors))
    attribution = comparison.get("attribution")
    if isinstance(attribution, dict) and attribution.get("extra_runs"):
        screen.row("controls", f"{attribution['extra_runs']} extra runs attributed the difference")
    causes = comparison.get("causes")
    if not isinstance(causes, list):
        return
    for cause in causes[:3]:
        if not isinstance(cause, dict):
            continue
        screen.row("cause", f"{cause.get('confidence')}: {safe_text(cause.get('title'))}")
        evidence = cause.get("evidence")
        if isinstance(evidence, list) and evidence:
            screen.detail("saw: " + truncate_middle(safe_text(evidence[0]), 60), 4)
        advice = cause.get("advice")
        if isinstance(advice, str) and advice:
            screen.detail(
                "fix: " + truncate_middle(safe_text(advice), max(20, screen.width - 10)), 4
            )


def _next_for(word: str, target: str) -> str | None:
    t = _target(target)
    return {
        "MATCH": None,
        "DRIFT": None,
        "DISAGREE": f"worksthere verify {t}",
        "FAILED": f"worksthere verify {t}",
        "BLOCKED": f"worksthere plan {t}",
        "INCOMPLETE": f"worksthere plan {t} --mode experiment --artifact PATH",
        "TIMED OUT": f"worksthere verify {t}",
        "CANCELED": f"worksthere plan {t}",
        "PREPARED": f"worksthere plan {t}",
        "PASS": f"worksthere plan {t} --mode experiment --artifact PATH",
        "PREVIEW": None,
    }.get(word)


def _left_out_row(screen: _Screen, names: object) -> None:
    """Name the files only this computer has; they are the usual cause of a failure."""

    if not isinstance(names, (list, tuple)) or not names:
        return
    shown = ", ".join(str(name) for name in names[:5])
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    screen.row("left out", f"{shown}{more} (not in git, so nobody else has it)")


def render_result(
    report: Report, status: Status, *, width: int, color: bool, target: str = "."
) -> str:
    screen = _Screen(width, color)
    command = "experiment" if report.summary.get("experiment_status") is not None else "verify"
    screen.heading(command, Path(report.repository.root).name or report.repository.root)
    screen.status(status)
    _run_rows(screen, report)
    _difference_rows(screen, report)
    limitations = report.summary.get("experiment_limitations") or report.summary.get(
        "verification_limitations"
    )
    local = any(
        run.environment is not None and run.environment.tool_versions.get("backend") == "host"
        for run in report.verification_runs
    )
    if status.word == "MATCH":
        screen.row("scope", "same snapshot and recorded launch inputs; other environments untested")
    if local and status.word in {"MATCH", "PASS"}:
        from ..verification.engine import LOCAL_LIMITATION

        screen.row("note", LOCAL_LIMITATION)
    elif isinstance(limitations, list) and status.word not in {"DRIFT", "MATCH"}:
        first = next((item for item in limitations if isinstance(item, str)), None)
        # When a reason is already on screen, a general remark would only bury it.
        explained = status.word != "PASS" and any(_tail(run) for run in report.verification_runs)
        if first and not explained:
            screen.row("note", first)
    if status.word not in {"MATCH", "DRIFT", "PASS"}:
        _left_out_row(screen, report.summary.get("source_left_out"))
    receipt = report.summary.get("receipt_path")
    if isinstance(receipt, str):
        screen.row("evidence", receipt)
    screen.blank()
    if status.word == "DRIFT" and isinstance(receipt, str):
        screen.row("Next", f"worksthere diff {shlex.quote(receipt)}", command=True)
    else:
        nxt = _next_for(status.word, target)
        if nxt and local:
            nxt += " --local"
        if nxt:
            screen.row("Next", nxt, command=True)
    if screen.lines and screen.lines[-1] == "":
        screen.lines.pop()
    return screen.render()


def render_scan(report: Report, *, width: int, color: bool, target: str = ".") -> str:
    screen = _Screen(width, color)
    screen.heading("scan", Path(report.repository.root).name or report.repository.root)
    findings = impact_findings(report)
    unknown = sum(finding.assessment in UNCERTAIN for finding in report.findings)
    passed = sum(f.assessment in {Assessment.PASS, Assessment.INFO} for f in report.findings)
    total = len(report.findings)
    need = f"{len(findings)} need action" if findings else "none need action"
    screen.status(Status("SCAN", f"{total} checks, {need}. No project code was executed."))
    pad = 8
    for finding in findings[:3]:
        location = finding.path or next(
            (e.source for e in finding.evidence if e.source), finding.check_id
        )
        if finding.line:
            location += f":{finding.line}"
        label = finding.severity.value.upper()
        lines = wrap(f"{label:<{pad}}  {finding.title}", width, "  ", " " * (2 + pad + 2))
        screen.lines.extend(lines)
        sub = " " * (2 + pad + 2)
        for extra in (location, finding.remediation):
            if extra:
                screen.lines.extend(wrap(extra, width, sub))
    if len(findings) > 3:
        screen.text(f"{len(findings) - 3} more: use --verbose")
    screen.blank()
    screen.text(f"{passed} checks passed, {unknown} unknown. Not verified until executed.")
    limitation = report.summary.get("verification_limitations")
    if isinstance(limitation, list) and limitation and isinstance(limitation[0], str):
        screen.text(limitation[0])
    screen.blank()
    screen.row("Next", f"worksthere plan {_target(target)}", command=True)
    screen.row("Details", f"worksthere scan {_target(target)} --verbose")
    return screen.render()


def render_summary(
    report: Report, *, width: int = 80, color: bool = False, target: str = "."
) -> str:
    status = result_status(report)
    if status is None:
        return render_scan(report, width=width, color=color, target=target)
    return render_result(report, status, width=width, color=color, target=target)


def render_findings(report: Report, *, width: int = 80, color: bool = False) -> str:
    screen = _Screen(width, color)
    ordered = (
        *impact_findings(report),
        *(f for f in report.findings if f.assessment not in ACTIONABLE),
    )
    for finding in ordered:
        label = f"{finding.severity.value.upper()}  {finding.check_id}  {finding.assessment.value}"
        screen.text(label)
        screen.detail(finding.title, 4)
        screen.detail(finding.message, 4)
        if finding.remediation:
            screen.detail("Next: " + finding.remediation, 4)
        for evidence in finding.evidence:
            screen.detail(f"{evidence.source or '(repository)'}: {evidence.summary}", 4)
        screen.lines.append("")
    score = score_report(report)
    screen.text(f"Static readiness: {score.score:g}/{score.denominator:g} points")
    return screen.render()


def _approve_command(
    mode: str, where: str, artifacts: tuple[str, ...], backend: str, digest: str | None
) -> str:
    parts = ["worksthere", "experiment" if mode == "experiment" else "verify", where]
    for artifact in artifacts:
        parts += ["--artifact", shlex.quote(artifact)]
    if backend == "host":
        parts.append("--local")
    parts += ["--approve-plan", digest or "<digest>"]
    return " ".join(parts)


def render_plan(
    plan: VerificationPlan,
    *,
    backend: str = "docker",
    artifacts: tuple[str, ...] = (),
    mode: str = "verify",
    width: int = 80,
    color: bool = False,
    contract: dict[str, JSONValue] | None = None,
    target: str = ".",
    subject: str = "",
    left_out: tuple[str, ...] = (),
    chosen_profile: str | None = None,
) -> str:
    # Suggested commands must work when pasted, so they repeat a profile chosen by hand.
    where = _target(target) + (f" --profile {chosen_profile}" if chosen_profile else "")
    screen = _Screen(width, color)
    screen.heading("plan", subject or plan.profile)
    runs = "2 independent runs" if mode == "experiment" else "1 verification run"
    image_id: str | None = None
    image_ref = ""
    engine: str | None = None
    if backend == "docker":
        from ..verification.engine import container_engine, pull_command
        from ..verification.executor import docker_image_for_plan

        image_ref = docker_image_for_plan(plan)
        image: object = None
        if contract is not None:
            image = contract.get("image_evidence")
            recorded = contract.get("container_engine", "docker")
            engine = str(recorded) if recorded else None
        else:
            engine = container_engine()
            from ..verification.docker_identity import inspect_image

            image = inspect_image(image_ref)
        if isinstance(image, dict):
            image_id = str(image["id"])
    blocked = backend == "docker" and image_id is None
    if blocked:
        missing = "image identity unavailable" if engine else "no Docker or Podman here"
        screen.status(Status("PREVIEW", f"{runs}. Cannot be approved yet: {missing}."))
    else:
        screen.status(Status("PREVIEW", f"{runs}. Nothing has been executed."))
    source = contract.get("source") if contract is not None else None
    if contract is not None and isinstance(source, dict):
        files = source.get("file_count")
        digest = short_digest(source.get("digest", ""))
        origin = "tracked by git" if contract.get("source_mode") == "git" else "from this folder"
        screen.row("source", f"{files} files {origin}, snapshot {digest}")
    _left_out_row(screen, left_out)
    if backend == "docker":
        if image_id is not None:
            screen.row(
                "backend", f"{engine}, image {short_digest(image_id, 19)} (installed, no pull)"
            )
        elif engine is not None:
            screen.row("backend", f"{engine}, image {image_ref} (not installed)")
        else:
            screen.row("backend", "a container, but Docker and Podman are not installed")
    else:
        screen.row("backend", "this computer: temporary folder, empty home, not isolated")
    if plan.runtime is not None:
        used = "" if backend == "docker" else " (this computer's version is used)"
        screen.row("runtime", plan.runtime + used)
    for item in plan.commands:
        label = "prepare" if item.phase.value == "acquisition" else "verify"
        if backend == "docker":
            network = "network on" if item.network_required else "network off"
        else:
            network = "network unrestricted"
        command_text = shlex.join(item.argv)
        cwd = item.command.cwd
        inside = f" in {cwd}" if cwd and cwd != "." else ""
        screen.row(label, f"{command_text}{inside}  [{network}]")
        if item.command.env:
            screen.row("env", "overrides: " + ", ".join(sorted(item.command.env)))
    if mode == "experiment":
        screen.row("compare", ", ".join(artifacts) if artifacts else "none selected yet")
    timeout = max((c.command.timeout_seconds or 600 for c in plan.commands), default=600)
    if backend == "docker":
        from ..verification.executor import DEFAULT_DOCKER_MEMORY, docker_memory_for_plan

        memory = (
            docker_memory_for_plan(plan, DEFAULT_DOCKER_MEMORY)
            .upper()
            .replace("M", " MiB")
            .replace("G", " GiB")
        )
        screen.row("limits", f"1 CPU, {memory}, 128 processes, {timeout:g}s per command")
    else:
        screen.row("limits", f"no memory limit, {timeout:g}s per command")
    screen.row("env", "allowlisted variables only; secret-named variables omitted")
    for limitation in plan.limitations:
        screen.row("note", limitation)
    screen.blank()
    if blocked and engine is None:
        # Offer only what works right now first; installing an engine takes a while.
        local = f"worksthere run {where} --local"
        if mode == "experiment":
            local += " --mode experiment"
            local += "".join(f" --artifact {shlex.quote(item)}" for item in artifacts)
        screen.row("Next", local, command=True)
        screen.row("or", "install Docker or Podman to check it in a separate, clean system")
        return screen.render()
    if blocked:
        screen.row("Next", pull_command(str(engine), image_ref), command=True)
        screen.row("then", f"worksthere plan {where}")
        return screen.render()
    digest_full = contract.get("digest") if contract is not None else None
    if isinstance(digest_full, str):
        screen.row("digest", digest_full)
    if mode == "experiment" and not artifacts:
        screen.row(
            "Next",
            f"worksthere plan {where} --mode experiment --artifact PATH",
            command=True,
        )
    else:
        screen.row(
            "Approve",
            _approve_command(
                mode,
                where,
                artifacts,
                backend,
                digest_full if isinstance(digest_full, str) else None,
            ),
            command=True,
        )
    return screen.render()


def render_receipt_validation(
    path: str,
    *,
    valid: bool,
    errors: tuple[str, ...],
    schema: str | None,
    outcome: str | None,
    source_checked: bool | None,
    width: int = 80,
    color: bool = False,
    run_ids: tuple[str, ...] = (),
) -> str:
    screen = _Screen(width, color)
    screen.heading("receipt validate", truncate_middle(path, max(10, width - 25)))
    if valid:
        screen.status(
            Status("VALID", "Receipt is self-consistent. Authenticity is not established.")
        )
        screen.row("file", path)
        if schema:
            screen.row("schema", schema)
        screen.row("integrity", "SHA-256 matches content; not signed")
        if source_checked is not None:
            screen.row(
                "source", "matches repository" if source_checked else "does NOT match repository"
            )
        if outcome:
            screen.row("outcome", outcome)
        if run_ids:
            screen.row("runs", ", ".join(run_ids))
    else:
        screen.status(Status("INVALID", "Receipt failed validation. Do not rely on it."))
        screen.row("file", path)
        for error in errors[:5]:
            screen.row("error", error)
        if len(errors) > 5:
            screen.row("more", f"{len(errors) - 5} more errors")
    return screen.render()


def render_investigation(
    value: dict[str, JSONValue], *, width: int = 80, color: bool = False, verbose: bool = False
) -> str:
    comparison = value.get("comparison")
    differences = comparison.get("differences") if isinstance(comparison, dict) else None
    count = len(differences) if isinstance(differences, list) else 0
    classification = str(value.get("classification"))
    word = {
        "drift_detected": "DRIFT",
        "matched": "MATCH",
        "reproducible": "MATCH",
        "incomplete": "INCOMPLETE",
    }.get(classification, classification.upper().replace("_", " "))
    screen = _Screen(width, color)
    screen.heading("diff")
    if word == "DRIFT":
        noun = "selected file differs" if count == 1 else "selected files differ"
        sentence = f"{count} {noun} (content). Metadata is not compared."
    elif word == "MATCH":
        sentence = "Selected files are identical."
    else:
        sentence = "The comparison is not conclusive."
    screen.status(Status(word, sentence))
    if isinstance(differences, list):
        for item in differences:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind", "changed"))
            screen.row(
                "changed",
                f"{safe_text(item.get('path'))}  "
                + ("content differs" if kind == "changed" else kind),
            )
            _archive_rows(screen, item)
            diff = item.get("text_diff")
            if isinstance(diff, str):
                body = [
                    line
                    for line in safe_text(diff).splitlines()
                    if not line.startswith(("---", "+++", "@@"))
                ]
                limit = len(body) if verbose else DIFF_LINES
                for line in body[:limit]:
                    screen.detail(truncate_middle(line, max(12, width - 4)), 4)
                if len(body) > limit:
                    screen.detail(f"... {len(body) - limit} more lines (--verbose)", 4)
            if item.get("changed_fields"):
                screen.detail("JSON paths: " + str(item["changed_fields"]), 4)
            if isinstance(item.get("archive_diff"), dict) and verbose:
                from ..models import dumps_json

                screen.detail(dumps_json(item["archive_diff"], indent=None), 4)
            if verbose or not diff:
                before, after = item.get("before_sha256"), item.get("after_sha256")
                if before or after:
                    n = 64 if verbose else 12
                    screen.row("sha256", f"{short_digest(before, n)} -> {short_digest(after, n)}")
            if item.get("explanation_limit"):
                screen.row("limit", item["explanation_limit"])
    if isinstance(comparison, dict) and comparison.get("differences_truncated"):
        screen.row("note", f"explanation truncated: {comparison.get('difference_count')} changes")
    screen.row("limits", str(value.get("limitations", "")))
    return screen.render()


def render_receipt_comparison(
    comparison: object, first: str, second: str, *, width: int = 80, color: bool = False
) -> str:
    """Summarize ``ReceiptComparison`` without implying what caused a change."""

    screen = _Screen(width, color)
    screen.heading("receipt compare")
    changed = tuple(getattr(comparison, "changed", ()))
    if changed:
        sentence = f"{len(changed)} categories differ. Differences are not explained here."
        screen.status(Status("CHANGED", sentence))
    else:
        screen.status(Status("EQUAL", "No differences outside timestamps."))
    screen.row("first", first)
    screen.row("second", second)
    for category in changed:
        screen.row("changed", category)
    inputs = tuple(getattr(comparison, "input_changes", ()))
    if inputs:
        screen.row("inputs", "; ".join(inputs))
    summary = getattr(comparison, "recheck_summary", "")
    if summary and getattr(comparison, "comparable", False):
        screen.row("recheck", summary)
        if changed:
            screen.row("note", "a changed outcome does not establish what caused it")
    elif summary and changed:
        reasons = tuple(getattr(comparison, "compatibility_reasons", ()))
        screen.row("recheck", "; ".join(reasons) if reasons else summary)
    return screen.render()
