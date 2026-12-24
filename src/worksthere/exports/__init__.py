"""Exporters that turn an experiment receipt into formats other tools consume."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from ..models import EvidenceReceipt, JSONValue
from .comment import COMMENT_MARKER, build_badge, build_comment
from .cyclonedx import build_cyclonedx
from .result import RESULT_SCHEMA_VERSION, build_result
from .sarif import build_sarif
from .slsa import build_provenance
from .view import ExperimentView, ExportError, view_receipt

FORMATS: Final[tuple[str, ...]] = ("result", "sarif", "slsa", "cyclonedx", "badge")
TEXT_FORMATS: Final[tuple[str, ...]] = ("comment",)


def export_receipt(
    receipt: EvidenceReceipt, output_format: str, repository: Path | None = None
) -> dict[str, JSONValue]:
    """Render ``receipt`` as one of :data:`FORMATS`."""

    view = view_receipt(receipt)
    if output_format == "result":
        return build_result(view)
    if output_format == "sarif":
        return build_sarif(view)
    if output_format == "slsa":
        return build_provenance(view)
    if output_format == "cyclonedx":
        return build_cyclonedx(view, repository)
    if output_format == "badge":
        return build_badge(view)
    raise ExportError(f"unknown export format {output_format!r}; choose from {', '.join(FORMATS)}")


def export_text(receipt: EvidenceReceipt, output_format: str) -> str:
    """Render ``receipt`` in one of :data:`TEXT_FORMATS`."""

    if output_format == "comment":
        return build_comment(view_receipt(receipt))
    raise ExportError(f"unknown text format {output_format!r}; choose from comment")


__all__ = [
    "COMMENT_MARKER",
    "TEXT_FORMATS",
    "export_text",
    "FORMATS",
    "RESULT_SCHEMA_VERSION",
    "ExperimentView",
    "ExportError",
    "build_cyclonedx",
    "build_provenance",
    "build_result",
    "build_sarif",
    "export_receipt",
    "view_receipt",
]
