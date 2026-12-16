"""Read-only command-line interface for WorksThere.

Exit codes are stable API:

* ``0`` — no policy finding meets ``--fail-on``;
* ``1`` — a policy finding meets ``--fail-on`` or verification does not pass;
* ``2`` — usage or input/path error;
* ``3`` — unexpected internal error;
* ``130`` — interrupted by the user.

The default policy threshold is ``high``.  ``scan`` performs only bounded
filesystem reads through the existing discovery, fingerprint, and static
check APIs.  It does not execute repository-controlled commands and does not
create verification runs or evidence receipts.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, NoReturn, Protocol, Sequence, cast

from . import __version__
from .application.contracts import (
    FrozenPlan,
    current_variation,
    execution_contract,
    freeze_plan,
    launch_environment_for,
)
from .application.events import EventSink
from .application.scan import scan_repository
from .application.storage import atomic_write, validate_output_paths
from .models import Assessment, Finding, JSONValue, Report, ResultState, Severity, dumps_json
from .receipts import (
    ReceiptFormatError,
    build_receipt,
    compare_receipts,
    load_receipt,
    validate_receipt,
)
from .reporting import render_json, render_markdown, render_terminal, sorted_findings
from .scoring import score_report
from .terminal.render import render_plan, render_summary
from .terminal.style import color_enabled, safe_text, terminal_width
from .verification import (
    ExperimentResult,
    ExperimentStatus,
    ProfileError,
    execute_plan,
    run_experiment,
    select_artifacts,
)
from .verification.workspace import WorkspaceError
from .welcome import render_welcome

VERSION: Final[str] = __version__
DEFAULT_FAIL_ON: Final[Severity] = Severity.HIGH


def _profile_choices() -> tuple[str, ...]:
    from .verification.profiles import all_profiles

    return tuple(sorted({name for spec in all_profiles() for name in (spec.name, *spec.aliases)}))


PROFILE_CHOICES: Final[tuple[str, ...]] = _profile_choices()


def _profile_help() -> str:
    from .verification.profiles import all_profiles

    return (
        "verification profile: "
        + ", ".join(spec.name for spec in all_profiles())
        + " (omit to auto-detect from lockfiles; see `worksthere profiles`)"
    )


PROFILE_HELP: Final[str] = _profile_help()

_SEVERITY_ORDER: Final[dict[Severity, int]] = {
    Severity.INFO: 0,
    Severity.LOW: 1,
    Severity.MEDIUM: 2,
    Severity.HIGH: 3,
    Severity.CRITICAL: 4,
}
_POLICY_ASSESSMENTS: Final[frozenset[Assessment]] = frozenset(
    {Assessment.FAIL, Assessment.WARN, Assessment.ERROR, Assessment.BLOCKED}
)


class _UsageError(Exception):
    """Internal argparse signal converted into the documented exit code."""


class _ParserExit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__()
        self.status = status


class _ReconfigurableStream(Protocol):
    def reconfigure(self, *, encoding: str) -> object:
        """Set the stream encoding when the runtime supports it."""


def _ensure_utf8_stdout() -> None:
    """Keep structured stdout UTF-8 on native Windows and redirected streams."""

    stream = cast(object, sys.stdout)
    if not hasattr(stream, "reconfigure"):
        return
    try:
        cast(_ReconfigurableStream, stream).reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        return


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if message:
            self._print_message(message, sys.stderr if status else sys.stdout)
        raise _ParserExit(status)


class _LocalAction(argparse.Action):
    """``--local`` is the short, plain name for the host backend and its consent."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        namespace.backend = "host"
        namespace.allow_host_exec = True


def _add_backend_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--local",
        action=_LocalAction,
        nargs=0,
        default=argparse.SUPPRESS,
        help=(
            "run on this computer from a temporary folder with an empty home, without a "
            "container; the project's commands are not isolated"
        ),
    )
    group.add_argument(
        "--backend",
        choices=("docker", "host"),
        default="docker",
        help=(
            "docker: a container, using Docker or Podman (default); "
            "host: this computer, requires --allow-host-exec"
        ),
    )


