"""WorksThere: does a project work on somebody else's computer?"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ._version import __version__

if TYPE_CHECKING:
    from .models import (
        Assessment,
        CheckCategory,
        CheckSpec,
        CommandExecution,
        CommandSpec,
        ContentFingerprint,
        DiscoverySummary,
        Ecosystem,
        EnvironmentFingerprint,
        Evidence,
        EvidenceReceipt,
        Finding,
        IntegrityMetadata,
        RepoFile,
        Report,
        RepositoryIdentity,
        ResultState,
        Severity,
        VerificationClass,
        VerificationRun,
        dumps_json,
        finding_fingerprint,
        model_to_dict,
        model_to_json,
        to_json,
        to_json_dict,
    )

__all__ = [
    "Assessment",
    "CheckCategory",
    "CheckSpec",
    "CommandExecution",
    "CommandSpec",
    "ContentFingerprint",
    "DiscoverySummary",
    "Ecosystem",
    "EnvironmentFingerprint",
    "Evidence",
    "EvidenceReceipt",
    "Finding",
    "IntegrityMetadata",
    "RepoFile",
    "Report",
    "RepositoryIdentity",
    "ResultState",
    "Severity",
    "VerificationClass",
    "VerificationRun",
    "__version__",
    "dumps_json",
    "finding_fingerprint",
    "model_to_dict",
    "model_to_json",
    "to_json",
    "to_json_dict",
]


def __getattr__(name: str) -> Any:
    """Load the domain models when they are used, so that the command starts quickly."""

    if name in __all__:
        from . import models

        return getattr(models, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
