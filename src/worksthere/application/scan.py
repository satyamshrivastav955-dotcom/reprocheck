"""One deterministic static assessment shared by CLI and terminal sessions."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Sequence

from ..checks import CheckContext, default_registry
from ..command_parser import plan_repository_commands
from ..discovery import build_repository_identity, discover_repository
from ..fingerprint import fingerprint_repository
from ..models import Assessment, Finding, Report, ResultState
from ..reporting import sorted_findings
from ..scoring import ScoreSummary, score_report


def _aggregate_state(findings: Sequence[Finding]) -> ResultState:
    states = {finding.state for finding in findings}
    if ResultState.STATIC_FAIL in states:
        return ResultState.STATIC_FAIL
    if ResultState.NOT_VERIFIED in states:
        return ResultState.NOT_VERIFIED
    if ResultState.PRESENT in states:
        return ResultState.PRESENT
    if ResultState.LOOKS_CORRECT in states:
        return ResultState.LOOKS_CORRECT
    return ResultState.NOT_VERIFIED


def _aggregate_assessment(findings: Sequence[Finding]) -> Assessment:
    assessments = {finding.assessment for finding in findings}
    for assessment in (
        Assessment.ERROR,
        Assessment.BLOCKED,
        Assessment.FAIL,
        Assessment.WARN,
        Assessment.UNKNOWN,
        Assessment.UNSUPPORTED,
        Assessment.NOT_APPLICABLE,
    ):
        if assessment in assessments:
            return assessment
    if Assessment.PASS in assessments or Assessment.INFO in assessments:
        return Assessment.PASS
    return Assessment.UNKNOWN


def _score_summary(report: Report) -> ScoreSummary:
    return score_report(report)


def scan_repository(repository: Path) -> Report:
    """Build one deterministic static report for ``repository``."""

    root = Path(repository)
    identity = build_repository_identity(root)
    discovery = discover_repository(root)
    fingerprint = fingerprint_repository(root)
    context = CheckContext(repository_root=Path(identity.root), discovery=discovery)
    registry = default_registry()
    findings = sorted_findings(registry.evaluate(context))
    command_plan = plan_repository_commands(Path(identity.root), discovery=discovery)

    report = Report(
        repository=identity,
        findings=findings,
        state=_aggregate_state(findings),
        assessment=_aggregate_assessment(findings),
        checks=registry.specs,
        discovery=discovery,
        verification_runs=(),
        evidence_receipt=None,
        generated_at=None,
        summary={
            "scan_phase": "static",
            "content_fingerprint": fingerprint.to_dict(),
            "command_plan": command_plan.to_dict(),
        },
    )
    score = _score_summary(report)
    from .outcomes import outcome_summary

    return replace(
        report,
        summary={**report.summary, "score_summary": score.to_dict(), **outcome_summary(report)},
    )
