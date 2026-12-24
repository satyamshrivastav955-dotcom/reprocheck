"""SARIF 2.1.0 output, so drift shows up in GitHub code scanning and other SARIF viewers.

Build outputs are not files in the repository, so each result is anchored at the
project's manifest (Cargo.toml, package.json, go.mod, ...) and names the drifting
artifact as a logical location.  The partial fingerprint is stable across runs, which
lets code scanning track the same drift as one alert over time.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any, Final

from ..models import JSONValue
from .view import ExperimentView, tool_info

SARIF_VERSION: Final[str] = "2.1.0"
SARIF_SCHEMA: Final[str] = "https://json.schemastore.org/sarif-2.1.0.json"

RULES: Final[list[dict[str, JSONValue]]] = [
    {
        "id": "RC-DRIFT-001",
        "name": "ArtifactDriftBetweenCleanRuns",
        "shortDescription": {"text": "Artifact differs between two clean runs"},
        "fullDescription": {
            "text": "Two independent clean runs of the same source passed but produced a "
            "different selected artifact, so the build is not reproducible under the "
            "recorded conditions."
        },
        "help": {
            "text": "Read the causes attached to the result and apply the advice for the "
            "strongest one. Rerun with --vary all --attribute to test environment factors.",
        },
        "defaultConfiguration": {"level": "error"},
        "properties": {"tags": ["reproducibility", "supply-chain"]},
    },
    {
        "id": "RC-VERIFY-001",
        "name": "VerificationFailed",
        "shortDescription": {"text": "Verification command failed"},
        "fullDescription": {
            "text": "At least one run failed its verification command, so its artifacts "
            "cannot be compared meaningfully."
        },
        "defaultConfiguration": {"level": "error"},
        "properties": {"tags": ["reproducibility"]},
    },
    {
        "id": "RC-INCONCLUSIVE-001",
        "name": "ReproducibilityNotEstablished",
        "shortDescription": {"text": "Reproducibility could not be established"},
        "fullDescription": {
            "text": "The experiment did not reach a reproducible or drift conclusion: "
            "evidence was missing, a backend failed or the comparison was invalid."
        },
        "defaultConfiguration": {"level": "warning"},
        "properties": {"tags": ["reproducibility"]},
    },
]


def _fingerprint(rule: str, view: ExperimentView, subject: str) -> str:
    return sha256(f"{rule}\x00{view.profile}\x00{subject}".encode()).hexdigest()


def _location(view: ExperimentView, artifact: str | None) -> dict[str, JSONValue]:
    location: dict[str, JSONValue] = {
        "physicalLocation": {
            "artifactLocation": {"uri": view.manifest_path, "uriBaseId": "%SRCROOT%"},
            "region": {"startLine": 1},
        }
    }
    if artifact:
        location["logicalLocations"] = [
            {"name": artifact, "fullyQualifiedName": f"artifact:{artifact}", "kind": "resource"}
        ]
    return location


def _cause_text(view: ExperimentView) -> str:
    causes = view.causes
    if not causes:
        return ""
    top = causes[0]
    return (
        f" Likely cause ({top.get('confidence')}): {top.get('title')}. {top.get('advice', '')}"
    ).rstrip()


def _result(
    rule: str,
    level: str,
    message: str,
    view: ExperimentView,
    subject: str,
    artifact: str | None,
    properties: dict[str, JSONValue] | None = None,
) -> dict[str, JSONValue]:
    result: dict[str, JSONValue] = {
        "ruleId": rule,
        "level": level,
        "message": {"text": message},
        "locations": [_location(view, artifact)],
        "partialFingerprints": {"worksthereFinding/v1": _fingerprint(rule, view, subject)},
    }
    if properties:
        result["properties"] = properties
    return result


def build_sarif(view: ExperimentView) -> dict[str, JSONValue]:
    """Render an experiment receipt as a SARIF 2.1.0 log."""

    results: list[JSONValue] = []
    cause_summary: list[JSONValue] = [
        {key: cause.get(key) for key in ("id", "title", "confidence", "advice")}
        for cause in view.causes[:5]
    ]
    if view.verdict == "drift":
        tail = _cause_text(view)
        changed = [item for item in view.differences if item.get("path")]
        for item in changed or [{"path": None}]:
            path = item.get("path")
            name = f"'{path}'" if path else "the selected artifacts"
            results.append(
                _result(
                    "RC-DRIFT-001",
                    "error",
                    f"{name} differs between two clean {view.profile} runs.{tail}",
                    view,
                    str(path or "*"),
                    str(path) if path else None,
                    {
                        "before_sha256": item.get("before_sha256"),
                        "after_sha256": item.get("after_sha256"),
                        "causes": cause_summary,
                    },
                )
            )
    elif view.verdict == "failed":
        results.append(
            _result(
                "RC-VERIFY-001",
                "error",
                f"The {view.profile} verification failed ({view.classification}); "
                "artifacts were not compared.",
                view,
                view.classification,
                None,
            )
        )
    elif view.verdict == "inconclusive":
        reason = view.comparison.get("reason") or view.classification
        results.append(
            _result(
                "RC-INCONCLUSIVE-001",
                "warning",
                f"Reproducibility could not be established ({reason}).",
                view,
                str(reason),
                None,
            )
        )

    tool = tool_info()
    run: dict[str, Any] = {
        "tool": {
            "driver": {
                "name": "WorksThere",
                "version": tool["version"],
                "semanticVersion": tool["version"],
                "informationUri": tool["uri"],
                "rules": RULES,
            }
        },
        "automationDetails": {"id": f"worksthere/{view.profile}/"},
        "invocations": [
            {
                "executionSuccessful": view.verdict in {"reproducible", "drift"},
                "startTimeUtc": view.started_at,
                "endTimeUtc": view.finished_at,
            }
        ],
        "results": results,
        "properties": {
            "classification": view.classification,
            "verdict": view.verdict,
            "profile": view.profile,
            "backend": view.experiment.get("backend"),
            "receipt": view.receipt.receipt_id,
            "receipt_canonical_sha256": view.receipt_hash,
        },
    }
    for invocation in run["invocations"]:
        for key in ("startTimeUtc", "endTimeUtc"):
            if invocation[key] is None:
                del invocation[key]
    return {"$schema": SARIF_SCHEMA, "version": SARIF_VERSION, "runs": [run]}


__all__ = ["RULES", "SARIF_SCHEMA", "SARIF_VERSION", "build_sarif"]
