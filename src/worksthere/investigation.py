"""Read-only use cases for portable receipt and live artifact investigation."""

from __future__ import annotations

from pathlib import Path

from .comparisons import capture_archive_artifacts, capture_text_artifacts, compare_artifact_details
from .models import JSONValue
from .receipts import load_receipt, validate_receipt
from .verification.artifacts import artifacts_match, collect_artifacts


def receipt_diff(path: Path) -> dict[str, JSONValue]:
    receipt = load_receipt(path)
    validation = validate_receipt(receipt)
    if not validation.valid:
        raise ValueError("invalid receipt: " + "; ".join(validation.errors))
    experiment = receipt.integrity.details.get("experiment")
    if not isinstance(experiment, dict) or not isinstance(experiment.get("comparison"), dict):
        raise ValueError("Receipt has no experiment comparison; run experiment --artifact PATH.")
    comparison = experiment["comparison"]
    assert isinstance(comparison, dict)
    return {
        "schema_version": "artifact-diff-v1",
        "classification": experiment.get("classification"),
        "comparison": comparison,
        "source": receipt.content.to_dict(),
        "limitations": (
            "Only bounded redacted explanations were retained; full artifacts are not stored."
        ),
    }


def live_diff(first: Path, second: Path, artifacts: tuple[str, ...]) -> dict[str, JSONValue]:
    if not artifacts:
        raise ValueError("Select workspace-relative outputs with --artifact PATH.")
    left, right = collect_artifacts(first, artifacts), collect_artifacts(second, artifacts)
    differences = compare_artifact_details(
        left,
        right,
        capture_text_artifacts(first, left),
        capture_text_artifacts(second, right),
        capture_archive_artifacts(first, left),
        capture_archive_artifacts(second, right),
    )
    complete = left.complete and right.complete
    equal = artifacts_match(left, right)
    return {
        "schema_version": "artifact-diff-v1",
        "classification": "matched" if equal else "drift_detected" if complete else "incomplete",
        "comparison": {
            "artifact_equal": equal,
            "artifact_manifests": [left.to_dict(), right.to_dict()],
            "differences": differences,
        },
        "limitations": (
            "Live directories are observations, not approved independent verification runs."
        ),
    }


def render_investigation(
    value: dict[str, JSONValue],
    format: str = "terminal",
    *,
    verbose: bool = False,
    width: int | None = None,
) -> str:
    """Render a diff result; the terminal layout lives in ``terminal.render``."""

    from .models import dumps_json
    from .terminal.render import render_investigation as render_screen
    from .terminal.style import terminal_width

    if format == "json":
        return dumps_json(value, indent=2) + "\n"
    text = render_screen(value, width=width or terminal_width(), verbose=verbose)
    if format == "markdown":
        fence = "`" * 3
        return "# Artifact investigation\n\n" + fence + "text\n" + text + fence + "\n"
    return text