def _argument_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="worksthere",
        description="Inspect workflows, run independent experiments, and explain output drift.",
    )
    parser.add_argument("--version", action="version", version=f"worksthere {VERSION}")
    subparsers = parser.add_subparsers(dest="command")
    scan = subparsers.add_parser("scan", help="inspect a repository without executing it")
    scan.add_argument(
        "path", nargs="?", default=".", metavar="PATH", help="repository directory to inspect"
    )
    scan.add_argument(
        "--format",
        choices=("terminal", "json", "markdown"),
        default="terminal",
        help="report format (default: terminal)",
    )
    scan.add_argument("--output", metavar="FILE", help="write the report to FILE")
    scan.add_argument(
        "--fail-on",
        choices=tuple(severity.value for severity in Severity),
        default=DEFAULT_FAIL_ON.value,
        help="exit 1 for policy findings at or above this severity (default: high)",
    )
    verify = subparsers.add_parser(
        "verify", help="plan and optionally execute approved clean-room commands"
    )
    verify.add_argument(
        "path", nargs="?", default=".", metavar="PATH", help="repository directory to verify"
    )
    verify.add_argument(
        "--profile",
        choices=PROFILE_CHOICES,
        metavar="PROFILE",
        help=PROFILE_HELP,
    )
    _add_backend_options(verify)
    verify.add_argument(
        "--approve",
        action="store_true",
        help=(
            "authorize the fresh plan generated by this invocation; use "
            "--approve-plan to bind prior review"
        ),
    )
    verify.add_argument(
        "--allow-host-exec",
        action="store_true",
        help="explicitly accept residual host-execution risk when --backend host is selected",
    )
    verify.add_argument("--receipt", metavar="FILE", help="write the evidence receipt to FILE")
    verify.add_argument("--output", metavar="FILE", help="write the verification report to FILE")
    verify.add_argument(
        "--format",
        choices=("terminal", "json", "markdown"),
        default="terminal",
        help="report format (default: terminal)",
    )
    verify.add_argument(
        "--fail-on",
        choices=tuple(severity.value for severity in Severity),
        default=DEFAULT_FAIL_ON.value,
        help="exit 1 for policy findings at or above this severity (default: high)",
    )
    experiment = subparsers.add_parser(
        "experiment", help="run the approved verification profile twice and compare evidence"
    )
    experiment.add_argument(
        "path", nargs="?", default=".", metavar="PATH", help="repository directory to experiment"
    )
    experiment.add_argument(
        "--profile",
        choices=PROFILE_CHOICES,
        metavar="PROFILE",
        help=PROFILE_HELP,
    )
    _add_backend_options(experiment)
    experiment.add_argument(
        "--allow-host-exec",
        action="store_true",
        help="explicitly accept residual host-execution risk when --backend host is selected",
    )
    experiment.add_argument(
        "--artifact",
        action="append",
        default=[],
        metavar="PATH",
        help="workspace-relative artifact file or directory to compare; may be repeated",
    )
    experiment.add_argument(
        "--approve",
        action="store_true",
        help=(
            "authorize both runs of this invocation's fresh plan; use "
            "--approve-plan to bind prior review"
        ),
    )
    experiment.add_argument(
        "--receipt", metavar="FILE", help="write the experiment receipt to FILE"
    )
    experiment.add_argument("--output", metavar="FILE", help="write the experiment report to FILE")
    for command_parser in (verify, experiment):
        command_parser.add_argument(
            "--approve-plan",
            metavar="DIGEST",
            help="approve only the exact execution contract digest from plan or preview",
        )
    experiment.add_argument(
        "--format",
        choices=("terminal", "json", "markdown"),
        default="terminal",
        help="report format (default: terminal)",
    )
    experiment.add_argument(
        "--fail-on",
        choices=tuple(severity.value for severity in Severity),
        default=DEFAULT_FAIL_ON.value,
        help="exit 1 for policy findings at or above this severity (default: high)",
    )
    plan = subparsers.add_parser("plan", help="review a frozen plan without executing target code")
    plan.add_argument("path", nargs="?", default=".")
    plan.add_argument("--profile", choices=PROFILE_CHOICES)
    _add_backend_options(plan)
    plan.add_argument("--mode", choices=("verify", "experiment"), default="verify")
    plan.add_argument("--artifact", action="append", default=[])
    plan.add_argument("--format", choices=("terminal", "json"), default="terminal")
    plan.add_argument("--output")
    run = subparsers.add_parser("run", help="guided plan review and execution")
    for flag in ("--profile",):
        run.add_argument(flag, choices=PROFILE_CHOICES)
    run.add_argument("path", nargs="?", default=".")
    _add_backend_options(run)
    run.add_argument("--mode", choices=("verify", "experiment"), default="verify")
    run.add_argument("--artifact", action="append", default=[])
    run.add_argument("--approve", action="store_true")
    run.add_argument("--approve-plan", metavar="DIGEST")
    run.add_argument("--allow-host-exec", action="store_true")
    run.add_argument("--receipt")
    run.add_argument("--format", choices=("terminal", "json", "markdown"), default="terminal")
    run.add_argument("--output")
    run.add_argument("--fail-on", choices=tuple(s.value for s in Severity), default="high")
    for varied_command in (experiment, plan, run):
        varied_command.add_argument(
            "--vary",
            default="none",
            metavar="FACTORS",
            help=(
                "vary the second run's environment (docker only): comma list of "
                "tz, locale, hostname, path, cpus, mtime; or all / none (default)"
            ),
        )
        varied_command.add_argument(
            "--attribute",
            action="store_true",
            help="after a drift under --vary, run extra controls to name the responsible factor",
        )
    for resource_command in (verify, experiment, plan, run):
        resource_command.add_argument(
            "--docker-cpus", metavar="N", help="CPUs per container (default 1)"
        )
        resource_command.add_argument(
            "--timeout",
            type=float,
            metavar="SECONDS",
            help="time limit per planned command (default 600)",
        )
        resource_command.add_argument(
            "--docker-memory", metavar="SIZE", help="memory per container, e.g. 4g (default 512m)"
        )
    for planned_command in (verify, experiment, plan, run):
        planned_command.add_argument(
            "--skip-tests",
            action="store_true",
            help="plan only dependency acquisition and the build, not the project's test suite",
        )
    shell = subparsers.add_parser("shell", help="open the interactive terminal workspace")
    shell.add_argument("path", nargs="?", default=".")
    for target in (parser, scan, verify, experiment, plan, run, shell):
        target.add_argument(
            "--plain",
            action="store_true",
            default=argparse.SUPPRESS,
            help="print text without styling",
        )
        target.add_argument(
            "--color",
            choices=("auto", "always", "never"),
            default=argparse.SUPPRESS,
            help="use the accent color: auto, always or never (NO_COLOR always wins)",
        )
        target.add_argument(
            "--verbose",
            action="store_true",
            default=argparse.SUPPRESS,
            help="print the full report instead of the summary",
        )
        target.add_argument(
            "--no-interactive",
            action="store_true",
            default=argparse.SUPPRESS,
            help="never open the interactive prompt",
        )
    for target in (scan, verify, experiment, run):
        target.add_argument(
            "--detailed-exit-codes",
            action="store_true",
            help=(
                "distinguish verification failure (4), drift (5), incomplete (6), "
                "blocked (7), timeout (8), awaiting approval (9)"
            ),
        )
    receipts = subparsers.add_parser("receipt", help="validate or compare evidence receipts")
    receipt_commands = receipts.add_subparsers(dest="receipt_command")
    validate = receipt_commands.add_parser(
        "validate", help="check a receipt is self-consistent (not proof of authenticity)"
    )
    validate.add_argument("path", metavar="FILE")
    validate.add_argument("--repository", metavar="PATH", help="also compare repository content")
    compare = receipt_commands.add_parser("compare", help="compare two receipts")
    compare.add_argument("first", metavar="FIRST")
    compare.add_argument("second", metavar="SECOND")
    for target in (validate, compare):
        target.add_argument(
            "--format", choices=("terminal", "json", "markdown"), default="terminal"
        )
        target.add_argument("--output")
    diff = subparsers.add_parser(
        "diff", help="inspect retained receipt differences or selected live artifacts"
    )
    diff.add_argument("first", metavar="RECEIPT_OR_DIRECTORY")
    diff.add_argument("second", nargs="?", metavar="DIRECTORY")
    diff.add_argument("--artifact", action="append", default=[])
    diff.add_argument("--format", choices=("terminal", "json", "markdown"), default="terminal")
    diff.add_argument("--output")
    diff.add_argument(
        "--verbose",
        action="store_true",
        help="show full hashes and every retained diff line",
    )
    diff.add_argument(
        "--deep",
        action="store_true",
        help="run optional diffoscope on two explicit files (host processing)",
    )
    doctor = subparsers.add_parser("doctor", help="show installed local and optional capabilities")
    doctor.add_argument("--format", choices=("terminal", "json"), default="terminal")
    export = subparsers.add_parser(
        "export",
        help="convert an experiment receipt to result JSON, SARIF, SLSA provenance or CycloneDX",
    )
    export.add_argument("path", metavar="RECEIPT", help="receipt written by --receipt")
    export.add_argument(
        "--format",
        choices=("result", "sarif", "slsa", "cyclonedx", "badge", "comment"),
        default="result",
        help=(
            "result (default): compact verdict for CI and agents; badge: shields.io "
            "endpoint JSON; comment: pull-request markdown"
        ),
    )
    export.add_argument(
        "--repository",
        metavar="PATH",
        help="source checkout; lets cyclonedx list locked dependencies from its lockfiles",
    )
    export.add_argument("--output", metavar="FILE")
    pull = subparsers.add_parser(
        "pull", help="download the image the plan for PATH will run in (Docker or Podman)"
    )
    pull.add_argument("path", nargs="?", default=".")
    pull.add_argument("--profile", choices=PROFILE_CHOICES, metavar="PROFILE")
    profiles = subparsers.add_parser("profiles", help="list the verification profiles")
    profiles.add_argument("--format", choices=("terminal", "json"), default="terminal")
    return parser


