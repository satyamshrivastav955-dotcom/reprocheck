"""Semantic validation beyond the canonical receipt hash.

Version 1 remains interpretable under its historical, weaker contract. Version 2
validates the recorded required command plan and complete experiment invariants.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from ..models import EvidenceReceipt, ResultState, VerificationClass, dumps_json
from ..verification.artifacts import ArtifactFile, _aggregate_digest, normalize_artifact_paths


def _hash(value: Any) -> bool:
    return (
        isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)
    )


def validate_manifest(value: Any) -> None:
    if not isinstance(value, dict):
        raise ValueError("artifact manifest must be an object")
    algorithm = value.get("algorithm")
    if algorithm not in {"artifacts-v1", "artifacts-v2"}:
        raise ValueError("unsupported artifact algorithm")
    paths = value.get("requested_paths")
    if not isinstance(paths, list) or normalize_artifact_paths(paths) != tuple(paths):
        raise ValueError("artifact selections must be normalized and unique")
    files, missing = value.get("files"), value.get("missing")
    directories = value.get("directories", [])
    if (
        not isinstance(files, list)
        or not isinstance(missing, list)
        or not isinstance(directories, list)
    ):
        raise ValueError("artifact manifest lists are invalid")
    if len(files) + len(directories) > 10000:
        raise ValueError("artifact manifest entry limit exceeded")
    records = []
    for item in files:
        if (
            not isinstance(item, dict)
            or type(item.get("size_bytes")) is not int
            or item["size_bytes"] < 0
        ):
            raise ValueError("invalid artifact file size")
        if not _hash(item.get("sha256")):
            raise ValueError("invalid artifact file SHA-256")
        path = item.get("path")
        if not isinstance(path, str):
            raise ValueError("artifact file path must be a string")
        normalize_artifact_paths([path])
        if not any(path == p or path.startswith(p + "/") for p in paths):
            raise ValueError("artifact file outside selected paths")
        records.append(ArtifactFile(path, item["size_bytes"], item["sha256"]))
    names = [item.path for item in records]
    if names != sorted(set(names)):
        raise ValueError("artifact files must be sorted and unique")
    if normalize_artifact_paths(directories) != tuple(directories):
        raise ValueError("artifact directories must be normalized and unique")
    if set(names) & set(directories):
        raise ValueError("artifact entry has contradictory file/directory types")
    if any(not any(d == p or d.startswith(p + "/") for p in paths) for d in directories):
        raise ValueError("artifact directory outside selected paths")
    if not all(p in paths for p in missing) or len(set(missing)) != len(missing):
        raise ValueError("invalid missing artifact selection")
    if type(value.get("complete")) is not bool:
        raise ValueError("artifact complete flag must be boolean")
    if value["complete"]:
        if not paths or not records or missing or value.get("errors"):
            raise ValueError("complete artifact manifest lacks evidence")
        if any(p not in names and p not in directories for p in paths):
            raise ValueError("complete artifact manifest lacks a selected path")
        if value.get("digest") != _aggregate_digest(
            tuple(records), tuple(directories), algorithm=algorithm
        ):
            raise ValueError("artifact aggregate digest does not match entries")
    elif value.get("digest") is not None:
        raise ValueError("incomplete artifact manifest cannot have a digest")


def semantic_errors(receipt: EvidenceReceipt) -> list[str]:
    errors: list[str] = []
    if receipt.schema_version not in {"receipt-v1", "receipt-v2"}:
        return ["unsupported receipt schema version"]
    if receipt.schema_version == "receipt-v1":
        return errors
    details = receipt.integrity.details
    if not isinstance(details.get("tool_version"), str) or not receipt.generated_at:
        errors.append("version 2 requires tool version and creation time")
    from datetime import datetime

    try:
        created = datetime.fromisoformat(receipt.generated_at or "")
        if created.tzinfo is None:
            errors.append("creation time must have a timezone")
    except ValueError:
        errors.append("invalid creation time")
    if not _hash(receipt.content.digest) or receipt.content.algorithm not in {
        "filesystem-v1",
        "filesystem-v2",
        "filesystem-v3",
    }:
        errors.append("invalid source fingerprint")
    if receipt.content.file_count is not None and receipt.content.file_count < 0:
        errors.append("negative source file count")
    run_ids = [r.run_id for r in receipt.verification_runs]
    evidence_ids = [e.id for e in receipt.evidence]
    if len(set(run_ids)) != len(run_ids) or len(set(evidence_ids)) != len(evidence_ids):
        errors.append("duplicate run or evidence identity")
    plan = details.get("required_plan")
    commands = plan.get("commands") if isinstance(plan, dict) else None
    for run in receipt.verification_runs:
        if any(e not in evidence_ids for e in run.evidence_ids):
            errors.append("run refers to missing evidence")
        for command in run.commands:
            if command.duration_ms is not None and command.duration_ms < 0:
                errors.append("negative command duration")
            if command.command.timeout_seconds is not None and command.command.timeout_seconds <= 0:
                errors.append("invalid command timeout")
            if command.result_state is ResultState.VERIFIED_PASS and not command.succeeded:
                errors.append("passing command lacks successful completion")
            if command.result_state is ResultState.VERIFIED_FAIL and (
                command.exit_code in {None, 0} or command.timed_out
            ):
                errors.append("failed command lacks completed nonzero exit")
        if isinstance(commands, list):
            if len(run.commands) > len(commands):
                errors.append("run has more commands than the approved plan")
            for observed, required in zip(run.commands, commands, strict=False):
                if (
                    not isinstance(required, dict)
                    or required.get("argv") != [observed.command.executable, *observed.command.args]
                    or required.get("cwd") != (observed.command.cwd or ".")
                ):
                    errors.append("observed command differs from required plan")
        if run.state is ResultState.VERIFIED_PASS:
            if not run.commands or not all(
                c.succeeded and c.result_state is ResultState.VERIFIED_PASS for c in run.commands
            ):
                errors.append("passing run lacks command evidence")
            if not isinstance(commands, list) and run.verification_class not in {
                # Explicit manual test/build observations remain supported;
                # generic command collections cannot infer verification.
                VerificationClass.TEST,
                VerificationClass.BUILD,
            }:
                errors.append("passing run requires an authoritative verification plan")
            if isinstance(commands, list) and (
                len(run.commands) != len(commands)
                or not any(
                    isinstance(c, dict) and c.get("phase") == "verification" for c in commands
                )
            ):
                errors.append("passing run lacks required verification commands")
        if run.state is ResultState.VERIFIED_FAIL and not any(
            c.result_state is ResultState.VERIFIED_FAIL for c in run.commands
        ):
            errors.append("failed run lacks failed command evidence")
    contract = details.get("reviewed_contract")
    if contract is not None:
        if not isinstance(contract, dict):
            errors.append("reviewed contract must be an object")
        else:
            payload = {k: v for k, v in contract.items() if k != "digest"}
            if contract.get("digest") != sha256(dumps_json(payload).encode()).hexdigest():
                errors.append("reviewed contract digest mismatch")
            if contract.get("source") != receipt.content.to_dict() or contract.get("plan") != plan:
                errors.append("reviewed contract differs from receipt source or required plan")
    experiment = details.get("experiment")
    if experiment is not None:
        try:
            if (
                not isinstance(experiment, dict)
                or experiment.get("schema_version") != "experiment-v1"
            ):
                raise ValueError("unsupported experiment schema")
            if experiment.get("run_count") != len(run_ids) or len(run_ids) > 2:
                raise ValueError("experiment run count mismatch")
            if experiment.get("source_fingerprint") != receipt.content.to_dict():
                raise ValueError("experiment source differs from receipt source")
            if (
                not isinstance(plan, dict)
                or experiment.get("plan_fingerprint")
                != sha256(dumps_json(plan).encode()).hexdigest()
            ):
                raise ValueError("experiment plan fingerprint mismatch")
            manifests = experiment.get("artifacts")
            comparison = experiment.get("comparison")
            if (
                not isinstance(manifests, list)
                or len(manifests) != len(run_ids)
                or not isinstance(comparison, dict)
            ):
                raise ValueError("experiment manifests or comparison missing")
            for manifest in manifests:
                validate_manifest(manifest)
            if not all(isinstance(manifest, dict) for manifest in manifests):
                raise ValueError("artifact manifests must be objects")
            manifest_objects: list[dict[str, Any]] = [m for m in manifests if isinstance(m, dict)]
            if isinstance(contract, dict) and any(
                m["requested_paths"] != contract.get("artifacts") for m in manifest_objects
            ):
                raise ValueError("artifact selection differs from reviewed contract")
            if comparison.get("artifact_manifests") != manifests:
                raise ValueError("comparison manifests differ from run manifests")
            outcomes = comparison.get("run_outcomes")
            if not isinstance(outcomes, list) or len(outcomes) != len(run_ids):
                raise ValueError("experiment run outcomes missing")
            for run, outcome in zip(receipt.verification_runs, outcomes, strict=True):
                if (
                    not isinstance(outcome, dict)
                    or outcome.get("run_id") != run.run_id
                    or outcome.get("state") != run.state.value
                ):
                    raise ValueError("experiment outcome contradicts run")
                if (outcome.get("status") == "pass") != (run.state is ResultState.VERIFIED_PASS):
                    raise ValueError("experiment operational status contradicts verification state")
                observed_outcomes = [
                    {
                        "result_state": c.result_state.value,
                        "exit_code": c.exit_code,
                        "timed_out": c.timed_out,
                    }
                    for c in run.commands
                ]
                if outcome.get("commands") != observed_outcomes:
                    raise ValueError("experiment command outcome contradicts evidence")
            status = experiment.get("classification")
            allowed = {
                "reproducible",
                "drift_detected",
                "pass_fail_disagreement",
                "both_failed",
                "infrastructure_failure",
                "comparison_invalid",
                "incomplete",
                "plan_only",
            }
            if status not in allowed:
                raise ValueError("unknown experiment classification")
            states = [run.state for run in receipt.verification_runs]
            if status == "both_failed" and states != [ResultState.VERIFIED_FAIL] * 2:
                raise ValueError("both_failed classification contradicts runs")
            if status == "pass_fail_disagreement" and sorted(s.value for s in states) != sorted(
                [ResultState.VERIFIED_PASS.value, ResultState.VERIFIED_FAIL.value]
            ):
                raise ValueError("pass/fail disagreement contradicts runs")
            equal = (
                len(manifests) == 2
                and all(m["complete"] for m in manifest_objects)
                and manifest_objects[0]["algorithm"] == manifest_objects[1]["algorithm"]
                and manifest_objects[0]["requested_paths"] == manifest_objects[1]["requested_paths"]
                and manifest_objects[0]["digest"] == manifest_objects[1]["digest"]
            )
            if type(comparison.get("artifact_equal")) is not bool or (
                comparison["artifact_equal"] and not equal
            ):
                raise ValueError("artifact equality contradicts manifests")
            if status in {"reproducible", "drift_detected"}:
                if (
                    len(run_ids) != 2
                    or not all(
                        r.state is ResultState.VERIFIED_PASS for r in receipt.verification_runs
                    )
                    or not all(m["complete"] for m in manifest_objects)
                ):
                    raise ValueError(
                        "conclusive experiment lacks two verified runs and complete artifacts"
                    )
                environments = [r.environment for r in receipt.verification_runs]
                if (
                    environments[0] is None
                    or environments[0] != environments[1]
                    or not environments[0].environment_digest
                    or environments[0].os_name in {"", "unknown"}
                ):
                    raise ValueError("conclusive experiment lacks matching environment evidence")
                if equal != (status == "reproducible") or comparison["artifact_equal"] != equal:
                    raise ValueError("experiment classification contradicts artifact evidence")
        except (ValueError, TypeError, KeyError, OverflowError) as error:
            errors.append(str(error))
    return errors
