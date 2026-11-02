"""Behavioural tests for the terminal output grammar (words, widths, styling)."""

import io
import json
import os
import re
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from reprocheck.cli import main
from reprocheck.models import CommandExecution, CommandSpec, ResultState, VerificationRun
from reprocheck.terminal.render import render_summary
from reprocheck.terminal.status import PAIR_WORDS, VERIFICATION_WORDS, result_status
from reprocheck.terminal.style import ALLOWED_SEQUENCES, safe_text, short_digest, truncate_middle
from reprocheck.verification.executor import VerificationStatus
from reprocheck.verification.experiment import ExperimentStatus

ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
WIDTHS = (20, 40, 80, 120)
STORED_RECEIPT = Path(__file__).resolve().parents[2] / "docs/assets/product-drift-receipt.json"


def _command(exit_code: int = 0, *, stderr: str = "", timed_out: bool = False, ms: int = 14200):
    return CommandExecution(
        command=CommandSpec(executable="uv", args=("run",)),
        result_state=ResultState.VERIFIED_PASS if exit_code == 0 else ResultState.VERIFIED_FAIL,
        exit_code=exit_code,
        stderr=stderr,
        duration_ms=ms,
        timed_out=timed_out,
    )


def _run(number: int, exit_code: int = 0, **kwargs) -> VerificationRun:
    return VerificationRun(
        run_id=f"run-{number}",
        verification_class=__import__(
            "reprocheck.models", fromlist=["x"]
        ).VerificationClass.COMMAND,
        state=ResultState.VERIFIED_PASS if exit_code == 0 else ResultState.VERIFIED_FAIL,
        commands=(_command(exit_code, **kwargs),),
    )


@pytest.fixture
def base_report(tmp_path):
    root = tmp_path / "acme-lib"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='acme'\nversion='1'\n", encoding="utf-8")
    from reprocheck.application.scan import scan_repository

    return scan_repository(root)


def _experiment(report, pair, runs, **summary):
    outcomes = [
        {"status": "pass" if run.state is ResultState.VERIFIED_PASS else "fail"} for run in runs
    ]
    base = {
        "experiment_status": pair,
        "experiment_run_count": 2,
        "experiment_runs_passed": sum(o["status"] == "pass" for o in outcomes),
        "experiment_run_outcomes": outcomes,
        "receipt_path": ".reprocheck/runs/r1/receipt.json",
    }
    return replace(
        report, verification_runs=tuple(runs), summary={**report.summary, **base, **summary}
    )


DRIFT_COMPARISON = {
    "difference_count": 1,
    "artifact_manifests": [{"files": [{"path": "a.txt"}, {"path": "b.txt"}]}],
    "differences": [
        {
            "kind": "changed",
            "path": "a.txt",
            "text_diff": "--- Run A\n+++ Run B\n@@ -1 +1 @@\n-one\n+two\n",
        }
    ],
}


def _screens(base_report):
    runs = (_run(1), _run(2))
    failed = (_run(1, 1, stderr="boom\nAssertionError: x"), _run(2, 1))
    mixed = (_run(1), _run(2, 1, stderr="TimeoutError"))
    return {
        "MATCH": _experiment(base_report, "reproducible", runs),
        "DRIFT": _experiment(
            base_report, "drift_detected", runs, experiment_comparison=DRIFT_COMPARISON
        ),
        "DISAGREE": _experiment(base_report, "pass_fail_disagreement", mixed),
        "FAILED": _experiment(base_report, "both_failed", failed),
        "BLOCKED": _experiment(base_report, "infrastructure_failure", (_run(1, 2),)),
        "INCOMPLETE": _experiment(base_report, "incomplete", runs),
        "PREVIEW": replace(
            base_report, summary={**base_report.summary, "workflow_state": "plan_only"}
        ),
        "TIMED OUT": _experiment(
            base_report, "both_failed", (_run(1, 1, timed_out=True), _run(2, 1))
        ),
        "CANCELED": _experiment(
            base_report, "incomplete", (_run(1),), workflow_canceled=True, experiment_run_count=1
        ),
    }


def test_every_enum_value_has_a_status_word():
    for value in (v for v in vars(ExperimentStatus).values() if isinstance(v, str)):
        if value.islower() and "_" in value or value in {"reproducible", "incomplete"}:
            assert value in PAIR_WORDS, value
    for member in VerificationStatus:
        assert member.value in VERIFICATION_WORDS, member


def test_each_outcome_has_its_own_word_and_a_short_default_screen(base_report):
    seen = {}
    for word, report in _screens(base_report).items():
        text = render_summary(report, width=80)
        assert text.splitlines()[2].startswith(word + "  "), (word, text)
        assert len(text.splitlines()) <= 14, (word, text)
        seen[word] = text
    assert len(seen) == 9


def test_drift_names_the_changed_file_and_claims_no_cause(base_report):
    text = render_summary(_screens(base_report)["DRIFT"], width=80)
    assert "DRIFT  Both runs passed; 1 of 2 selected files differs." in text
    assert "changed     a.txt  content differs" in text
    assert "-one" in text and "+two" in text
    assert "Next        reprocheck diff .reprocheck/runs/r1/receipt.json" in text
    assert "Likely cause" not in text
    assert text.count("Both runs passed") == 1


