"""Small projects and the exact commands that show whether they work.

The examples are in ``plans.txt``: the files of a project, then the plan that must come out.
After a wanted change, ``python -m tests.unit.test_trial_planner`` writes the new plans, and
``git diff`` shows what changed for whom.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from worksthere.trial.plan import Part, Plan
from worksthere.trial.planner import ConfigError, Options, make_plan

from .trial_projects import MemoryTree, plan_part

EXAMPLES = Path(__file__).with_name("plans.txt")
# Long programs that say nothing about one project.
_LONG = (
    (re.compile(r"""python -c "exec\('import sys, traceback[^"]*\""""), "run-imports"),
    (re.compile(r"curl \S+ (?:\S+ )*?&& chmod \+x \S+ && (install-php-extensions)"), r"\1"),
    (re.compile(r"curl .*micromamba"), "install micromamba"),
)


@dataclass
class Example:
    name: str
    files: dict[str, str]
    plan: str


def read_examples() -> list[Example]:
    found = []
    for block in re.split(r"^=== ", EXAMPLES.read_text(encoding="utf-8"), flags=re.M)[1:]:
        name, _, rest = block.partition("\n")
        parts = re.split(r"^--- (.+)\n", rest, flags=re.M)[1:]
        files = dict(zip(parts[::2], parts[1::2], strict=True))
        found.append(Example(name, files, files.pop("plan", "").strip()))
    return found


def describe(plan: Plan) -> str:
    """A plan as text, one line for everything that matters."""

    lines = [line for part in plan.parts for line in _part(part)]
    lines += [f"apart: {folder}" for folder in plan.others]
    text = "\n".join(lines) or "nothing recognised"
    for pattern, short in _LONG:
        text = pattern.sub(short, text)
    return text


def _part(part: Part) -> list[str]:
    place = "" if part.folder == "." else f"{part.folder}: "
    lines = [f"{place}{part.title}" + (f" in {part.image}" if part.image else "")]
    if part.refusal:
        lines.append(f"refused: {part.refusal}")
    if part.packages:
        lines.append(f"apt: {' '.join(part.packages)}")
    lines += [f"service: {service.image}" for service in part.services]
    lines += [f"root: {line}" for line in part.prepare]
    lines += [f"tool: {line}" for line in part.tools]
    for step in part.steps:
        ways = ["may stay up"] * step.stays_up + ["only a hint"] * step.advisory
        ways += [f"or: {step.fallback}"] * bool(step.fallback)
        command = step.command.replace("\n", "; ") or step.text
        lines.append(f"{step.name}: {command}" + (f" ({', '.join(ways)})" if ways else ""))
    lines += [f"note: {text}" for text in part.notes]
    lines += [f"warning: {text}" for text in part.warnings]
    if part.alternative is not None:
        lines.append(f"else: {' ; '.join(step.command for step in part.alternative.steps)}")
    return lines


def plan_of(files: dict[str, str]) -> str:
    return describe(make_plan(MemoryTree(files), ".", Options()))


@pytest.mark.parametrize("example", read_examples(), ids=lambda example: example.name)
def test_the_plan_of(example: Example) -> None:
    assert plan_of(example.files) == example.plan


def test_tox_gets_pip_when_its_commands_use_it() -> None:
    for command, wanted in (("pip install ./more", "testenv.uv_seed=true"), ("pytest", "")):
        files = {
            "tox.ini": f"[tox]\nenvlist=py312\n[testenv]\ndeps=pytest\ncommands={command}\n",
            "setup.py": "from setuptools import setup\nsetup(name='x')\n",
            "tests/test_a.py": "def test_a():\n    pass\n",
        }
        assert plan_part(MemoryTree(files)).env.get("TOX_OVERRIDE", "") == wanted


# --- the project's own settings --------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ("[check]\npyhton = 3\n", "worksthere.toml has unknown settings in [check]: pyhton."),
        ("[check\n", "worksthere.toml is not valid TOML, or [check] is not a table."),
        ("[check]\ntest = 3\n", "worksthere.toml: test must be a command or a list of commands."),
        ("[check]\nimage = 3\n", "worksthere.toml: image must be text."),
        ("[check]\nenv = 'A=1'\n", "worksthere.toml: env must be a table."),
    ],
)
def test_wrong_settings_are_explained(settings: str, message: str) -> None:
    with pytest.raises(ConfigError) as error:
        plan_part(MemoryTree({"worksthere.toml": settings, "requirements.txt": "six\n"}))
    assert str(error.value) == message


def test_an_unknown_language_or_service_is_named() -> None:
    for line, words in (
        ("language = 'cobol'", "language must be one of python, node, go"),
        ("services = ['oracle']", "unknown service oracle. Known: "),
    ):
        with pytest.raises(ConfigError, match=re.escape(words)):
            plan_part(MemoryTree({"worksthere.toml": f"[check]\n{line}\n", "a.py": ""}))


# --- options on the command line -------------------------------------------------------


def test_own_commands_replace_the_tests() -> None:
    files = {"requirements.txt": "six\n", "test_a.py": "def test_a(): pass\n"}
    part = plan_part(MemoryTree(files), run=("make check",))
    assert [step.command for step in part.named("install")][0] == "pip install -r requirements.txt"
    assert [step.command for step in part.named("test")] == ["make check"]


def test_own_commands_work_for_any_language() -> None:
    part = plan_part(MemoryTree({"prog.cob": ""}), run=("./build.sh", "./test.sh"))
    assert [step.command for step in part.steps] == ["./build.sh", "./test.sh"]


def test_another_version_can_be_asked_for() -> None:
    part = plan_part(MemoryTree({"a.py": "print(1)\n"}), versions=(("python", "3.10"),))
    assert (part.runtime, part.image) == (
        "Python 3.10",
        "ghcr.io/astral-sh/uv:python3.10-bookworm",
    )


def test_more_time_can_be_asked_for() -> None:
    files = {"package.json": '{"scripts": {"test": "jest"}, "dependencies": {"jest": "30"}}'}
    part = plan_part(MemoryTree(files), limit=60.0)
    assert {step.limit for step in part.steps} == {60.0}


if __name__ == "__main__":
    written = []
    for item in read_examples():
        content = "".join(f"--- {path}\n{text}" for path, text in item.files.items())
        written.append(f"=== {item.name}\n{content}--- plan\n{plan_of(item.files)}\n")
    EXAMPLES.write_text("\n".join(written), encoding="utf-8", newline="\n")


def test_the_address_of_a_database_is_learned_from_the_workflow() -> None:
    files = next(item.files for item in read_examples() if "unclear" in item.name)

    assert dict(plan_part(MemoryTree(files)).env)["DATABASE_URL"].startswith("postgres://")


def test_tox_is_told_which_python_the_job_is_about() -> None:
    workflow = (
        "on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - uses: actions/checkout@v4\n      - run: pip install tox tox-gh-actions\n"
        "      - run: tox\n"
    )
    files = {"tox.ini": "[tox]\n", "setup.py": "", ".github/workflows/ci.yml": workflow}

    assert dict(plan_part(MemoryTree(files)).env)["GITHUB_ACTIONS"] == "true"


@pytest.mark.parametrize(
    ("language", "files", "version", "runtime"),
    [
        ("go", {"go.mod": "module a\n\ngo 1.24.0\n", "a.go": ""}, "1.26", "Go 1.26"),
        ("ruby", {"Gemfile": "ruby '3.1'\n"}, "3.3", "Ruby 3.3"),
        ("php", {"composer.json": '{"require": {"php": "^8.1"}}'}, "8.4", "PHP 8.4"),
        ("java", {"build.gradle": "jvmToolchain(8)"}, "17", "Java 17"),
        ("java", {"pom.xml": "<project/>"}, "11", "Java 11"),
        ("dotnet", {"a.csproj": "<TargetFramework>net8.0</TargetFramework>"}, "9", ".NET 9"),
        (
            "node",
            {"package.json": '{"engines": {"node": "18"}, "dependencies": {"a": "1"}}'},
            "22",
            "Node 22",
        ),
        ("rust", {"Cargo.toml": "[package]\nrust-version='1.70'\n"}, "1.80", "Rust 1.80"),
        ("python", {"requirements.txt": "a\n", ".python-version": "3.9"}, "3.12", "Python 3.12"),
    ],
)
def test_a_second_attempt_gets_the_version_it_asks_for(
    language: str, files: dict[str, str], version: str, runtime: str
) -> None:
    plan = make_plan(MemoryTree(files), ".", Options(versions=((language, version),)))

    assert [part.runtime for part in plan.parts] == [runtime]