def build_report(repository: Path) -> Report:
    """Named alias for :func:`scan_repository`."""

    return scan_repository(repository)


def _render(
    report: Report,
    output_format: str,
    *,
    verbose: bool = False,
    color: str = "auto",
    plain: bool = False,
    target: str = ".",
) -> str:
    score = score_report(report)
    if output_format == "json":
        return render_json(report, score)
    if output_format == "markdown":
        return render_markdown(report, score)
    if verbose:
        return safe_text(render_terminal(report, score))
    return render_summary(
        report,
        width=terminal_width(sys.stdout),
        color=not plain and color_enabled(sys.stdout, color),
        target=target,
    )


def policy_findings(report: Report, fail_on: Severity) -> tuple[Finding, ...]:
    """Return actionable findings at or above the selected policy threshold."""

    threshold = _SEVERITY_ORDER[fail_on]
    return tuple(
        finding
        for finding in sorted_findings(report.findings)
        if finding.assessment in _POLICY_ASSESSMENTS
        and _SEVERITY_ORDER[finding.severity] >= threshold
    )


def _write_or_print(rendered: str, output: str | None) -> None:
    if output is None:
        _ensure_utf8_stdout()
        sys.stdout.write(rendered)
        return
    atomic_write(Path(output), rendered)


def _show_plan(
    frozen: FrozenPlan,
    contract: dict[str, JSONValue],
    *,
    approved: bool,
    backend: str,
    mode: str,
    artifacts: tuple[str, ...] = (),
    target: Path,
    profile: str | None,
) -> None:
    """Display every proposed command before an execution decision."""

    sys.stderr.write(
        render_plan(
            frozen.plan,
            backend=backend,
            mode=mode,
            artifacts=artifacts,
            contract=contract,
            width=terminal_width(sys.stderr),
            target=str(target),
            subject=frozen.repository.name,
            left_out=frozen.left_out,
            chosen_profile=profile,
        )
    )
    print("  approval    " + ("granted" if approved else "required"), file=sys.stderr)


def _validate_approval(contract: dict[str, JSONValue], digest: str | None) -> None:
    if digest is not None and digest != contract["digest"]:
        raise ValueError(
            "Approval does not match the current operation; generate and review a fresh plan."
        )


def _docker_options(contract: dict[str, JSONValue]) -> dict[str, Any]:
    options: dict[str, Any] = {}
    limits = contract.get("docker_limits")
    if isinstance(limits, dict):
        options["docker_cpus"] = str(limits["cpus"])
        options["docker_memory"] = str(limits["memory"])
    evidence = contract.get("image_evidence")
    if isinstance(evidence, dict):
        options.update({"docker_image": evidence["id"], "docker_evidence": evidence})
    return options


