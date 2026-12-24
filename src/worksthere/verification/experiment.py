"""Two-run reproducibility experiments built on the existing verifier."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any, Final, cast

from ..application.events import EventSink, emit
from ..comparisons import (
    capture_archive_artifacts,
    capture_binary_strings,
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
    docker_image_for_plan,
    execute_plan,
    verification_completed,
)
from .planner import PlanPhase, VerificationPlan, plan_verification
from .variation import (
    NOT_VARIED,
    RunVariation,
    baseline_description,
    baseline_for,
    single_factor,
    variation_for,
)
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


_ML_MANIFESTS = (
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    "Pipfile",
    "environment.yml",
    "package.json",
    "Cargo.toml",
    "go.mod",
)


def _manifest_texts(root: Path) -> list[str]:
    """Bounded text of dependency manifests, for the static ML/GPU hint only."""

    texts: list[str] = []
    for name in _ML_MANIFESTS:
        path = root / name
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 512 * 1024:
                texts.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return texts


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
            "mode": "two-run",
            "ecosystem": self.plan.ecosystem.value,
            "classification": self.classification,
            "profile": self.profile,
            "backend": self.backend,
            "image": self.image_reference
            or (docker_image_for_plan(self.plan) if self.backend == "docker" else None),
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
    variation_factors: tuple[str, ...] = (),
    attribute: bool = False,
) -> ExperimentResult:
    """Capture one source snapshot and attempt the same plan twice.

    ``variation_factors`` changes those environment inputs for the second run (Docker
    only).  With ``attribute``, a drift under variation triggers extra runs that say
    whether the baseline repeats and which single factor reproduces the difference.
    """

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
        if variation_factors and backend != "docker":
            raise ValueError("environment variation requires the docker backend")
        results: list[ExecutionResult] = []
        artifacts: list[ArtifactManifest] = []
        text_artifacts: list[dict[str, str]] = []
        archive_artifacts: list[dict[str, JSONValue]] = []
        string_artifacts: list[dict[str, list[str]]] = []
        snapshot_changed = False

        def perform(
            label: str, variation: RunVariation | None
        ) -> tuple[
            ExecutionResult,
            ArtifactManifest,
            dict[str, str],
            dict[str, JSONValue],
            dict[str, list[str]],
        ]:
            """One run in its own workspace, with its artifacts observed before cleanup."""

            captured: dict[str, Any] = {}

            def observe(workspace: Path) -> None:
                try:
                    manifest = collect_artifacts(workspace, normalized_artifact_paths)
                except (ArtifactError, OSError) as error:
                    from .redaction import bounded_redact

                    manifest = empty_artifact_manifest(
                        normalized_artifact_paths, error=bounded_redact(str(error), max_chars=1000)
                    )
                captured["manifest"] = manifest
                captured["text"] = capture_text_artifacts(workspace, manifest)
                captured["archives"] = capture_archive_artifacts(workspace, manifest)
                captured["strings"] = capture_binary_strings(workspace, manifest)
                emit(
                    event_sink,
                    "artifacts",
                    label,
                    f"Collected {len(manifest.files)} selected files",
                )

            run_options = dict(options)
            if variation is not None:
                run_options["variation"] = variation
            result = execute_plan(
                plan,
                approved=True,
                allow_host_exec=allow_host_exec,
                backend=backend,
                run_id=label,
                workspace_source=snapshot_path,
                workspace_observer=observe,
                **run_options,
            )
            return (
                result,
                captured.get("manifest") or empty_artifact_manifest(normalized_artifact_paths),
                captured.get("text") or {},
                captured.get("archives") or {},
                captured.get("strings") or {},
            )

        baseline_cpus = str(options.get("docker_cpus") or "1")
        second_variation = (
            variation_for(variation_factors, baseline_cpus) if variation_factors else None
        )
        first_variation = baseline_for(variation_factors)
        for number in (1, 2):
            # The snapshot is the reviewed source; verify it before every run so a
            # change after review (or between the two runs) cannot go unnoticed.
            if fingerprint_repository(snapshot_path) != snapshot_fingerprint:
                snapshot_changed = True
                break
            result, manifest, text, archive, strings = perform(
                f"{plan.profile}-run-{number}", second_variation if number == 2 else first_variation
            )
            results.append(result)
            artifacts.append(manifest)
            text_artifacts.append(text)
            archive_artifacts.append(archive)
            string_artifacts.append(strings)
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
                string_artifacts[0],
                string_artifacts[1],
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
        if variation_factors and second_variation is not None:
            comparison["variation"] = {
                "factors": list(variation_factors),
                "run_1": cast("dict[str, JSONValue]", baseline_description(variation_factors)),
                "run_2": cast("dict[str, JSONValue]", second_variation.describe()),
                "not_varied": list(NOT_VARIED),
            }
        attribution: dict[str, Any] | None = None
        if classification == ExperimentStatus.DRIFT_DETECTED:
            if not variation_factors:
                # Two identical configurations disagreed: the build changes on its own.
                attribution = {"control": {"equal": False, "source": "run_2"}, "factors": {}}
            elif attribute and artifact_items[0].digest is not None:
                attribution = {"control": {}, "factors": {}, "extra_runs": 0}
                extra = 0

                def attribution_run(name: str, variation: RunVariation | None) -> dict[str, Any]:
                    nonlocal extra
                    if fingerprint_repository(snapshot_path) != snapshot_fingerprint:
                        return {"equal": None, "reason": "source_changed"}
                    extra += 1
                    outcome, manifest, _, _, _ = perform(f"{plan.profile}-{name}", variation)
                    if outcome.status is not VerificationStatus.PASS or not manifest.complete:
                        return {"equal": None, "reason": f"run_{outcome.status.value}"}
                    return {
                        "equal": artifacts_match(artifact_items[0], manifest),
                        "digest": manifest.digest,
                    }

                attribution["control"] = attribution_run("control", first_variation)
                if attribution["control"].get("equal") is True:
                    for factor in variation_factors:
                        attribution["factors"][factor] = attribution_run(
                            f"vary-{factor}",
                            single_factor(factor, variation_factors, baseline_cpus),
                        )
                attribution["extra_runs"] = extra
            if attribution is not None:
                comparison["attribution"] = attribution
        if classification == ExperimentStatus.DRIFT_DETECTED:
            from ..causes import analyze_causes, ml_markers_in
            from .profiles import get_profile

            spec = get_profile(plan.profile)
            comparison["causes"] = cast(
                "JSONValue",
                analyze_causes(
                    cast("list[JSONValue]", comparison.get("differences", [])),
                    ecosystem=plan.ecosystem,
                    attribution=attribution,
                    variation_factors=variation_factors,
                    verification_network=plan.verification_network_required,
                    ml_markers=ml_markers_in(_manifest_texts(snapshot_path)),
                    hints=spec.nondeterminism_hints if spec is not None else (),
                ),
            )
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
            image_reference=str(options.get("docker_image") or docker_image_for_plan(plan))
            if backend == "docker"
            else None,
        )


__all__ = [
    "EXPERIMENT_SCHEMA_VERSION",
    "ExperimentResult",
    "ExperimentStatus",
    "run_experiment",
]
