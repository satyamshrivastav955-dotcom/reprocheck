"""A read-only view over an experiment receipt, shared by every exporter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from .. import __version__
from ..models import EvidenceReceipt
from ..receipts.canonical import CANONICAL_HASH_KEY

TOOL_NAME: Final[str] = "worksthere"
TOOL_URI: Final[str] = "https://github.com/satyamshrivastav955-dotcom/reprocheck"

# One manifest per profile, used to anchor findings to a file that exists in the repository.
PROFILE_MANIFEST: Final[dict[str, str]] = {
    "python-uv": "pyproject.toml",
    "python-pip-editable": "pyproject.toml",
    "python-build": "pyproject.toml",
    "node-npm": "package.json",
    "node-pnpm": "package.json",
    "node-yarn": "package.json",
    "rust-cargo": "Cargo.toml",
    "go": "go.mod",
    "maven": "pom.xml",
    "gradle": "build.gradle",
    "generic": "worksthere.toml",
    "make": "Makefile",
}

VERDICTS: Final[dict[str, str]] = {
    "reproducible": "reproducible",
    "drift_detected": "drift",
    "pass_fail_disagreement": "failed",
    "both_failed": "failed",
    "infrastructure_failure": "inconclusive",
    "comparison_invalid": "inconclusive",
    "incomplete": "inconclusive",
    "plan_only": "inconclusive",
}


class ExportError(ValueError):
    """Raised when a receipt cannot be exported in the requested format."""


@dataclass(frozen=True)
class ExperimentView:
    receipt: EvidenceReceipt
    experiment: dict[str, Any]

    @property
    def classification(self) -> str:
        return str(self.experiment.get("classification", "incomplete"))

    @property
    def verdict(self) -> str:
        return VERDICTS.get(self.classification, "inconclusive")

    @property
    def profile(self) -> str:
        return str(self.experiment.get("profile", "unspecified"))

    @property
    def ecosystem(self) -> str:
        return str(self.experiment.get("ecosystem", "unknown"))

    @property
    def manifests(self) -> list[dict[str, Any]]:
        value = self.experiment.get("artifacts")
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    @property
    def comparison(self) -> dict[str, Any]:
        value = self.experiment.get("comparison")
        return value if isinstance(value, dict) else {}

    @property
    def differences(self) -> list[dict[str, Any]]:
        value = self.comparison.get("differences")
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    @property
    def causes(self) -> list[dict[str, Any]]:
        value = self.comparison.get("causes")
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    @property
    def limitations(self) -> list[str]:
        merged: list[str] = []
        for source in (
            self.experiment.get("limitations"),
            self.receipt.integrity.details.get("limitations"),
        ):
            if isinstance(source, list):
                merged.extend(str(item) for item in source if str(item) not in merged)
        return merged

    @property
    def receipt_hash(self) -> str | None:
        value = self.receipt.integrity.details.get(CANONICAL_HASH_KEY)
        return value if isinstance(value, str) else None

    @property
    def manifest_path(self) -> str:
        return PROFILE_MANIFEST.get(self.profile, "README.md")

    @property
    def image(self) -> dict[str, Any]:
        details = self.receipt.integrity.details
        contract = details.get("reviewed_contract")
        evidence = contract.get("image_evidence") if isinstance(contract, dict) else None
        identity: dict[str, Any] = dict(evidence) if isinstance(evidence, dict) else {}
        reference = contract.get("image_reference") if isinstance(contract, dict) else None
        if not isinstance(reference, str):
            reference = self.experiment.get("image")
        if isinstance(reference, str):
            identity["reference"] = reference
        return identity

    @property
    def started_at(self) -> str | None:
        times = [run.started_at for run in self.receipt.verification_runs if run.started_at]
        return min(times) if times else None

    @property
    def finished_at(self) -> str | None:
        times = [run.finished_at for run in self.receipt.verification_runs if run.finished_at]
        return max(times) if times else None


def view_receipt(receipt: EvidenceReceipt) -> ExperimentView:
    experiment = receipt.integrity.details.get("experiment")
    if not isinstance(experiment, dict):
        raise ExportError(
            "this receipt records no two-run experiment; export needs a receipt written by "
            "`worksthere experiment --receipt FILE`"
        )
    return ExperimentView(receipt, experiment)


def tool_info() -> dict[str, str]:
    return {"name": TOOL_NAME, "version": __version__, "uri": TOOL_URI}


__all__ = [
    "ExperimentView",
    "ExportError",
    "PROFILE_MANIFEST",
    "TOOL_NAME",
    "TOOL_URI",
    "VERDICTS",
    "tool_info",
    "view_receipt",
]
