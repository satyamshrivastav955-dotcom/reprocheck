"""Human-facing renderings of a result: a pull-request comment and a README badge."""

from __future__ import annotations

from typing import Final

from ..models import JSONValue
from .result import build_result
from .view import ExperimentView

COMMENT_MARKER: Final[str] = "<!-- reprocheck:comment -->"

_HEADLINES: Final[dict[str, str]] = {
    "reproducible": "REPRODUCIBLE",
    "drift": "DRIFT DETECTED",
    "failed": "VERIFICATION FAILED",
    "inconclusive": "NOT ESTABLISHED",
}
_SUMMARY: Final[dict[str, str]] = {
    "reproducible": "Two independent clean runs produced identical selected artifacts.",
    "drift": "Both runs passed, but the selected artifacts differ between them.",
    "failed": "A run failed its verification command, so artifacts were not compared.",
    "inconclusive": "No reproducibility conclusion could be reached.",
}
_COLORS: Final[dict[str, str]] = {
    "reproducible": "brightgreen",
    "drift": "red",
    "failed": "orange",
    "inconclusive": "lightgrey",
}
_BADGE_MESSAGE: Final[dict[str, str]] = {
    "reproducible": "verified",
    "drift": "drift",
    "failed": "failed",
    "inconclusive": "unverified",
}


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def build_comment(view: ExperimentView) -> str:
    """Markdown for a pull-request comment; the marker lets the Action update it in place."""

    result = build_result(view)
    verdict = str(result["verdict"])
    image = result.get("image")
    image_text = image.get("reference", "") if isinstance(image, dict) else ""
    lines = [
        COMMENT_MARKER,
        f"### ReproCheck: {_HEADLINES[verdict]}",
        "",
        _SUMMARY[verdict],
        "",
        f"`{result['profile']}` on `{result['backend']}`"
        + (f", image `{image_text}`" if image_text else "")
        + f", source `{view.receipt.content.digest[:12]}`.",
    ]
    differences = result["differences"]
    if isinstance(differences, list) and differences:
        lines += ["", "| Changed artifact | Run 1 | Run 2 |", "|---|---|---|"]
        for item in differences[:10]:
            if isinstance(item, dict):
                lines.append(
                    f"| `{_cell(item.get('path'))}` | `{str(item.get('before_sha256'))[:12]}` "
                    f"| `{str(item.get('after_sha256'))[:12]}` |"
                )
        total = result.get("difference_count")
        if isinstance(total, int) and total > len(differences[:10]):
            lines.append(f"\n…and {total - 10} more.")
    causes = result["causes"]
    if isinstance(causes, list) and causes:
        lines += ["", "**Likely causes** (best evidence first)", ""]
        for cause in causes[:4]:
            if isinstance(cause, dict):
                lines.append(
                    f"- **{_cell(cause.get('title'))}** ({cause.get('confidence')}): "
                    f"{_cell(cause.get('advice'))}"
                )
    limitations = result["limitations"]
    if isinstance(limitations, list) and limitations:
        lines += ["", "<details><summary>Limits of this result</summary>", ""]
        lines += [f"- {_cell(item)}" for item in limitations[:8]]
        lines += ["", "</details>"]
    receipt = result["receipt"]
    if isinstance(receipt, dict) and receipt.get("canonical_sha256"):
        lines += ["", f"<sub>Receipt `{str(receipt['canonical_sha256'])[:16]}`</sub>"]
    return "\n".join(lines) + "\n"


def build_badge(view: ExperimentView) -> dict[str, JSONValue]:
    """A shields.io endpoint document (https://shields.io/badges/endpoint-badge)."""

    verdict = view.verdict
    return {
        "schemaVersion": 1,
        "label": "reproducible build",
        "message": _BADGE_MESSAGE[verdict],
        "color": _COLORS[verdict],
    }


__all__ = ["COMMENT_MARKER", "build_badge", "build_comment"]
