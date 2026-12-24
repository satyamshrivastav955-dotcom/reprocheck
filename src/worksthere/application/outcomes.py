"""Authoritative workflow outcomes and stable CLI exit semantics.

The default preserves the historical 0/1/2/3/130 automation contract. Detailed
codes are opt-in and derive from the same outcome used by all report formats.
"""

from __future__ import annotations

from enum import Enum

from ..models import Report


class WorkflowOutcome(str, Enum):
    INSPECTED = "inspected"
    PLAN_ONLY = "plan_only"
    VERIFIED_PASS = "verification_passed"
    VERIFIED_FAIL = "verification_failed"
    BLOCKED = "blocked"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"
    INCOMPLETE = "incomplete_evidence"
    DRIFT = "artifact_drift"
    MATCHED = "selected_criteria_matched"


def outcome(report: Report) -> WorkflowOutcome:
    summary = report.summary
    if summary.get("workflow_state") == "plan_only":
        return WorkflowOutcome.PLAN_ONLY
    if summary.get("workflow_canceled"):
        return WorkflowOutcome.INTERRUPTED
    pair = summary.get("experiment_status")
    runs = report.verification_runs
    if any(c.timed_out for run in runs for c in run.commands):
        return WorkflowOutcome.TIMED_OUT
    if pair is not None:
        return {
            "reproducible": WorkflowOutcome.MATCHED,
            "drift_detected": WorkflowOutcome.DRIFT,
            "pass_fail_disagreement": WorkflowOutcome.VERIFIED_FAIL,
            "both_failed": WorkflowOutcome.VERIFIED_FAIL,
            "infrastructure_failure": WorkflowOutcome.BLOCKED,
        }.get(str(pair), WorkflowOutcome.INCOMPLETE)
    status = summary.get("verification_status")
    if status is None:
        return WorkflowOutcome.INSPECTED
    if summary.get("source_unchanged") is False:
        return WorkflowOutcome.INCOMPLETE
    return {
        "pass": WorkflowOutcome.VERIFIED_PASS,
        "fail": WorkflowOutcome.VERIFIED_FAIL,
        "blocked": WorkflowOutcome.BLOCKED,
        "acquisition_failed": WorkflowOutcome.BLOCKED,
        "infra_error": WorkflowOutcome.BLOCKED,
        "timeout": WorkflowOutcome.TIMED_OUT,
        "canceled": WorkflowOutcome.INTERRUPTED,
        "denied": WorkflowOutcome.PLAN_ONLY,
    }.get(str(status), WorkflowOutcome.INCOMPLETE)


def exit_code(report: Report, *, policy_failed: bool = False, detailed: bool = False) -> int:
    result = outcome(report)
    if result is WorkflowOutcome.INTERRUPTED:
        return 130
    if result in {
        WorkflowOutcome.INSPECTED,
        WorkflowOutcome.VERIFIED_PASS,
        WorkflowOutcome.MATCHED,
    }:
        return 1 if policy_failed else 0
    if not detailed:
        return 1
    return {
        WorkflowOutcome.VERIFIED_FAIL: 4,
        WorkflowOutcome.DRIFT: 5,
        WorkflowOutcome.INCOMPLETE: 6,
        WorkflowOutcome.BLOCKED: 7,
        WorkflowOutcome.PLAN_ONLY: 9,
        WorkflowOutcome.TIMED_OUT: 8,
    }[result]


def outcome_summary(report: Report) -> dict[str, str | int]:
    return {
        "outcome": outcome(report).value,
        "operational_exit_code": exit_code(report),
        "detailed_operational_exit_code": exit_code(report, detailed=True),
    }
