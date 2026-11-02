"""One place that turns a report summary into a status word and a verdict sentence.

Words are fixed so that every command speaks the same vocabulary.  The functions
are pure and read only fields that the workflow already records.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import Report

# Every pair status and verification status the engine can record must be listed
# here; tests enumerate the enums and fail when a value has no word.
PAIR_WORDS: dict[str, str] = {
    "reproducible": "MATCH",
    "drift_detected": "DRIFT",
    "pass_fail_disagreement": "DISAGREE",
    "both_failed": "FAILED",
    "infrastructure_failure": "BLOCKED",
    "comparison_invalid": "INCOMPLETE",
    "incomplete": "INCOMPLETE",
    "plan_only": "PREVIEW",
}
VERIFICATION_WORDS: dict[str, str] = {
    "pass": "PASS",
    "fail": "FAILED",
    "prepared": "PREPARED",
    "denied": "PREVIEW",
    "canceled": "CANCELED",
    "blocked": "BLOCKED",
    "infra_error": "BLOCKED",
    "acquisition_failed": "BLOCKED",
    "timeout": "TIMED OUT",
}


@dataclass(frozen=True)
class Status:
    word: str
    sentence: str


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _differences(report: Report) -> tuple[int | None, int | None]:
    """Return (changed, selected) file counts when the comparison recorded them."""

    comparison = report.summary.get("experiment_comparison")
    if not isinstance(comparison, dict):
        return None, None
    items = comparison.get("differences")
    changed = _count(comparison.get("difference_count"))
    if changed is None and isinstance(items, list):
        changed = len(items)
    selected: int | None = None
    manifests = comparison.get("artifact_manifests")
    if isinstance(manifests, list) and manifests and isinstance(manifests[0], dict):
        files = manifests[0].get("files")
        if isinstance(files, list):
            selected = len(files)
    return changed, selected


def _any_timeout(report: Report) -> bool:
    return any(c.timed_out for run in report.verification_runs for c in run.commands)


def result_status(report: Report) -> Status | None:
    """Status for a verify/experiment/preview report, or ``None`` for a static scan."""

    summary = report.summary
    pair = summary.get("experiment_status")
    verification = summary.get("verification_status")
    if summary.get("workflow_state") == "plan_only":
        return Status("PREVIEW", "Nothing has been executed. Approval is required.")
    if summary.get("workflow_canceled"):
        return Status("CANCELED", "Stopped by the user. Partial evidence was saved.")
    if _any_timeout(report):
        return Status("TIMED OUT", "A command exceeded its time limit.")
    runs = _count(summary.get("experiment_run_count"))
    if isinstance(pair, str):
        word = PAIR_WORDS.get(pair, "INCOMPLETE")
        passed = _count(summary.get("experiment_runs_passed")) or 0
        if word == "MATCH":
            return Status(
                word, f"Selected artifacts were identical in {runs or 2} independent runs."
            )
        if word == "DRIFT":
            changed, selected = _differences(report)
            if changed is not None and selected:
                detail = f"{changed} of {_plural(selected, 'selected file')} differ"
                detail = detail.replace("differ", "differs") if changed == 1 else detail
                return Status(word, f"Both runs passed; {detail}.")
            return Status(word, "Both runs passed; selected artifacts differ.")
        if word == "DISAGREE":
            return Status(word, "One run passed and one failed. Treat as unstable, not as drift.")
        if word == "FAILED":
            return Status(word, "Verification failed in both runs. Artifacts were not compared.")
        if word == "BLOCKED":
            return Status(word, "Could not verify. Nothing was established about the artifacts.")
        if pair == "comparison_invalid":
            return Status(word, "The two runs could not be compared. This is not a match.")
        return Status(word, f"Evidence is incomplete ({passed} of {runs or 2} runs passed).")
    if isinstance(verification, str):
        word = VERIFICATION_WORDS.get(verification, "INCOMPLETE")
        sentences = {
            "PASS": "Verification passed in 1 run. Artifacts were not compared.",
            "FAILED": "Verification failed.",
            "PREPARED": "Environment prepared; no verification command ran.",
            "PREVIEW": "Nothing has been executed. Approval is required.",
            "CANCELED": "Stopped by the user. Partial evidence was saved.",
            "BLOCKED": "Could not verify. Dependencies or the backend were unavailable.",
            "TIMED OUT": "A command exceeded its time limit.",
        }
        return Status(word, sentences.get(word, "Evidence is incomplete."))
    return None
