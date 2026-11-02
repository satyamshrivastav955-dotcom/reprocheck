"""Two-run reproducibility experiments built on the existing verifier."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Final

from ..application.events import EventSink, emit
from ..comparisons import (
    capture_archive_artifacts,
    capture_text_artifacts,
    compare_artifact_details,
)
from ..discovery import resolve_repository_root
from ..fingerprint import fingerprint_repository
from ..models import (
    ContentFingerprint,
    Evidence,
    JSONValue,
    VerificationRun,
)
from .artifacts import (
    ArtifactError,
    ArtifactManifest,
    artifacts_match,
    collect_artifacts,
    empty_artifact_manifest,
    normalize_artifact_paths,
)
from .executor import (
    ExecutionResult,
    VerificationStatus,
    docker_image_for_profile,
    execute_plan,
    verification_completed,
)
from .planner import PlanPhase, VerificationPlan, plan_verification
from .workspace import materialize_workspace

EXPERIMENT_SCHEMA_VERSION: Final[str] = "experiment-v1"


class ExperimentStatus(str):
    """Pair-level classification for two verification runs."""

    REPRODUCIBLE = "reproducible"
    DRIFT_DETECTED = "drift_detected"
    PASS_FAIL_DISAGREEMENT = "pass_fail_disagreement"
    BOTH_FAILED = "both_failed"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"
    COMPARISON_INVALID = "comparison_invalid"
    INCOMPLETE = "incomplete"
    PLAN_ONLY = "plan_only"


def _plan_fingerprint(plan: VerificationPlan) -> str:
    from ..application.contracts import plan_digest

    return plan_digest(plan)


def _run_has_acquisition_failure(result: ExecutionResult, plan: VerificationPlan) -> bool:
    for index, command in enumerate(result.run.commands):
        if command.result_state.value == "verified_fail":
            return (
                index < len(plan.commands) and plan.commands[index].phase is PlanPhase.ACQUISITION
            )
    return False


def _run_outcome(result: ExecutionResult) -> dict[str, JSONValue]:
    return {
        "run_id": result.run.run_id,
        "status": result.status.value,
        "state": result.run.state.value,
        "commands": [
            {
                "result_state": command.result_state.value,
                "exit_code": command.exit_code,
                "timed_out": command.timed_out,
            }
            for command in result.run.commands
        ],
    }


def _classify(
    plan: VerificationPlan,
    results: tuple[ExecutionResult, ...],
    artifacts: tuple[ArtifactManifest, ...],
    *,
    approved: bool,
    source_unchanged: bool,
) -> tuple[str, dict[str, JSONValue], tuple[str, ...]]:
    limitations: set[str] = set()
    comparison: dict[str, JSONValue] = {
        "run_outcomes": [_run_outcome(result) for result in results],
        "artifact_manifests": [manifest.to_dict() for manifest in artifacts],
        "artifact_equal": False,
    }
    if not approved:
        limitations.add("Explicit approval was not granted; neither experiment run executed.")
        comparison["reason"] = "approval_required"
        return ExperimentStatus.PLAN_ONLY, comparison, tuple(sorted(limitations))
    if not source_unchanged:
        limitations.add("The source repository changed during the experiment.")
        comparison["reason"] = "source_changed"
        return ExperimentStatus.COMPARISON_INVALID, comparison, tuple(sorted(limitations))
    if len(results) != 2:
        limitations.add("Two independent run results were not collected.")
        comparison["reason"] = "missing_run"
        return ExperimentStatus.INCOMPLETE, comparison, tuple(sorted(limitations))
    if any(
        result.status in {VerificationStatus.CANCELED, VerificationStatus.PREPARED}
        for result in results
    ):
        comparison["reason"] = "verification_incomplete"
        return (
            ExperimentStatus.INCOMPLETE,
            comparison,
            ("Verification was canceled or only dependencies were prepared.",),
        )
    if not any(item.phase is PlanPhase.VERIFICATION for item in plan.commands):
        limitations.add("The selected profile planned no verification command.")
        comparison["reason"] = "no_verification_command"
        return ExperimentStatus.INCOMPLETE, comparison, tuple(sorted(limitations))

    if any(
        result.status
        in {
            VerificationStatus.BLOCKED,
            VerificationStatus.TIMEOUT,
            VerificationStatus.INFRA_ERROR,
            VerificationStatus.DENIED,
            VerificationStatus.ACQUISITION_FAILED,
        }
        for result in results
    ) or any(_run_has_acquisition_failure(result, plan) for result in results):
        limitations.add(
            "A startup, acquisition, or infrastructure failure prevented a valid comparison."
        )
        comparison["reason"] = "infrastructure_failure"
        return ExperimentStatus.INFRASTRUCTURE_FAILURE, comparison, tuple(sorted(limitations))

    statuses = tuple(result.status for result in results)
    if any(
        result.status is VerificationStatus.PASS
        and not verification_completed(plan, result.commands)
        for result in results
    ):
        comparison["reason"] = "verification_evidence_missing"
        return (
            ExperimentStatus.INCOMPLETE,
            comparison,
            ("Required verification command evidence is incomplete.",),
        )
    if statuses == (VerificationStatus.PASS, VerificationStatus.PASS):
        if len(artifacts) == 2 and all(item.complete for item in artifacts):
            comparison["artifact_equal"] = artifacts_match(artifacts[0], artifacts[1])
            comparison["artifact_digests"] = [item.digest for item in artifacts]
        environments = tuple(result.environment for result in results)
        measured = all(
            env.environment_digest
            and env.os_name not in {"unknown", ""}
            and env.architecture not in {"unknown", ""}
            for env in environments
        )
        comparison["environment_evidence"] = (
            "matching"
            if measured and environments[0] == environments[1]
            else "different"
            if measured
            else "unavailable"
        )
        comparison["environment_scope"] = (
            "launch inputs and launcher platform; child runtime not measured"
        )
        if not measured:
            comparison["reason"] = "environment_evidence_missing"
            return (
                ExperimentStatus.INCOMPLETE,
                comparison,
                ("Required environment evidence is unavailable; equivalence is not established.",),
            )
        if environments[0] != environments[1]:
            comparison["reason"] = "environment_changed"
            return (
                ExperimentStatus.COMPARISON_INVALID,
                comparison,
                ("Recorded launch environments differed between runs.",),
            )
        if len(artifacts) != 2 or not all(item.complete for item in artifacts):
            limitations.add("Selected artifacts were missing or no artifacts were selected.")
            comparison["reason"] = "artifact_evidence_missing"
            return ExperimentStatus.INCOMPLETE, comparison, tuple(sorted(limitations))
        equal = artifacts_match(artifacts[0], artifacts[1])
        comparison["artifact_equal"] = equal
        comparison["artifact_digests"] = [item.digest for item in artifacts]
        if equal:
            return ExperimentStatus.REPRODUCIBLE, comparison, tuple(sorted(limitations))
        comparison["reason"] = "artifact_drift"
        return ExperimentStatus.DRIFT_DETECTED, comparison, tuple(sorted(limitations))

    if VerificationStatus.PASS in statuses and VerificationStatus.FAIL in statuses:
        comparison["reason"] = "pass_fail_disagreement"
        return ExperimentStatus.PASS_FAIL_DISAGREEMENT, comparison, tuple(sorted(limitations))
    if statuses == (VerificationStatus.FAIL, VerificationStatus.FAIL):
        comparison["reason"] = "both_failed"
        return ExperimentStatus.BOTH_FAILED, comparison, tuple(sorted(limitations))

    limitations.add("The experiment did not produce a complete comparable outcome.")
    comparison["reason"] = "incomplete"
    return ExperimentStatus.INCOMPLETE, comparison, tuple(sorted(limitations))


@dataclass(frozen=True)
class ExperimentResult:
    """Complete result of a two-run reproducibility experiment."""

    classification: str
    profile: str
    backend: str
    plan: VerificationPlan
    source_fingerprint: ContentFingerprint
    plan_fingerprint: str
    results: tuple[ExecutionResult, ...]
    artifacts: tuple[ArtifactManifest, ...]
    comparison: dict[str, JSONValue]
    limitations: tuple[str, ...]
    image_reference: str | None = None

    @property
    def runs(self) -> tuple[VerificationRun, ...]:
        return tuple(result.run for result in self.results)

    @property
    def evidence(self) -> tuple[Evidence, ...]:
        return tuple(item for result in self.results for item in result.evidence)

    def to_receipt_details(self) -> dict[str, JSONValue]:
        return {
            "schema_version": EXPERIMENT_SCHEMA_VERSION,
            "mode": "python-two-run",
            "classification": self.classification,
            "profile": self.profile,
            "backend": self.backend,
            "image": self.image_reference
            or (docker_image_for_profile(self.profile) if self.backend == "docker" else None),
            "run_count": len(self.results),
            "source_fingerprint": self.source_fingerprint.to_dict(),
            "plan_fingerprint": self.plan_fingerprint,
            "artifacts": [item.to_dict() for item in self.artifacts],
            "comparison": self.comparison,
            "limitations": list(self.limitations),
        }


def run_experiment(
    repository: Path,
    *,
    profile: str | None,
    backend: str,
    approved: bool,
    artifact_paths: tuple[str, ...] = (),
    allow_host_exec: bool = False,
    executor_options: dict[str, object] | None = None,
    reviewed_plan: VerificationPlan | None = None,
    workspace_source: Path | None = None,
    source_fingerprint: ContentFingerprint | None = None,
    event_sink: EventSink | None = None,
) -> ExperimentResult:
    """Capture one source snapshot and attempt the same plan twice."""

    root = resolve_repository_root(repository)
    normalized_artifact_paths = normalize_artifact_paths(artifact_paths)
    initial_fingerprint = source_fingerprint or fingerprint_repository(root)
    if not approved:
        plan = reviewed_plan or plan_verification(root, profile=profile)
        classification, comparison, limitations = _classify(
            plan, (), (), approved=False, source_unchanged=True
        )
        return ExperimentResult(
            classification=classification,
            profile=plan.profile,
            backend=backend,
            plan=plan,
            source_fingerprint=initial_fingerprint,
            plan_fingerprint=_plan_fingerprint(plan),
            results=(),
            artifacts=(),
            comparison=comparison,
            limitations=limitations,
        )

    snapshot_context = (
        nullcontext(workspace_source)
        if workspace_source is not None
        else materialize_workspace(root)
    )
    with snapshot_context as snapshot_path:
        snapshot_fingerprint = fingerprint_repository(snapshot_path)
        plan = reviewed_plan or plan_verification(snapshot_path, profile=profile)
        if snapshot_fingerprint != initial_fingerprint:
            classification, comparison, limitations = _classify(
                plan, (), (), approved=True, source_unchanged=False
            )
            return ExperimentResult(
                classification=classification,
                profile=plan.profile,
                backend=backend,
                plan=plan,
                source_fingerprint=snapshot_fingerprint,
                plan_fingerprint=_plan_fingerprint(plan),
                results=(),
                artifacts=(),
                comparison=comparison,
                limitations=limitations,
            )

        options = dict(executor_options or {})
        from .executor import sanitize_environment

        options.setdefault("launch_environment", sanitize_environment())
        options.setdefault("cancellation", Event())
        if options["cancellation"] is None:
            options["cancellation"] = Event()
        if event_sink is not None:
            options["event_sink"] = event_sink
        results: list[ExecutionResult] = []
        artifacts: list[ArtifactManifest] = []
        text_artifacts: list[dict[str, str]] = []
        archive_artifacts: list[dict[str, JSONValue]] = []
        snapshot_changed = False
        for number in (1, 2):
            # The snapshot is the reviewed source; verify it before every run so a
            # change after review (or between the two runs) cannot go unnoticed.
            if fingerprint_repository(snapshot_path) != snapshot_fingerprint:
                snapshot_changed = True
                break
            observed: list[ArtifactManifest] = []

            def observe(
                workspace: Path,
                observed: list[ArtifactManifest] = observed,
                number: int = number,
            ) -> None:
                try:
                    manifest = collect_artifacts(workspace, normalized_artifact_paths)
                except (ArtifactError, OSError) as error:
                    from .redaction import bounded_redact

                    manifest = empty_artifact_manifest(
                        normalized_artifact_paths, error=bounded_redact(str(error), max_chars=1000)
                    )
                observed.append(manifest)
                text_artifacts.append(capture_text_artifacts(workspace, manifest))
                archive_artifacts.append(capture_archive_artifacts(workspace, manifest))
                emit(
                    event_sink,
                    "artifacts",
                    f"{plan.profile}-run-{number}",
                    f"Collected {len(manifest.files)} selected files",
                )

            result = execute_plan(
                plan,
                approved=True,
                allow_host_exec=allow_host_exec,
                backend=backend,
                run_id=f"{plan.profile}-run-{number}",
                workspace_source=snapshot_path,
                workspace_observer=observe,
                **options,
            )
            results.append(result)
            artifacts.append(
                observed[0] if observed else empty_artifact_manifest(normalized_artifact_paths)
            )
            if not observed:
                text_artifacts.append({})
                archive_artifacts.append({})
            cancellation = options.get("cancellation")
            if result.status is VerificationStatus.CANCELED or (
                isinstance(cancellation, Event) and cancellation.is_set()
            ):
                break

        final_fingerprint = fingerprint_repository(root)
        source_unchanged = final_fingerprint == initial_fingerprint and not snapshot_changed
        result_items = tuple(results)
        artifact_items = tuple(artifacts)
        classification, comparison, limitations = _classify(
            plan,
            result_items,
            artifact_items,
            approved=True,
            source_unchanged=source_unchanged,
        )
        if len(artifact_items) == 2:
            comparison["differences"] = compare_artifact_details(
                artifact_items[0],
                artifact_items[1],
                text_artifacts[0],
                text_artifacts[1],
                archive_artifacts[0],
                archive_artifacts[1],
            )
            before = {item.path: item for item in artifact_items[0].files}
            after = {item.path: item for item in artifact_items[1].files}
            total = sum(
                before.get(path) != after.get(path) for path in before.keys() | after.keys()
            )
            total += len(set(artifact_items[0].directories) ^ set(artifact_items[1].directories))
            comparison["difference_count"] = total
            differences = comparison["differences"]
            assert isinstance(differences, list)
            comparison["differences_truncated"] = total > len(differences)
        emit(event_sink, "comparison", "experiment", classification)
        return ExperimentResult(
            classification=classification,
            profile=plan.profile,
            backend=backend,
            plan=plan,
            source_fingerprint=snapshot_fingerprint,
            plan_fingerprint=_plan_fingerprint(plan),
            results=result_items,
            artifacts=artifact_items,
            comparison=comparison,
            limitations=limitations,
            image_reference=str(
                options.get("docker_image") or docker_image_for_profile(plan.profile)
            )
            if backend == "docker"
            else None,
        )


__all__ = [
    "EXPERIMENT_SCHEMA_VERSION",
    "ExperimentResult",
    "ExperimentStatus",
    "run_experiment",
]