def _preview_report(static: Report, contract: dict[str, JSONValue]) -> Report:
    summary: dict[str, JSONValue] = {
        **static.summary,
        "outcome": "plan_only",
        "operational_exit_code": 1,
        "detailed_operational_exit_code": 7,
        "workflow_state": "plan_only",
        "approval_status": "awaiting_approval",
        "execution_started": False,
        "verification_status": "not_verified",
        "verification_profile": cast(dict[str, JSONValue], contract["plan"])["profile"],
        "execution_contract": contract,
        "preview_exit_code": 1,
        "receipt_path": None,
    }
    if contract["mode"] == "experiment":
        summary.update(
            {
                "experiment_status": ExperimentStatus.PLAN_ONLY,
                "experiment_run_count": 0,
                "experiment_run_outcomes": [],
                "experiment_runs_passed": 0,
                "experiment_runs_failed": 0,
                "experiment_comparison_valid": False,
                "reproducibility_established": False,
                "experiment_exit_code": 1,
            }
        )
    report = replace(
        static,
        state=ResultState.NOT_VERIFIED,
        assessment=Assessment.INFO,
        verification_runs=(),
        evidence_receipt=None,
        summary=summary,
    )
    return replace(
        report, summary={**report.summary, "score_summary": score_report(report).to_dict()}
    )


def _experiment_verification_status(experiment: ExperimentResult) -> str:
    """Summarize command execution without conflating it with reproducibility."""

    results = getattr(experiment, "results", ())
    statuses = tuple(result.status.value for result in results)
    if len(statuses) == 2 and all(status == "pass" for status in statuses):
        return "pass"
    if "fail" in statuses:
        return "fail"
    return "not_verified"


def _experiment_run_summary(experiment: ExperimentResult) -> list[JSONValue]:
    """Expose compact, machine-readable per-run outcomes in report summaries."""

    summaries: list[JSONValue] = []
    for result in getattr(experiment, "results", ()):
        summaries.append(
            {
                "run_id": result.run.run_id,
                "status": result.status.value,
                "state": result.run.state.value,
                "passed": result.status.value == "pass",
                "failed": result.status.value == "fail",
            }
        )
    return summaries


def verify_repository(
    repository: Path,
    *,
    profile: str | None,
    backend: str,
    approved: bool,
    allow_host_exec: bool,
    receipt_path: str | None,
    frozen: FrozenPlan | None = None,
    event_sink: EventSink | None = None,
    cancellation: threading.Event | None = None,
    show_plan: bool = True,
    reviewed_contract: dict[str, JSONValue] | None = None,
    approval_digest: str | None = None,
) -> Report:
    """Build a static report, show a plan, and execute only with explicit consent."""

    if frozen is None:
        with freeze_plan(repository, profile) as captured:
            return verify_repository(
                repository,
                profile=profile,
                backend=backend,
                approved=approved,
                allow_host_exec=allow_host_exec,
                receipt_path=receipt_path,
                frozen=captured,
                event_sink=event_sink,
                cancellation=cancellation,
                show_plan=show_plan,
                reviewed_contract=reviewed_contract,
                approval_digest=approval_digest,
            )
    static_report = scan_repository(repository)
    if repository.expanduser().resolve(strict=True) != frozen.repository:
        raise ValueError("Reviewed repository identity changed; review a fresh plan.")
    plan = frozen.plan
    frozen.validate()
    launch_environment = launch_environment_for(frozen.repository, backend)
    contract = execution_contract(
        frozen, backend=backend, mode="verify", launch_environment=launch_environment
    )
    if show_plan:
        _show_plan(
            frozen,
            contract,
            approved=approved,
            backend=backend,
            mode="verify",
            target=repository,
            profile=profile,
        )
    validate_output_paths(repository, receipt_path)
    _validate_approval(contract, approval_digest)
    if reviewed_contract is not None and contract != reviewed_contract:
        raise ValueError("Execution settings changed after review; review a fresh plan.")
    if show_plan:
        if approved and approval_digest is None and reviewed_contract is None:
            print(
                "  --approve authorizes this invocation; it does not bind an earlier preview.",
                file=sys.stderr,
            )
    if not approved:
        return _preview_report(static_report, contract)
    result = execute_plan(
        plan,
        approved=approved,
        allow_host_exec=allow_host_exec,
        backend=backend,
        workspace_source=frozen.workspace,
        event_sink=event_sink,
        cancellation=cancellation,
        launch_environment=launch_environment,
        **_docker_options(contract),
    )
    from .fingerprint import fingerprint_repository

    source_unchanged = fingerprint_repository(repository) == frozen.source
    from .application.contracts import source_metadata_digest

    try:
        source_unchanged = (
            source_unchanged and source_metadata_digest(repository) == frozen.metadata_digest
        )
    except (OSError, ValueError):
        source_unchanged = False
    if not source_unchanged:
        from .verification.executor import VerificationStatus

        result = replace(
            result,
            status=VerificationStatus.INFRA_ERROR,
            run=replace(
                result.run, state=ResultState.NOT_VERIFIED, error="Source changed during execution."
            ),
        )
    receipt = build_receipt(
        repository,
        plan=plan,
        result=result,
        findings=static_report.findings,
        content_fingerprint=frozen.source,
        reviewed_contract=contract,
    )
    if receipt_path is not None:
        validate_output_paths(repository, receipt_path)
        atomic_write(Path(receipt_path), receipt.to_json(indent=2) + "\n")
    if result.status.value == "pass":
        state = ResultState.VERIFIED_PASS
        assessment = Assessment.PASS
    elif result.status.value == "fail":
        state = ResultState.VERIFIED_FAIL
        assessment = Assessment.FAIL
    elif result.status.value in {
        "blocked",
        "denied",
        "timeout",
        "prepared",
        "canceled",
        "acquisition_failed",
    }:
        state = ResultState.NOT_VERIFIED
        assessment = Assessment.BLOCKED
    else:
        state = ResultState.NOT_VERIFIED
        assessment = Assessment.ERROR
    summary: dict[str, JSONValue] = dict(static_report.summary)
    summary.update(
        {
            "verification_profile": plan.profile,
            "verification_status": result.status.value,
            "workflow_state": "execution_result",
            "approval_status": "granted",
            "execution_started": bool(result.commands),
            "source_unchanged": source_unchanged,
            "workflow_canceled": result.status.value == "canceled",
            "verification_limitations": cast(JSONValue, list(result.limitations)),
            "source_left_out": cast(JSONValue, list(frozen.left_out)),
            "receipt_id": receipt.receipt_id,
            "receipt_path": receipt_path,
        }
    )
    final_report = replace(
        static_report,
        state=state,
        assessment=assessment,
        verification_runs=(result.run,),
        evidence_receipt=receipt,
        summary=summary,
    )
    from .application.outcomes import outcome_summary

    return replace(
        final_report,
        summary={
            **final_report.summary,
            "score_summary": score_report(final_report).to_dict(),
            **outcome_summary(final_report),
        },
    )


