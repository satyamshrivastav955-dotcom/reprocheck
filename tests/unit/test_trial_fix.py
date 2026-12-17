"""``worksthere fix`` changes exactly what it shows."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from worksthere.trial import command, store
from worksthere.trial.causes import Edit
from worksthere.trial.fix import NotChanged, add_dependency, apply_edit, read_change

from .trial_projects import git, make_repo


def test_a_line_is_added_once(tmp_path: Path) -> None:
    path = tmp_path / "requirements.txt"
    path.write_bytes(b"flask\r\npytest")

    apply_edit(tmp_path, Edit("append", "requirements.txt", "requests"))

    assert path.read_bytes() == b"flask\r\npytest\r\nrequests\r\n"
    with pytest.raises(NotChanged):
        apply_edit(tmp_path, Edit("append", "requirements.txt", "requests"))


def test_only_the_named_line_changes(tmp_path: Path) -> None:
    path = tmp_path / "app.js"
    path.write_text("import './Helper'\nimport './Helper'\n", encoding="utf-8", newline="\n")

    apply_edit(tmp_path, Edit("replace", "app.js", "./helper", 2, "./Helper"))

    assert path.read_text(encoding="utf-8") == "import './Helper'\nimport './helper'\n"


def test_a_file_that_changed_since_the_check_is_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "app.js"
    path.write_text("something else\n", encoding="utf-8")

    with pytest.raises(NotChanged):
        apply_edit(tmp_path, Edit("replace", "app.js", "./helper", 1, "./Helper"))
    assert path.read_text(encoding="utf-8") == "something else\n"


def test_nothing_outside_the_project_can_change(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()

    with pytest.raises(NotChanged):
        apply_edit(tmp_path / "app", Edit("write", "../other.txt", "x"))
    assert not (tmp_path / "other.txt").exists()


@pytest.mark.parametrize(
    "text",
    [
        '[project]\nname = "a"\n',
        '[project]\nname = "a"\ndependencies = []\n',
        '[project]\nname = "a"\ndependencies = ["flask"]\n',
        '[project]\nname = "a"\ndependencies = ["uvicorn[standard]>=0.3"]\n\n[tool.x]\ny = 1\n',
        '[project]\nname = "a"\ndependencies = [\n    "flask",  # web]\n    "x[y]"\n]\n',
        '[build-system]\nrequires = ["hatchling"]\n\n[project]\ndependencies = [\n  "flask",\n]\n',
    ],
)
def test_a_dependency_is_added_to_the_project_table(text: str) -> None:
    before = tomllib.loads(text)["project"].get("dependencies", [])

    after = tomllib.loads(add_dependency(text, "requests"))

    assert after["project"]["dependencies"] == [*before, "requests"]
    assert after.get("tool") == tomllib.loads(text).get("tool")


def test_suggestions_become_edits_commands_or_work_for_a_person(tmp_path: Path) -> None:
    cause = {
        "message": "m",
        "fix": [
            'echo "*.sh text eol=lf" >> .gitattributes',
            "echo 3.11 > .python-version",
            "git add --renormalize .",
            "npm install lodash",
            "Say it in the README.",
            "sudo rm -rf /",
        ],
    }

    change = read_change(cause, tmp_path, ".")

    assert change.edits == [
        Edit("append", ".gitattributes", "*.sh text eol=lf"),
        Edit("write", ".python-version", "3.11"),
    ]
    assert change.commands == ["git add --renormalize .", "npm install lodash"]
    assert change.by_hand == ["Say it in the README.", "sudo rm -rf /"]


def test_the_command_applies_the_last_suggestions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = make_repo(
        tmp_path / "app", {"app.py": "import helper\n", ".gitignore": "help*\n"}, {"helper.py": ""}
    )
    monkeypatch.setenv("WORKSTHERE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(root)
    cause = {"message": "helper.py is not in git.", "fix": ["git add -f helper.py"], "edits": []}
    data = {"projects": [{"parts": [{"folder": ".", "causes": [cause]}]}]}
    store.save(".", data, "log", root)

    assert command.run(["fix"]) == command.USAGE_ERROR
    assert git(root, "status", "--short") == ""
    assert command.run(["fix", "--yes"]) == 0
    assert git(root, "status", "--short") == "A  helper.py"
    assert "Nothing was committed" in capsys.readouterr().out