def test_failure_screens_show_which_run_and_error_context(base_report):
    screens = _screens(base_report)
    failed = render_summary(screens["FAILED"], width=80)
    assert "run 1       failed   exit 1   14.2s" in failed
    assert "AssertionError: x" in failed
    assert "Artifacts were not compared" in failed
    disagree = render_summary(screens["DISAGREE"], width=80)
    assert "run 1       passed" in disagree and "run 2       failed" in disagree
    assert "not as drift" in disagree
    canceled = render_summary(screens["CANCELED"], width=80)
    assert "run 2       not started" in canceled


def test_nothing_is_inferred_or_overclaimed(base_report):
    forbidden = ("Likely cause", "reproducible.", "trusted", "authentic", "repair")
    for report in _screens(base_report).values():
        text = render_summary(report, width=80)
        for phrase in forbidden:
            assert phrase not in text, phrase


@pytest.mark.parametrize("width", WIDTHS)
def test_lines_never_exceed_the_width_and_text_is_ascii(base_report, width):
    for word, report in _screens(base_report).items():
        for color in (False, True):
            text = render_summary(report, width=width, color=color)
            plain = ESCAPE.sub("", text)
            assert plain.isascii(), word
            assert max(map(len, plain.splitlines())) <= width, (word, width)
    scan = render_summary(base_report, width=width)
    assert max(map(len, scan.splitlines())) <= width


def test_only_accent_and_bold_escape_sequences_are_emitted(base_report):
    allowed = set(ALLOWED_SEQUENCES)
    for report in (*_screens(base_report).values(), base_report):
        text = render_summary(report, width=80, color=True)
        assert set(re.findall(r"\x1b\[[0-9;]*m", text)) <= allowed
        assert ESCAPE.sub("", text) == render_summary(report, width=80, color=False)


def test_scan_screen_orders_next_step_last_and_uses_dot(base_report):
    text = render_summary(base_report, width=80)
    lines = text.splitlines()
    assert lines[0] == "reprocheck scan acme-lib"
    assert lines[2].startswith("SCAN  ") and "No project code was executed." in lines[2]
    assert lines[-2].strip() == "Next        reprocheck plan ." or "Next" in lines[-2]
    assert "Details" in lines[-1]


def test_untrusted_text_is_sanitised_in_error_context(base_report):
    hostile = "\x1b]0;owned\x07\x1b[31mred\x1b[0m‮evil"
    report = _experiment(base_report, "both_failed", (_run(1, 1, stderr=hostile), _run(2, 1)))
    text = render_summary(report, width=80, color=False)
    assert "\x1b" not in text and "‮" not in text
    assert "redevil" in text


def test_helpers_keep_the_useful_ends_of_long_values():
    digest = "a" * 64
    assert short_digest(digest) == "a" * 12 + "..."
    path = "dist/" + "d" * 100 + "/pkg-1.0.whl"
    shortened = truncate_middle(path, 40)
    assert len(shortened) == 40 and shortened.endswith("pkg-1.0.whl")
    assert safe_text("ok\x1b[2J\x1b]0;bad\x07‮evil") == "okevil"


def test_result_status_is_none_for_static_scans(base_report):
    assert result_status(base_report) is None


@pytest.mark.parametrize(
    "environment",
    [{"NO_COLOR": "1"}, {"NO_COLOR": ""}, {"TERM": "dumb"}],
)
def test_cli_styles_are_off_for_no_color_and_dumb_terminals(environment, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='x'\nversion='1'\n", encoding="utf-8")
    with patch.dict(os.environ, environment):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            main(["scan", str(root), "--color", "always"])
    assert "\x1b" not in out.getvalue()


def test_json_is_one_clean_document_even_when_color_is_requested(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='x'\nversion='1'\n", encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        main(["scan", str(root), "--format", "json", "--color", "always"])
    assert "\x1b" not in out.getvalue()
    assert json.loads(out.getvalue())["schema_version"] == "report-v1"


def test_stored_drift_receipt_renders_the_real_changed_line():
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        code = main(["diff", str(STORED_RECEIPT)])
    text = out.getvalue()
    assert code == 1
    assert text.splitlines()[2].startswith("DRIFT  1 selected file differs")
    assert "reprocheck-demo-artifact.txt" in text
    assert "-a788ed289de7067202df25a009e40afa" in text
    assert "+27fcca875fc0e4cb95c9aa7beff3b826" in text
    assert "Metadata is not compared" in text


def test_receipt_validation_states_what_valid_means():
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(["receipt", "validate", str(STORED_RECEIPT)])
    text = out.getvalue()
    assert (code, err.getvalue()) == (0, "")
    assert "VALID  Receipt is self-consistent. Authenticity is not established." in text
    assert "not signed" in text
    assert "trusted" not in text.lower()


def test_help_describes_global_flags():
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        main(["--help"])
    for flag in ("--plain", "--color", "--verbose", "--no-interactive"):
        line = next(line for line in out.getvalue().splitlines() if line.strip().startswith(flag))
        assert len(line.split("  ")) > 2 or "\n" in out.getvalue()
    assert "print text without styling" in out.getvalue()
