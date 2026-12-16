"""The versioned result document that CI systems and coding agents consume.

It is a deliberately small projection of a receipt: the verdict, the evidence behind
it and what to do next.  The receipt stays the authoritative record; this document
names the receipt hash so a consumer can tell which record it summarizes.
"""

from __future__ import annotations

from typing import Any, Final

from ..models import JSONValue
from .view import ExperimentView, tool_info

RESULT_SCHEMA_VERSION: Final[str] = "reprocheck-result-v1"
_PREVIEW_CHARS: Final[int] = 800

_NEXT_STEPS: Final[dict[str, list[str]]] = {
    "reproducible": [
        "Two runs under the recorded conditions produced identical selected artifacts.",
        "This does not prove reproducibility on other machines; see `limitations`.",
    ],
    "drift": [
        "Do not claim this project builds reproducibly.",
        "Read `causes` (best evidence first) and apply the advice for the top cause.",
        "Rerun with `--vary all --attribute` to find which environment factor matters.",
    ],
    "failed": [
        "Fix the failing verification command first; artifacts cannot be compared meaningfully.",
    ],
    "inconclusive": [
        "No reproducibility conclusion was reached. Read `limitations` and `reason`.",
        "Typical fixes: start Docker, install the profile image, or select --artifact paths.",
    ],
}


def _artifact_summary(view: ExperimentView) -> dict[str, JSONValue]:
    manifests = view.manifests
    runs: list[JSONValue] = [
        {
            "digest": manifest.get("digest"),
            "file_count": len(manifest.get("files") or []),
            "complete": bool(manifest.get("complete")),
            "missing": list(manifest.get("missing") or []),
        }
        for manifest in manifests
    ]
    requested = manifests[0].get("requested_paths") if manifests else []
    return {
        "requested": list(requested or []),
        "runs": runs,
        "equal": bool(view.comparison.get("artifact_equal")),
    }


def _difference(item: dict[str, Any]) -> dict[str, JSONValue]:
    preview = item.get("text_diff")
    entry: dict[str, JSONValue] = {
        "path": str(item.get("path", "")),
        "kind": str(item.get("kind", item.get("entry_type", "changed"))),
        "before_sha256": item.get("before_sha256"),
        "after_sha256": item.get("after_sha256"),
    }
    if isinstance(preview, str) and preview:
        entry["preview"] = preview[:_PREVIEW_CHARS]
    return entry


def build_result(view: ExperimentView) -> dict[str, JSONValue]:
    """Project an experiment receipt into ``reprocheck-result-v1``."""

    receipt = view.receipt
    runs: list[JSONValue] = [
        {
            "id": run.run_id,
            "state": run.state.value,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
        }
        for run in receipt.verification_runs
    ]
    comparison = view.comparison
    variation = comparison.get("variation")
    result: dict[str, JSONValue] = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "tool": dict(tool_info()),
        "verdict": view.verdict,
        "classification": view.classification,
        "reason": comparison.get("reason"),
        "profile": view.profile,
        "ecosystem": view.ecosystem,
        "backend": str(view.experiment.get("backend", "unknown")),
        "image": {
            key: value
            for key, value in view.image.items()
            if key in {"reference", "id", "os", "architecture"} and isinstance(value, str)
        },
        "source": {
            "digest": receipt.content.digest,
            "algorithm": receipt.content.algorithm,
            "file_count": receipt.content.file_count,
        },
        "runs": runs,
        "artifacts": _artifact_summary(view),
        "differences": [_difference(item) for item in view.differences],
        "difference_count": comparison.get("difference_count", len(view.differences)),
        "causes": [dict(item) for item in view.causes],
        "variation": variation if isinstance(variation, dict) else None,
        "attribution": comparison.get("attribution")
        if isinstance(comparison.get("attribution"), dict)
        else None,
        "limitations": list(view.limitations),
        "receipt": {"id": receipt.receipt_id, "canonical_sha256": view.receipt_hash},
        "next_steps": list(_NEXT_STEPS[view.verdict]),
        "safe_to_claim_reproducible": view.verdict == "reproducible",
    }
    return result


__all__ = ["RESULT_SCHEMA_VERSION", "build_result"]
