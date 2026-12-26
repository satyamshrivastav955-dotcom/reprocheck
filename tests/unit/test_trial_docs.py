"""The documentation knows everything that the program can say."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from worksthere.helptext import HELP

ROOT = Path(__file__).parents[2]


def _causes() -> set[str]:
    """The first word of every ``Cause("undeclared", ...)`` in the code."""

    found: set[str] = set()
    for path in (ROOT / "src" / "worksthere" / "trial").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id in {"Cause", "_room"} and node.args:
                texts = [x.value for x in ast.walk(node.args[0]) if isinstance(x, ast.Constant)]
                found |= {text for text in texts if isinstance(text, str)}
    return found


def test_every_cause_is_explained() -> None:
    text = (ROOT / "docs" / "causes.md").read_text(encoding="utf-8")
    causes = _causes()

    assert len(causes) > 40
    assert sorted(name for name in causes if f"`{name}`" not in text) == []


def _pages() -> list[Path]:
    """Every page for readers."""

    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), *(ROOT / "study").glob("*.md")]
    return sorted(pages)


def _anchors(text: str) -> set[str]:
    """The names that GitHub gives to the headings of a page."""

    found = set()
    for title in re.findall(r"^#{1,6} (.+)$", text, re.MULTILINE):
        found.add(re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-"))
    return found


@pytest.mark.parametrize("page", _pages(), ids=lambda path: path.relative_to(ROOT).as_posix())
def test_links_lead_somewhere(page: Path) -> None:
    text = page.read_text(encoding="utf-8")
    for link in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"```.*?```", "", text, flags=re.DOTALL)):
        if re.match(r"[a-z]+:", link):
            continue
        name, _, anchor = link.partition("#")
        target = (page.parent / name).resolve() if name else page

        assert target.exists(), link
        if anchor:
            assert anchor in _anchors(target.read_text(encoding="utf-8")), link


def test_every_option_of_the_help_is_documented() -> None:
    text = (ROOT / "docs" / "commands.md").read_text(encoding="utf-8")
    options = set(re.findall(r"^  (--[a-z-]+)", HELP, re.MULTILINE))
    commands = set(re.findall(r"^  ([a-z]+)  ", HELP, re.MULTILINE)) - {"worksthere"}

    assert len(options) > 9 and len(commands) > 4
    assert sorted(name for name in options if f"`{name}" not in text) == []
    assert sorted(name for name in commands if f"`worksthere {name}" not in text) == []


def test_every_setting_is_documented() -> None:
    source = (ROOT / "src" / "worksthere" / "trial" / "planner.py").read_text(encoding="utf-8")
    known = re.search(r"known = \{([^}]+)\}", source)
    assert known is not None
    text = (ROOT / "docs" / "commands.md").read_text(encoding="utf-8")

    assert [name for name in re.findall(r'"(\w+)"', known[1]) if f"`{name}`" not in text] == []


def test_the_website_is_part_of_the_project() -> None:
    """An ignored folder would be missing in every fresh clone, and so on the website."""

    assert (ROOT / "site" / "index.html").is_file()
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert not {"site", "site/", "/site", "/site/"} & set(ignored)
