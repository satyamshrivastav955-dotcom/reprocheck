"""Meaningful, timestamp-insensitive comparison of evidence receipts."""

from __future__ import annotations

from dataclasses import dataclass

from ..models import EvidenceReceipt, JSONValue, to_json_dict
from .canonical import _without_temporal_or_integrity_hash


def _normalized(value: object) -> JSONValue:
    converted = to_json_dict(value)
    return _without_temporal_or_integrity_hash(converted)


def _commands(receipt: EvidenceReceipt) -> JSONValue:
    return [
        _normalized(
            {
                "run_id": run.run_id,
                "commands": [item.command for item in run.commands],
            }
        )
        for run in receipt.verification_runs
        if run.commands
    ]


def _findings(receipt: EvidenceReceipt) -> JSONValue:
    findings: list[JSONValue] = []
    for item in receipt.evidence:
        finding = item.details.get("finding")
        if finding is not None:
            findings.append(_normalized(finding))
    return sorted(findings, key=repr)


def _outcomes(receipt: EvidenceReceipt) -> JSONValue:
    return _normalized(
        [
            {
                "run_id": run.run_id,
                "state": run.state,
                "error": run.error,
                "commands": [
                    {
                        "result_state": command.result_state,
                        "exit_code": command.exit_code,
                        "timed_out": command.timed_out,
                    }
                    for command in run.commands
                ],
            }
            for run in receipt.verification_runs
        ]
    )


def _environments(receipt: EvidenceReceipt) -> JSONValue:
    return _normalized(
        [
            {"run_id": run.run_id, "environment": run.environment}
            for run in receipt.verification_runs
            if run.environment is not None
        ]
    )


def _experiment(receipt: EvidenceReceipt) -> JSONValue:
    return _normalized(receipt.integrity.details.get("experiment"))


@dataclass(frozen=True)
class ReceiptComparison:
    """Category-level receipt differences, excluding timestamps."""

    changed: tuple[str, ...]
    content_changed: bool
    command_changed: bool
    finding_changed: bool
    outcome_changed: bool
    environment_changed: bool
    experiment_changed: bool
    contract_changed: bool = False
    comparable: bool = False
    compatibility_reasons: tuple[str, ...] = ()
    recheck_summary: str = "No comparable experiment evidence."
    input_changes: tuple[str, ...] = ()

    @property
    def equal(self) -> bool:
        return not self.changed

    @property
    def has_changes(self) -> bool:
        return bool(self.changed)


def compare_receipts(first: EvidenceReceipt, second: EvidenceReceipt) -> ReceiptComparison:
    """Compare content, commands, findings, outcomes, and environments."""

    from .validator import assert_valid_receipt

    assert_valid_receipt(first)
    assert_valid_receipt(second)
    content_changed = _normalized(first.content) != _normalized(second.content)
    command_changed = _commands(first) != _commands(second)
    finding_changed = _findings(first) != _findings(second)
    outcome_changed = _outcomes(first) != _outcomes(second)
    environment_changed = _environments(first) != _environments(second)
    experiment_changed = _experiment(first) != _experiment(second)
    contract_changed = _normalized(first.integrity.details.get("reviewed_contract")) != _normalized(
        second.integrity.details.get("reviewed_contract")
    )
    changed = tuple(
        name
        for name, value in (
            ("content", content_changed),
            ("command", command_changed),
            ("finding", finding_changed),
            ("outcome", outcome_changed),
            ("environment", environment_changed),
            ("experiment", experiment_changed),
            ("contract", contract_changed),
        )
        if value
    )
    reasons: list[str] = []
    input_changes: list[str] = []
    left = first.integrity.details.get("experiment")
    right = second.integrity.details.get("experiment")
    if first.schema_version != second.schema_version:
        reasons.append("Receipt schemas differ.")
    if not isinstance(left, dict) or not isinstance(right, dict):
        reasons.append("Two experiment receipts are required for a recheck conclusion.")
    else:
        for key in ("schema_version", "profile", "backend"):
            if left.get(key) != right.get(key):
                reasons.append(f"Experiment {key} differs.")

        def criteria(experiment: dict[str, JSONValue]) -> JSONValue:
            artifacts = experiment.get("artifacts")
            if isinstance(artifacts, list) and artifacts and isinstance(artifacts[0], dict):
                return {k: artifacts[0].get(k) for k in ("algorithm", "requested_paths")}
            return None

        if criteria(left) is None or criteria(left) != criteria(right):
            reasons.append("Artifact selections or comparison policies differ or are missing.")
        left_plan = first.integrity.details.get("required_plan")
        right_plan = second.integrity.details.get("required_plan")
        if left_plan is None or left_plan != right_plan:
            reasons.append("Required execution plans differ or are missing.")
        if environment_changed:
            reasons.append("Recorded environments differ.")
        if left.get("classification") not in {"reproducible", "drift_detected"} or right.get(
            "classification"
        ) not in {"reproducible", "drift_detected"}:
            reasons.append("One experiment is inconclusive or verification failed.")
    if content_changed:
        input_changes.append("source bytes")
    left_contract = first.integrity.details.get("reviewed_contract")
    right_contract = second.integrity.details.get("reviewed_contract")
    if isinstance(left_contract, dict) and isinstance(right_contract, dict):
        for key in (
            "source_metadata_digest",
            "launch_environment_digest",
            "executor_policy",
            "container_engine",
            "image_reference",
            "image_evidence",
            "artifact_policy",
            "host_executable_inputs",
            "docker_limits",
            "host_limits",
        ):
            if left_contract.get(key) != right_contract.get(key):
                input_changes.append(key)
                if key != "source_metadata_digest":
                    reasons.append(f"Execution input {key} differs.")
    summary = "Recheck conclusion unavailable: " + " ".join(reasons)
    if not reasons and isinstance(left, dict) and isinstance(right, dict):
        summary = (
            f"Selected output result: {left.get('classification')} "
            f"-> {right.get('classification')}."
        )
        if (
            left.get("classification") == "drift_detected"
            and right.get("classification") == "reproducible"
        ):
            summary += (
                " Previously observed drift was absent in this recheck; this does not "
                "prove causation or universal reproducibility."
            )
        if input_changes:
            summary += " Inputs changed: " + ", ".join(input_changes) + "."
    return ReceiptComparison(
        changed=changed,
        content_changed=content_changed,
        command_changed=command_changed,
        finding_changed=finding_changed,
        outcome_changed=outcome_changed,
        environment_changed=environment_changed,
        experiment_changed=experiment_changed,
        contract_changed=contract_changed,
        comparable=not reasons,
        compatibility_reasons=tuple(reasons),
        recheck_summary=summary,
        input_changes=tuple(input_changes),
    )


def compare(first: EvidenceReceipt, second: EvidenceReceipt) -> ReceiptComparison:
    """Compatibility alias for :func:`compare_receipts`."""

    return compare_receipts(first, second)


__all__ = ["ReceiptComparison", "compare", "compare_receipts"]