def experiment_repository(
    repository: Path,
    *,
    profile: str | None,
    backend: str,
    approved: bool,
    allow_host_exec: bool,
    artifact_paths: tuple[str, ...],
    receipt_path: str | None,
    frozen: FrozenPlan | None = None,
    event_sink: EventSink | None = None,
    cancellation: threading.Event | None = None,
    show_plan: bool = True,
    reviewed_contract: dict[str, JSONValue] | None = None,
    approval_digest: str | None = None,
) -> Report:
    """Build a static report and run the selected verification plan twice."""

    if frozen is None:
        with freeze_plan(repository, profile) as captured:
            return experiment_repository(
                repository,
                profile=profile,
                backend=backend,
                approved=approved,
                allow_host_exec=allow_host_exec,
                artifact_paths=artifact_paths,
                receipt_path=receipt_path,
                frozen=captured,
                event_sink=event_sink,
                cancellation=cancellation,
                show_plan=show_plan,
                reviewed_contract=reviewed_contract,
                approval_digest=approval_digest,
            )
    static_report = scan_repository(repository)
    if repository.expanduser().resolve(strict=True) != frozen.repository:
        raise ValueError("Reviewed repository identity changed; review a fresh plan.")
    frozen.validate()
    from .verification.artifacts import normalize_artifact_paths

    artifact_paths = normalize_artifact_paths(
        select_artifacts(frozen.plan.profile, artifact_paths, frozen.workspace)
    )
    launch_environment = launch_environment_for(frozen.repository, backend)
    contract = execution_contract(
        frozen,
        backend=backend,
        mode="experiment",
        artifacts=artifact_paths,
        launch_environment=launch_environment,
    )
    if show_plan:
        _show_plan(
            frozen,
            contract,
            approved=approved,
            backend=backend,
            mode="experiment",
            artifacts=artifact_paths,
            target=repository,
            profile=profile,
        )
    validate_output_paths(repository, receipt_path, artifacts=artifact_paths)
    _validate_approval(contract, approval_digest)
    if reviewed_contract is not None and contract != reviewed_contract:
        raise ValueError("Execution settings changed after review; review a fresh plan.")
    if show_plan:
        if approved and approval_digest is None and reviewed_contract is None:
            print(
                "  --approve authorizes this invocation; it does not bind an earlier preview.",
                file=sys.stderr,
            )
    if not approved:
        return _preview_report(static_report, contract)
    if not artifact_paths:
        # Running twice with nothing to compare can only end as incomplete evidence.
        raise ValueError("Select outputs with --artifact PATH before running an experiment.")
    experiment = run_experiment(
        repository,
        profile=profile,
        backend=backend,
        approved=approved,
        artifact_paths=artifact_paths,
        allow_host_exec=allow_host_exec,
        reviewed_plan=frozen.plan,
        workspace_source=frozen.workspace,
        source_fingerprint=frozen.source,
        event_sink=event_sink,
        variation_factors=current_variation()[0],
        attribute=current_variation()[1],
        executor_options={
            "cancellation": cancellation,
            "launch_environment": launch_environment,
            **_docker_options(contract),
        },
    )
    from .application.contracts import source_metadata_digest

    try:
        permissions_unchanged = source_metadata_digest(repository) == frozen.metadata_digest
    except (OSError, ValueError):
        permissions_unchanged = False
    if not permissions_unchanged:
        experiment = replace(
            experiment,
            classification=ExperimentStatus.COMPARISON_INVALID,
            comparison={**experiment.comparison, "reason": "source_permissions_changed"},
            limitations=(
                *experiment.limitations,
                "Source permissions changed during the experiment.",
            ),
        )
    execution_limitations = tuple(
        limitation for result in experiment.results for limitation in result.limitations
    )
    receipt = build_receipt(
        repository,
        plan=experiment.plan,
        verification_runs=experiment.runs,
        evidence=experiment.evidence,
        findings=static_report.findings,
        limitations=(*experiment.limitations, *execution_limitations),
        content_fingerprint=experiment.source_fingerprint,
        experiment=experiment.to_receipt_details(),
        reviewed_contract=contract,
    )
    if receipt_path is not None:
        validate_output_paths(repository, receipt_path, artifacts=artifact_paths)
        atomic_write(Path(receipt_path), receipt.to_json(indent=2) + "\n")

    verification_status = _experiment_verification_status(experiment)
    comparison_valid = experiment.classification not in {
        ExperimentStatus.INFRASTRUCTURE_FAILURE,
        ExperimentStatus.COMPARISON_INVALID,
        ExperimentStatus.INCOMPLETE,
    }
    reproducibility_established = experiment.classification == ExperimentStatus.REPRODUCIBLE

    if experiment.classification == ExperimentStatus.REPRODUCIBLE:
        state = ResultState.VERIFIED_PASS
        assessment = Assessment.PASS
    elif experiment.classification in {
        ExperimentStatus.DRIFT_DETECTED,
        ExperimentStatus.PASS_FAIL_DISAGREEMENT,
        ExperimentStatus.BOTH_FAILED,
    }:
        state = ResultState.VERIFIED_FAIL
        assessment = Assessment.FAIL
    elif experiment.classification == ExperimentStatus.INFRASTRUCTURE_FAILURE:
        state = ResultState.NOT_VERIFIED
        assessment = Assessment.BLOCKED
    else:
        state = ResultState.NOT_VERIFIED
        assessment = Assessment.ERROR

    summary: dict[str, JSONValue] = dict(static_report.summary)
    summary.update(
        {
            "verification_profile": experiment.profile,
            "source_left_out": cast(JSONValue, list(frozen.left_out)),
            "verification_status": verification_status,
            "workflow_state": "execution_result",
            "approval_status": "granted",
            "execution_started": any(result.commands for result in experiment.results),
            "workflow_canceled": any(
                result.status.value == "canceled" for result in experiment.results
            ),
            "experiment_status": experiment.classification,
            "experiment_mode": "two-run",
            "experiment_ecosystem": experiment.plan.ecosystem.value,
            "experiment_backend": experiment.backend,
            "experiment_run_count": len(experiment.results),
            "experiment_source_fingerprint": experiment.source_fingerprint.to_dict(),
            "experiment_plan_fingerprint": experiment.plan_fingerprint,
            "experiment_comparison": experiment.comparison,
            "experiment_limitations": list((*experiment.limitations, *execution_limitations)),
            "experiment_run_outcomes": _experiment_run_summary(experiment),
            "experiment_runs_passed": sum(
                result.status.value == "pass" for result in experiment.results
            ),
            "experiment_runs_failed": sum(
                result.status.value == "fail" for result in experiment.results
            ),
            "experiment_comparison_valid": comparison_valid,
            "reproducibility_established": reproducibility_established,
            "experiment_exit_code": 0 if reproducibility_established else 1,
            "receipt_id": receipt.receipt_id,
            "receipt_path": receipt_path,
        }
    )
    final_report = replace(
        static_report,
        state=state,
        assessment=assessment,
        verification_runs=experiment.runs,
        evidence_receipt=receipt,
        summary=summary,
    )
    from .application.outcomes import outcome_summary

    return replace(
        final_report,
        summary={
            **final_report.summary,
            "score_summary": score_report(final_report).to_dict(),
            **outcome_summary(final_report),
        },
    )


