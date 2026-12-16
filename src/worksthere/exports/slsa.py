"""SLSA v1 build provenance as an in-toto Statement v1.

The statement is *unsigned*, and WorksThere is not a trusted builder, so no SLSA build
level is claimed.  What it records is narrower and checkable: these artifact digests
came out of two independent clean runs of this source snapshot in this image and the
runs agreed.  Sign it with Sigstore (``cosign attest-blob``) or GitHub artifact
attestations if a signed statement is needed.

A statement is produced only for a ``reproducible`` experiment; subject digests from a
drifting build would be ambiguous.
"""

from __future__ import annotations

from typing import Any, Final, cast

from ..models import JSONValue
from .view import ExperimentView, ExportError, tool_info

STATEMENT_TYPE: Final[str] = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE: Final[str] = "https://slsa.dev/provenance/v1"
BUILD_TYPE: Final[str] = (
    "https://github.com/satyamshrivastav955-dotcom/reprocheck/buildtypes/two-run-verification/v1"
)


def _sha256_hex(value: object) -> str | None:
    text = str(value or "")
    text = text.removeprefix("sha256:")
    return text if len(text) == 64 and all(c in "0123456789abcdef" for c in text) else None


def build_provenance(view: ExperimentView) -> dict[str, JSONValue]:
    if view.classification != "reproducible":
        raise ExportError(
            "provenance is only produced for a reproducible result; this experiment is "
            f"'{view.classification}'"
        )
    manifests = view.manifests
    if len(manifests) != 2 or not all(item.get("complete") for item in manifests):
        raise ExportError("the receipt lacks two complete artifact manifests")
    subjects: list[JSONValue] = [
        {"name": str(item["path"]), "digest": {"sha256": str(item["sha256"])}}
        for item in manifests[0].get("files", [])
    ]
    if not subjects:
        raise ExportError("the receipt lists no artifact files")

    tool = tool_info()
    receipt = view.receipt
    dependencies: list[JSONValue] = [
        {
            "name": "source-snapshot",
            "digest": {"sha256": receipt.content.digest},
            "annotations": {
                "algorithm": receipt.content.algorithm,
                "fileCount": receipt.content.file_count,
            },
        }
    ]
    image: dict[str, Any] = view.image
    image_digest = _sha256_hex(image.get("id"))
    if image_digest:
        dependencies.append(
            {
                "name": "builder-image",
                "uri": f"docker://{image.get('reference', 'unknown')}",
                "digest": {"sha256": image_digest},
            }
        )
    comparison = view.comparison
    external: dict[str, JSONValue] = {
        "profile": view.profile,
        "ecosystem": view.ecosystem,
        "backend": str(view.experiment.get("backend", "unknown")),
        "artifacts": list(manifests[0].get("requested_paths") or []),
        "worksthere": {
            "classification": view.classification,
            "independent_runs": len(receipt.verification_runs),
            "variation": comparison.get("variation"),
            "limitations": [cast(JSONValue, item) for item in view.limitations[:20]],
        },
    }
    metadata: dict[str, JSONValue] = {"invocationId": receipt.receipt_id}
    if view.started_at:
        metadata["startedOn"] = view.started_at
    if view.finished_at:
        metadata["finishedOn"] = view.finished_at
    byproducts: list[JSONValue] = []
    if view.receipt_hash:
        byproducts.append(
            {
                "name": "worksthere-receipt",
                "digest": {"sha256": view.receipt_hash},
                "mediaType": "application/json",
            }
        )
    return {
        "_type": STATEMENT_TYPE,
        "subject": subjects,
        "predicateType": PREDICATE_TYPE,
        "predicate": {
            "buildDefinition": {
                "buildType": BUILD_TYPE,
                "externalParameters": external,
                "internalParameters": {"toolVersion": tool["version"]},
                "resolvedDependencies": dependencies,
            },
            "runDetails": {
                "builder": {
                    "id": f"{tool['uri']}@{tool['version']}",
                    "version": {"worksthere": tool["version"]},
                },
                "metadata": metadata,
                "byproducts": byproducts,
            },
        },
    }


__all__ = ["BUILD_TYPE", "PREDICATE_TYPE", "STATEMENT_TYPE", "build_provenance"]
