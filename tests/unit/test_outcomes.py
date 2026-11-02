"""One outcome contract for terminal, machine reports and CI exit codes."""

from dataclasses import replace

import pytest

from reprocheck.application.outcomes import WorkflowOutcome, exit_code, outcome
from reprocheck.models import Report, RepositoryIdentity
from reprocheck.verification.executor import _OutputCollector
from reprocheck.verification.redaction import bounded_redact


@pytest.mark.parametrize(
    "summary,expected,code",
    [
        ({}, WorkflowOutcome.INSPECTED, 0),
        ({"workflow_state": "plan_only"}, WorkflowOutcome.PLAN_ONLY, 9),
        ({"verification_status": "pass"}, WorkflowOutcome.VERIFIED_PASS, 0),
        ({"verification_status": "fail"}, WorkflowOutcome.VERIFIED_FAIL, 4),
        ({"verification_status": "blocked"}, WorkflowOutcome.BLOCKED, 7),
        ({"verification_status": "timeout"}, WorkflowOutcome.TIMED_OUT, 8),
        ({"verification_status": "pass", "source_unchanged": False}, WorkflowOutcome.INCOMPLETE, 6),
        (
            {"experiment_status": "drift_detected", "verification_status": "pass"},
            WorkflowOutcome.DRIFT,
            5,
        ),
        ({"experiment_status": "reproducible"}, WorkflowOutcome.MATCHED, 0),
        ({"experiment_status": "incomplete"}, WorkflowOutcome.INCOMPLETE, 6),
        ({"experiment_status": "both_failed"}, WorkflowOutcome.VERIFIED_FAIL, 4),
        (
            {"experiment_status": "incomplete", "workflow_canceled": True},
            WorkflowOutcome.INTERRUPTED,
            130,
        ),
    ],
)
def test_shared_outcomes(summary, expected, code):
    report = Report(RepositoryIdentity("."), summary=summary)
    assert outcome(report) is expected
    assert exit_code(report, detailed=True) == code
    assert exit_code(report) == (130 if code == 130 else 0 if code == 0 else 1)
    assert exit_code(replace(report, summary={}), policy_failed=True) == 1


def test_log_capture_discloses_truncation_within_bound():
    import io

    collector = _OutputCollector(io.BytesIO(b"a" * 200), 30)
    collector.start()
    collector.join()
    value = collector.value()
    assert len(value) == 30 and "<TRUNCATED>" in value


def test_failed_output_read_is_incomplete_evidence():
    import io

    stream = io.BytesIO(b"output")
    stream.close()
    collector = _OutputCollector(stream, 30)
    collector.start()
    collector.join()
    assert not collector.complete and collector.error


def test_partial_private_key_and_bearer_redaction():
    header = " ".join(["-----BEGIN", "PRIVATE", "KEY-----"])
    assert "sensitive" not in bounded_redact(header + "\nsensitive")
    assert "credential" not in bounded_redact("Authorization: Bearer credential")