def _receipt_command(arguments: argparse.Namespace) -> int:
    from .models import to_json_dict

    def output(value: object, text: str) -> None:
        rendered = (
            dumps_json(value, indent=2) + "\n"
            if arguments.format == "json"
            else (
                "```text\n" + safe_text(text).replace("```", "'''") + "```\n"
                if arguments.format == "markdown"
                else safe_text(text)
            )
        )
        _write_or_print(rendered, arguments.output)

    try:
        if arguments.receipt_command == "validate":
            receipt = load_receipt(Path(arguments.path))
            validation = validate_receipt(
                receipt,
                repository=Path(arguments.repository) if arguments.repository else None,
            )
            from .terminal.render import render_receipt_validation

            experiment_details = receipt.integrity.details.get("experiment")
            screen = render_receipt_validation(
                arguments.path,
                valid=validation.valid,
                errors=validation.errors,
                schema=receipt.schema_version,
                outcome=(
                    str(experiment_details.get("classification"))
                    if isinstance(experiment_details, dict)
                    else None
                ),
                source_checked=(validation.content_matches if arguments.repository else None),
                run_ids=tuple(run.run_id for run in receipt.verification_runs),
                width=terminal_width(sys.stdout),
            )
            output(to_json_dict(validation), screen)
            return 0 if validation.valid else 1
        if arguments.receipt_command == "compare":
            first = load_receipt(Path(arguments.first))
            second = load_receipt(Path(arguments.second))
            for label, receipt in (("first", first), ("second", second)):
                validation = validate_receipt(receipt)
                if not validation.valid:
                    raise ReceiptFormatError(
                        f"{label} receipt integrity is invalid: " + "; ".join(validation.errors)
                    )
            comparison = compare_receipts(first, second)
            from .terminal.render import render_receipt_comparison

            text = render_receipt_comparison(
                comparison,
                arguments.first,
                arguments.second,
                width=terminal_width(sys.stdout),
            )
            output(to_json_dict(comparison), text)
            return 1 if comparison.has_changes else 0
    except (ReceiptFormatError, OSError, ValueError) as error:
        print(f"worksthere: receipt error: {error}", file=sys.stderr)
        return 2
    print("worksthere: error: receipt validate or compare is required", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return one of the documented stable exit codes."""

    from .verification.engine import refuse_planted_programs

    refuse_planted_programs()
    parser = _argument_parser()
    try:
        arguments = parser.parse_args(argv)
    except _ParserExit as signal:
        return signal.status
    except _UsageError as error:
        parser.print_usage(sys.stderr)
        print(f"worksthere: error: {error}", file=sys.stderr)
        return 2
    from .application.contracts import set_include_tests

    set_include_tests(not getattr(arguments, "skip_tests", False))
    from .application.contracts import set_variation
    from .verification.variation import VariationError, parse_factors

    try:
        factors = parse_factors(getattr(arguments, "vary", "none"))
    except VariationError as error:
        parser.print_usage(sys.stderr)
        print(f"worksthere: error: {error}", file=sys.stderr)
        return 2
    if factors and getattr(arguments, "backend", "docker") != "docker":
        print("worksthere: error: --vary requires --backend docker", file=sys.stderr)
        return 2
    set_variation(factors, getattr(arguments, "attribute", False))
    from .application.contracts import set_resources

    cpus = getattr(arguments, "docker_cpus", None)
    memory = getattr(arguments, "docker_memory", None)
    if (cpus is not None and not re.fullmatch(r"[0-9]+(\.[0-9]+)?", cpus)) or (
        memory is not None and not re.fullmatch(r"[1-9][0-9]{0,5}[mMgG]", memory)
    ):
        print("worksthere: error: --docker-cpus N and --docker-memory like 4g", file=sys.stderr)
        return 2
    set_resources(cpus, memory)
    from .application.contracts import set_timeout

    limit = getattr(arguments, "timeout", None)
    if limit is not None and not 0 < limit <= 86400:
        print("worksthere: error: --timeout must be between 1 and 86400 seconds", file=sys.stderr)
        return 2
    set_timeout(limit)

    if arguments.command == "shell":
        interactive = (
            sys.stdin.isatty()
            and sys.stdout.isatty()
            and os.environ.get("TERM", "").lower() != "dumb"
            and not getattr(arguments, "no_interactive", False)
        )
        if interactive:
            from .terminal.session import launch_session

            return launch_session(
                Path(getattr(arguments, "path", ".")),
                plain=getattr(arguments, "plain", False),
                color=getattr(arguments, "color", "auto"),
            )
        print(
            "worksthere shell requires a terminal; use scan or plan for scripts.",
            file=sys.stderr,
        )
        return 2

    if arguments.command is None:
        plain = getattr(arguments, "plain", False)
        sys.stdout.write(
            render_welcome(
                VERSION,
                stream=sys.stdout,
                color=not plain and color_enabled(sys.stdout, getattr(arguments, "color", "auto")),
                plain=plain,
            )
        )
        return 0

    if arguments.command == "receipt":
        return _receipt_command(arguments)
    if arguments.command not in {
        "scan",
        "verify",
        "experiment",
        "plan",
        "run",
        "diff",
        "doctor",
        "profiles",
        "export",
        "pull",
    }:
        parser.print_usage(sys.stderr)
        print("worksthere: error: a command is required", file=sys.stderr)
        return 2

    try:
        if arguments.command == "diff":
            from .investigation import live_diff, receipt_diff, render_investigation

            if arguments.deep:
                from .integrations import deep_diff

                if arguments.second is None or arguments.artifact:
                    raise ValueError("Use diff FIRST_FILE SECOND_FILE --deep without --artifact.")
                deep = deep_diff(Path(arguments.first), Path(arguments.second))
                value: dict[str, JSONValue] = {
                    "classification": deep.get("status"),
                    "comparison": deep,
                }
                _write_or_print(
                    dumps_json(value, indent=2) + "\n"
                    if arguments.format == "json"
                    else safe_text(
                        str(deep.get("output") or deep.get("reason") or deep.get("diagnostic"))
                    )
                    + "\n",
                    arguments.output,
                )
                return (
                    0
                    if deep["status"] == "matched"
                    else 130
                    if deep["status"] == "interrupted"
                    else 1
                )
            value = (
                live_diff(Path(arguments.first), Path(arguments.second), tuple(arguments.artifact))
                if arguments.second
                else receipt_diff(Path(arguments.first))
            )
            _write_or_print(
                render_investigation(
                    value,
                    arguments.format,
                    verbose=arguments.verbose,
                    width=terminal_width(sys.stdout),
                ),
                arguments.output,
            )
            return 0 if value.get("classification") in {"matched", "reproducible"} else 1
        if arguments.command == "pull":
            from .verification.engine import container_engine, pull_image
            from .verification.executor import docker_image_for_plan

            engine = container_engine()
            if engine is None:
                print(
                    "worksthere: error: neither docker nor podman was found on PATH; install "
                    "one, or use `worksthere run PATH --local`",
                    file=sys.stderr,
                )
                return 2
            with freeze_plan(Path(arguments.path), arguments.profile) as frozen:
                image = docker_image_for_plan(frozen.plan)
            print(f"worksthere: pulling {image} (profile {frozen.plan.profile})", file=sys.stderr)
            return pull_image(engine, image)
        if arguments.command == "export":
            from .exports import ExportError, export_receipt, export_text

            receipt = load_receipt(Path(arguments.path))
            validation = validate_receipt(receipt)
            if not validation.valid:
                print(
                    "worksthere: error: receipt failed integrity validation: "
                    + "; ".join(validation.errors),
                    file=sys.stderr,
                )
                return 2
            try:
                if arguments.format == "comment":
                    _write_or_print(export_text(receipt, "comment"), arguments.output)
                    return 0
                document = export_receipt(
                    receipt,
                    arguments.format,
                    Path(arguments.repository) if arguments.repository else None,
                )
            except ExportError as error:
                print(f"worksthere: error: {error}", file=sys.stderr)
                return 2
            _write_or_print(dumps_json(document, indent=2) + chr(10), arguments.output)
            return 0
        if arguments.command == "profiles":
            from .verification.profiles import all_profiles

            listing: list[JSONValue] = [
                {
                    "name": spec.name,
                    "aliases": list(spec.aliases),
                    "ecosystem": spec.ecosystem.value,
                    "summary": spec.summary,
                    "image": spec.image,
                    "selected_automatically": spec.auto_detect is not None,
                    "nondeterminism_hints": list(spec.nondeterminism_hints),
                }
                for spec in all_profiles()
            ]
            if arguments.format == "json":
                print(dumps_json({"profiles": listing}, indent=2))
            else:
                width = max(len(spec.name) for spec in all_profiles())
                print("WorksThere verification profiles")
                for spec in all_profiles():
                    mark = "auto" if spec.auto_detect is not None else "explicit"
                    print(f"  {spec.name.ljust(width)}  {mark:<8}  {spec.summary}")
                print()
                print(
                    "  auto = chosen from lockfiles when unambiguous; explicit = needs --profile."
                )
            return 0
        if arguments.command == "doctor":
            import platform
            import shutil

            capabilities = {
                name: bool(shutil.which(name))
                for name in (
                    "docker",
                    "podman",
                    "git",
                    "uv",
                    "python",
                    "node",
                    "npm",
                    "cargo",
                    "go",
                    "mvn",
                    "gradle",
                    "make",
                    "diffoscope",
                    "reprotest",
                )
            }
            value = {
                "tool_version": VERSION,
                "python": platform.python_version(),
                "platform": platform.system(),
                "executables_available": {name: present for name, present in capabilities.items()},
                "note": (
                    "Executable presence does not establish daemon availability. Docker is used "
                    "first, then Podman; neither ever falls back to this computer (--local). "
                    "reprotest is a complementary external tool."
                ),
            }
            print(
                dumps_json(value, indent=2)
                if arguments.format == "json"
                else "WorksThere capabilities\n"
                + "\n".join(
                    f"  {name}: {'available' if present else 'unavailable'}"
                    for name, present in capabilities.items()
                )
                + "\n"
                + str(value["note"])
            )
            return 0
        from .verification.artifacts import normalize_artifact_paths

        raw_selection = tuple(getattr(arguments, "artifact", ()))
        if arguments.command == "experiment" or getattr(arguments, "mode", "") == "experiment":
            raw_selection = select_artifacts(
                getattr(arguments, "profile", None), raw_selection, Path(arguments.path)
            )
        selections = normalize_artifact_paths(raw_selection)
        validate_output_paths(
            Path(arguments.path),
            getattr(arguments, "output", None),
            getattr(arguments, "receipt", None),
            artifacts=selections,
        )
        if arguments.command == "plan":
            from .verification.artifacts import normalize_artifact_paths

            with freeze_plan(Path(arguments.path), arguments.profile) as frozen:
                artifacts = normalize_artifact_paths(
                    select_artifacts(
                        arguments.profile, tuple(arguments.artifact), Path(arguments.path)
                    )
                    if arguments.mode == "experiment"
                    else tuple(arguments.artifact)
                )
                payload = execution_contract(
                    frozen, backend=arguments.backend, mode=arguments.mode, artifacts=artifacts
                )
                rendered = (
                    dumps_json(payload, indent=2) + "\n"
                    if arguments.format == "json"
                    else render_plan(
                        frozen.plan,
                        contract=payload,
                        backend=arguments.backend,
                        artifacts=artifacts,
                        mode=arguments.mode,
                        width=terminal_width(sys.stdout),
                        color=not getattr(arguments, "plain", False)
                        and color_enabled(sys.stdout, getattr(arguments, "color", "auto")),
                        target=arguments.path,
                        subject=Path(arguments.path).resolve().name,
                        left_out=frozen.left_out,
                        chosen_profile=arguments.profile,
                    )
                )
                _write_or_print(rendered, arguments.output)
            return 0
        if arguments.command == "run":
            from .terminal.session import guided_run

            report = guided_run(
                Path(arguments.path),
                profile=arguments.profile,
                backend=arguments.backend,
                mode=arguments.mode,
                artifacts=tuple(arguments.artifact),
                approved=arguments.approve or arguments.approve_plan is not None,
                allow_host_exec=arguments.allow_host_exec,
                receipt_path=arguments.receipt,
                approval_digest=arguments.approve_plan,
                plain=getattr(arguments, "plain", False),
                color=getattr(arguments, "color", "auto"),
                interactive=sys.stdin.isatty()
                and sys.stdout.isatty()
                and arguments.format == "terminal"
                and not getattr(arguments, "no_interactive", False),
            )
            if report is None:
                preview_options: dict[str, Any] = {
                    "profile": arguments.profile,
                    "backend": arguments.backend,
                    "approved": False,
                    "allow_host_exec": arguments.allow_host_exec,
                    "receipt_path": None,
                    "show_plan": False,
                }
                report = (
                    experiment_repository(
                        Path(arguments.path),
                        artifact_paths=tuple(arguments.artifact),
                        **preview_options,
                    )
                    if arguments.mode == "experiment"
                    else verify_repository(Path(arguments.path), **preview_options)
                )
        elif arguments.command == "verify":
            report = verify_repository(
                Path(arguments.path),
                profile=arguments.profile,
                backend=arguments.backend,
                approved=arguments.approve or arguments.approve_plan is not None,
                allow_host_exec=arguments.allow_host_exec,
                receipt_path=arguments.receipt,
                approval_digest=arguments.approve_plan,
            )
        elif arguments.command == "experiment":
            report = experiment_repository(
                Path(arguments.path),
                profile=arguments.profile,
                backend=arguments.backend,
                approved=arguments.approve or arguments.approve_plan is not None,
                allow_host_exec=arguments.allow_host_exec,
                artifact_paths=tuple(arguments.artifact),
                receipt_path=arguments.receipt,
                approval_digest=arguments.approve_plan,
            )
        else:
            report = scan_repository(Path(arguments.path))
        from .application.outcomes import exit_code, outcome_summary

        report = replace(report, summary={**report.summary, **outcome_summary(report)})
        rendered = _render(
            report,
            arguments.format,
            verbose=getattr(arguments, "verbose", False),
            color=getattr(arguments, "color", "auto"),
            plain=getattr(arguments, "plain", False),
            target=arguments.path,
        )
        _write_or_print(rendered, arguments.output)
        fail_on = Severity(arguments.fail_on)
        return exit_code(
            report,
            policy_failed=bool(policy_findings(report, fail_on)),
            detailed=arguments.detailed_exit_codes,
        )
    except KeyboardInterrupt:
        return 130
    except (
        FileNotFoundError,
        NotADirectoryError,
        PermissionError,
        ProfileError,
        ValueError,
        OSError,
        WorkspaceError,
    ) as error:
        print(f"worksthere: input error: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # pragma: no cover - exercised by integration failures
        print(f"worksthere: internal error: {error}", file=sys.stderr)
        return 3


__all__ = [
    "DEFAULT_FAIL_ON",
    "VERSION",
    "build_report",
    "main",
    "policy_findings",
    "scan_repository",
    "verify_repository",
]
