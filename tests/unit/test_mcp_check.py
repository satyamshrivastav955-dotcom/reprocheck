"""The agent's main question: does this project work on somebody else's computer?"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

from worksthere import mcp_server  # noqa: E402
from worksthere.trial import command  # noqa: E402

from .test_mcp_server import call, payload, tools_of  # noqa: E402
from .test_trial_command import GOOD  # noqa: E402
from .trial_projects import make_repo, write  # noqa: E402


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKSTHERE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(command, "find_engine", lambda: None)


def serve(tmp_path: Path, **choices: Any) -> Any:
    return mcp_server.build_server(roots=[tmp_path], **choices)


def failure(result: Any) -> str:
    assert result.is_error
    return str(result.content[0].text)


def test_an_agent_sees_three_tools(tmp_path: Path) -> None:
    tools = tools_of(serve(tmp_path))

    assert set(tools) == {"check_project", "plan_check", "read_log"}
    assert tools["check_project"].annotations.read_only_hint is False
    assert tools["check_project"].annotations.destructive_hint is False
    assert tools["plan_check"].annotations.read_only_hint is True


def test_a_plan_says_where_each_command_comes_from(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "app",
        {
            "requirements.txt": "six\n",
            "test_a.py": "def test_a():\n    pass\n",
            "web/package.json": '{"scripts": {"test": "node --test"}}',
        },
    )

    plan = payload(call(serve(tmp_path), "plan_check", {"path": str(root)}))

    assert plan["nothing_was_run"] is True
    assert plan["title"] == "app"
    (part,) = plan["parts"]
    assert part["language"] == "python"
    install = part["steps"][0]
    assert "requirements.txt" in install["command"]
    assert "requirements.txt" in install["source"]
    # The website is a project of its own, and the agent should know that.
    assert plan["not_checked"] == ["web"]


def test_a_project_is_checked_here_only_with_permission(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "app", GOOD)

    refused = failure(call(serve(tmp_path), "check_project", {"path": str(root), "local": True}))
    assert "--allow-local" in refused
    # Without a container engine and without that permission nothing runs at all.
    assert "Docker" in failure(call(serve(tmp_path), "check_project", {"path": str(root)}))

    allowed = serve(tmp_path, allow_local=True)
    result = payload(call(allowed, "check_project", {"path": str(root), "local": True}))
    assert result["verdict"] == "works"
    assert result["projects"][0]["parts"][0]["room"] == "local"
    log = payload(call(allowed, "read_log", {"path": str(root), "lines": 500}))
    assert "WORKS" in log


def test_a_missing_file_comes_with_its_fix(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "app", {**GOOD, "test_calc.py": GOOD["test_calc.py"]})
    subprocess.run(["git", "-C", str(root), "rm", "--cached", "-q", "calc.py"], check=True)
    subprocess.run(
        ["git", "-C", str(root), "-c", "commit.gpgsign=false", "commit", "-qm", "x"], check=True
    )

    result = payload(
        call(
            serve(tmp_path, allow_local=True),
            "check_project",
            {"path": str(root), "local": True},
        )
    )

    assert result["verdict"] == "broken"
    part = result["projects"][0]["parts"][0]
    assert part["causes"][0]["file"] == "calc.py" or "calc.py" in part["causes"][0]["message"]
    assert part["causes"][0]["fix"] == ["git add calc.py"]
    assert part["fixes_verified"] is True


def test_somebody_elses_project_needs_permission(tmp_path: Path) -> None:
    for tool in ("check_project", "plan_check", "read_log"):
        text = failure(call(serve(tmp_path), tool, {"path": "https://github.com/pallets/click"}))
        assert "--allow-links" in text


def test_wrong_targets_are_explained(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "notes", {"notes.txt": "hello"})

    missing = failure(call(serve(tmp_path), "plan_check", {"path": str(tmp_path / "nosuch")}))
    assert "does not exist" in missing
    unknown = failure(call(serve(tmp_path), "plan_check", {"path": str(root)}))
    assert "nothing in notes that this tool knows how to check" in unknown
    early = failure(call(serve(tmp_path), "read_log", {"path": str(root)}))
    assert "not checked yet" in early


def test_a_folder_of_a_larger_repository_stays_inside_the_roots(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "app", {"web/package.json": "{}", "secret.txt": "x"})

    result = call(
        mcp_server.build_server(roots=[root / "web"]), "plan_check", {"path": str(root / "web")}
    )

    assert "outside the directories" in failure(result)


def test_nothing_is_written_to_the_protocol_stream(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "app"
    write(root, {"main.py": "print('hello')\n"})
    options = {"path": str(root), "local": True, "run": ["python main.py"]}

    result = payload(call(serve(tmp_path, allow_local=True), "check_project", options))

    assert result["verdict"] == "works"
    # The server talks over standard output, so one stray line would break it.
    assert capsys.readouterr().out == ""
