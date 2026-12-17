"""The result for programs: JSON that fits its schema, Markdown, and marks for GitHub."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from worksthere.trial.causes import Cause, Edit
from worksthere.trial.counts import Counts
from worksthere.trial.plan import Part
from worksthere.trial.report import as_dict, as_log, as_markdown, github_marks, overall
from worksthere.trial.runner import PartReport, Report, Result, Verdict

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "schemas" / "check-v1.json").read_text(encoding="utf-8")
)


def broken() -> Report:
    part = Part(".", "python", "Python 3.12", "pip", "python:3.12", source="ci.yml")
    cause = Cause(
        "not-committed",
        "app.py:3 imports helper, but helper.py is not in git.",
        details=(".gitignore line 1 excludes it: helper.py",),
        fix=("git add -f helper.py",),
        where="app.py:3",
        subject="helper.py",
        edits=(Edit("append", "a.txt", "x"),),
    )
    result = PartReport(
        part,
        "container",
        [
            Result("install", "pip install -r requirements.txt", seconds=6.24, command="pip …"),
            Result(
                "test",
                "pytest | tee log",
                "failed",
                1.44,
                "pytest | tee log",
                output="x" * 9000 + "END",
                code=1,
                counts=Counts(3, 1),
                note="3 passed, 1 failed",
            ),
        ],
        Verdict.BROKEN,
        "Works here, fails for everyone else.",
        [cause],
        warnings=["A <b>warning</b> for @somebody"],
        failures=["test_app.py::test_a"],
    )
    return Report("app", ".", "git", 14, "Docker", parts=[result], notes=["A note."])


def unknown() -> Report:
    part = Part("web", "node", "Node 22", "npm", "node:22")
    blocked = Cause("network", "A download failed.", "room", ("timeout",))
    result = PartReport(
        part, "container", verdict=Verdict.UNKNOWN, headline="A download failed.", blocked=blocked
    )
    result.excerpt = ["npm error ```"]
    return Report("web", "github.com/a/web", "link", 3, "Docker", commit="ab12", parts=[result])


@pytest.mark.parametrize("reports", [[broken()], [unknown()], [broken(), unknown()], []])
def test_the_json_fits_its_schema(reports: list[Report]) -> None:
    data = json.loads(json.dumps(as_dict(reports)))

    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    jsonschema.validate(data, SCHEMA)


def test_the_json_answers_the_usual_questions() -> None:
    data = as_dict([broken()])
    part = data["projects"][0]["parts"][0]

    assert (data["verdict"], data["exit_code"]) == ("broken", 1)
    assert part["causes"][0]["file"] == "app.py"
    assert part["causes"][0]["line"] == 3
    assert part["steps"][1]["tests"] == {"passed": 3, "failed": 1, "skipped": 0}
    assert part["steps"][1]["output"].endswith("END")
    assert len(part["steps"][1]["output"]) == 8000
    assert "output" not in part["steps"][0]


def test_one_broken_project_decides_the_whole_answer() -> None:
    assert overall([unknown(), broken()]) is Verdict.BROKEN
    assert overall([unknown()]) is Verdict.UNKNOWN
    assert overall([]) is Verdict.UNKNOWN


def test_the_page_for_github_cannot_be_changed_by_a_project() -> None:
    text = as_markdown([broken(), unknown()])

    assert "### ❌ BROKEN: app" in text
    assert "1. **app.py:3 imports helper, but helper.py is not in git.**" in text
    assert "- Fix: `git add -f helper.py`" in text
    assert "<b>" not in text.replace("\\<b\\>", "")
    assert "@somebody" not in text
    assert "`pytest \\| tee log`" in text
    # The project's own backticks do not end the block of error lines.
    assert "npm error '''" in text


def test_github_shows_the_cause_next_to_the_line() -> None:
    marks = github_marks([broken(), unknown()])

    assert marks[0] == (
        "::error file=app.py,line=3::app.py:3 imports helper, but helper.py is not in git. "
        "Fix: git add -f helper.py"
    )
    assert marks[-1] == "::error ::A download failed."
    assert all("\n" not in mark for mark in marks)


def test_the_log_holds_every_command_and_its_output() -> None:
    log = as_log(broken())

    assert "$ pytest | tee log" in log
    assert "in the image python:3.12" in log
    assert "Commands   from ci.yml" in log
    assert "END" in log
    assert "Fix: git add -f helper.py" in log
