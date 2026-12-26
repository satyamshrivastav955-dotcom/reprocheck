"""What a project's GitHub workflows say about installing and testing it."""

from __future__ import annotations

from typing import Any

import pytest

from worksthere.trial.expressions import UNKNOWN, condition, evaluate, substitute
from worksthere.trial.shell import apt_packages, kind, pieces, units
from worksthere.trial.workflow import Job, combinations, is_partial, preference, read_jobs

from .trial_projects import MemoryTree

FACTS: dict[str, Any] = {
    "github": {"event_name": "push", "ref": "refs/heads/main", "event": UNKNOWN},
    "runner": {"os": "Linux"},
    "matrix": {"python": "3.12", "extra": ""},
    "env": {"MODE": "fast"},
}


# --- expressions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("matrix.python", "3.12"),
        ("matrix['python'] == '3.12'", True),
        ("runner.os == 'windows' || runner.os == 'LINUX'", True),
        ("!(github.event_name == 'push')", False),
        ("contains(github.ref, 'main') && env.MODE", "fast"),
        ("startsWith(github.ref, 'refs/tags/')", False),
        ("format('{0}-{1}', runner.os, 7)", "Linux-7"),
        ("fromJSON('[3, 4]')[1]", 4),
        ("matrix.nothing", ""),
        ("3 < 10", True),
        # What nobody can know stays unknown, unless the rest decides.
        ("secrets.TOKEN", UNKNOWN),
        ("secrets.TOKEN && false", False),
        ("secrets.TOKEN || true", True),
        ("secrets.TOKEN || false", UNKNOWN),
        ("github.event.pull_request.number", UNKNOWN),
        ("not an expression", UNKNOWN),
        ("a ==", UNKNOWN),
    ],
)
def test_expressions(text: str, value: Any) -> None:
    assert evaluate(text, FACTS) == value


def test_the_two_forms_of_a_condition() -> None:
    assert condition(None, FACTS) is True
    assert condition("${{ runner.os == 'macOS' }}", FACTS) is False
    assert condition("${{ runner.os }} == 'Linux'", FACTS) is True
    assert condition("steps.x.outputs.y", FACTS) is UNKNOWN


def test_a_text_with_unknown_parts_is_marked() -> None:
    assert substitute("py${{ matrix.python }}", FACTS) == ("py3.12", True)
    assert substitute("a${{ secrets.A }}b", FACTS) == ("ab", False)


# --- shell scripts ---------------------------------------------------------------------


def test_a_script_is_split_into_whole_commands() -> None:
    script = (
        "# first\npip install \\\n  -r a.txt\nfor f in *.sh; do\n  bash $f\ndone\n\n"
        "cat > x <<EOF\nif\nEOF\necho 'a\nb'\nmake && \\\n make test\n"
    )
    assert units(script) == [
        "pip install \\\n  -r a.txt",
        "for f in *.sh; do\n  bash $f\ndone",
        "cat > x <<EOF\nif\nEOF",
        "echo 'a\nb'",
        "make && \\\n make test",
    ]


def test_the_simple_commands_of_a_line() -> None:
    assert pieces("cd a && echo 'x && y' | tee log; make") == [
        "cd a",
        "echo 'x && y'",
        "tee log",
        "make",
    ]


KINDS = {
    "install": (
        "pip install -e .[test]",
        "python -m pip install tox",
        "npm ci",
        "yarn",
        "yarn install --frozen-lockfile",
        "corepack enable",
        "uv sync --all-extras",
        "poetry install --no-interaction",
        "bundle install",
        "composer install",
        "go mod download",
        "dotnet restore",
        "sudo apt-get install -y libpq-dev",
        "make deps",
        "./scripts/bootstrap",
    ),
    "build": (
        "npm run build",
        "go build ./...",
        "cargo build --release",
        "cmake --build build",
        "./gradlew assemble",
        "mvn -B package -DskipTests",
        "dotnet build --no-restore",
        "make",
        "python setup.py build_ext --inplace",
    ),
    "test": (
        "pytest -q",
        "python -m pytest tests",
        "uv run --group test pytest",
        "poetry run pytest --cov",
        "coverage run -m pytest",
        "uv run --no-sync python -Wd -m coverage run manage.py test -v2",
        "python3.12 -X dev -m pytest",
        "xvfb-run -a pytest",
        "python manage.py test",
        "tox -e py312",
        "npm test",
        "npm run test:unit",
        "yarn test --coverage",
        "pnpm -r test",
        "npx jest",
        "node --test",
        "go test ./...",
        "cargo test --all-features",
        "cargo nextest run",
        "mvn -B verify",
        "./gradlew build",
        "dotnet test --no-build",
        "ctest --test-dir build",
        "make check",
        "bundle exec rspec",
        "vendor/bin/phpunit",
        "mix test",
        "./run_tests.sh",
        "CI=true npm test",
        "make deps && make test",
    ),
    "skip": (
        "ruff check .",
        "npm run lint",
        "npx eslint .",
        "cargo fmt --check",
        "cargo clippy -- -D warnings",
        "mypy src",
        "echo hello",
        "go vet ./...",
        "coverage xml",
        "make lint",
        "git diff --exit-code",
        "node --version",
        "tox -e lint",
    ),
    "browser": ("npx playwright test", "npm run test:e2e", "cypress run"),
    "docker": ("docker compose up -d", "docker build ."),
    "other": ("echo A=1 >> $GITHUB_ENV", "cp .env.example .env", "./special-tool --fast"),
}


@pytest.mark.parametrize("purpose", KINDS)
def test_what_a_command_is_for(purpose: str) -> None:
    assert {text: kind(text) for text in KINDS[purpose]} == dict.fromkeys(KINDS[purpose], purpose)


def test_packages_of_the_system() -> None:
    line = "sudo apt-get update && sudo apt-get install -y --no-install-recommends a b=1.2 c:i386"
    assert apt_packages(line) == ["a", "b", "c"]
    assert apt_packages("sudo apt-get update") == []
    assert apt_packages("pip install a") is None


# --- matrices --------------------------------------------------------------------------


def test_every_combination_of_a_matrix() -> None:
    matrix = {
        "os": ["a", "b"],
        "py": ["1", "2"],
        "exclude": [{"os": "b", "py": "1"}],
        "include": [{"os": "a", "py": "2", "extra": "x"}, {"os": "c"}],
    }
    assert combinations(matrix) == [
        {"os": "a", "py": "1"},
        {"os": "a", "py": "2", "extra": "x"},
        {"os": "b", "py": "2"},
        {"os": "c"},
    ]


@pytest.mark.parametrize(
    ("key", "better", "worse"),
    [
        ("os", "ubuntu-latest", "ubuntu-24.04-arm"),
        ("os", "ubuntu-22.04", "windows-latest"),
        ("python-version", "3.12", "3.9"),
        ("python-version", "3.13", "pypy3.10"),
        ("python-version", "3.13", "3.14t"),
        ("node", "22", "16"),
        ("node", "22.x", "23.x"),
        ("java", "21", "8"),
        ("ruby", "3.4", "head"),
        ("rust", "stable", "nightly"),
        ("toxenv", "py312", "lint"),
        ("db", "sqlite", "oracle"),
    ],
)
def test_a_plain_and_current_machine_is_preferred(key: str, better: str, worse: str) -> None:
    assert preference(key, better) > preference(key, worse)


# --- whole workflows -------------------------------------------------------------------


def jobs(files: dict[str, str], **options: str) -> list[Job]:
    paths = {
        path if "/" in path else f".github/workflows/{path}": text for path, text in files.items()
    }
    return read_jobs(MemoryTree(paths), "/home/dev/app", **options)


def commands(job: Job) -> list[str]:
    return [f"{line.kind}: {line.command}" for line in job.lines]


PYTHON = """
name: CI
on: [push, pull_request]
env:
  COLOR: '1'
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: ruff check
  tests:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [windows-latest, ubuntu-latest, macos-latest]
        python: ['3.10', '3.12', '3.13']
        include:
          - {os: ubuntu-latest, python: pypy3.10}
    steps:
      - uses: actions/checkout@v4
        with: {submodules: recursive}
      - uses: actions/setup-python@v5
        with: {python-version: '${{ matrix.python }}'}
      - name: Windows only
        if: runner.os == 'Windows'
        run: choco install make
      - run: |
          sudo apt-get install -y libpq-dev
          pip install -e .[test]
      - run: pytest -q
        working-directory: src
        env: {TOKEN: '${{ secrets.TOKEN }}', LEVEL: '${{ matrix.python }}'}
      - if: github.event_name == 'release'
        run: twine upload dist/*
"""


def test_the_job_with_the_tests_is_the_best_one() -> None:
    best, other = jobs({"ci.yml": PYTHON})

    assert (best.name, other.name) == ("tests", "lint")
    assert best.source == "ci.yml, job tests"
    assert best.versions == {"python": "3.12"}
    assert best.submodules and best.packages == ["libpq-dev"]
    assert commands(best) == ["install: pip install -e .[test]", "test: pytest -q"]
    assert best.lines[-1].folder == "src"
    # The secret is left out, everything else is known.
    assert dict(best.lines[-1].env) == {"COLOR": "1", "LEVEL": "3.12"}


def test_jobs_for_other_systems_or_events_are_left_out() -> None:
    text = (
        "on: push\njobs:\n  a:\n    runs-on: macos-latest\n    steps: [{run: make test}]\n"
        "  b:\n    if: github.event_name == 'schedule'\n    runs-on: ubuntu-latest\n"
        "    steps: [{run: make test}]\n"
    )
    assert jobs({"ci.yml": text}) == []
    assert jobs({"ci.yml": text.replace("on: push", "on: issues")}) == []


def test_databases_of_a_job() -> None:
    text = """
on: push
jobs:
  t:
    runs-on: ubuntu-latest
    services:
      db:
        image: postgres:${{ '16' }}
        env: {POSTGRES_PASSWORD: secret, X: '${{ secrets.X }}'}
        ports: ['5433:5432']
        options: >-
          --health-cmd "pg_isready -U postgres" --health-interval 5s
    steps: [{run: pytest}]
"""
    (service,) = jobs({"ci.yml": text})[0].services
    assert (service.name, service.image, service.ports) == ("db", "postgres:16", (5432,))
    assert service.env == (("POSTGRES_PASSWORD", "secret"),)
    assert service.health == "pg_isready -U postgres"


def test_own_actions_and_reusable_workflows_are_followed() -> None:
    files = {
        "ci.yml": (
            "on: push\njobs:\n  all:\n    uses: ./.github/workflows/tests.yml\n"
            "    with: {command: npm run verify}\n"
        ),
        "tests.yml": """
on:
  workflow_call:
    inputs:
      command: {type: string, default: npm test}
      node: {type: string, default: '20'}
jobs:
  run:
    runs-on: ubuntu-latest
    steps:
      - uses: ./.github/actions/setup
        with: {node: '${{ inputs.node }}'}
      - run: ${{ inputs.command }}
""",
        ".github/actions/setup/action.yml": """
inputs:
  node: {default: '18'}
runs:
  using: composite
  steps:
    - uses: actions/setup-node@v4
      with: {node-version: '${{ inputs.node }}'}
    - run: npm ci
      shell: bash
""",
    }
    called = next(job for job in jobs(files) if job.name == "all / run")

    assert called.versions == {"node": "20"}
    assert commands(called) == ["install: npm ci", "test: npm run verify"]


def test_the_name_of_a_step_tells_what_an_unknown_tool_does() -> None:
    text = (
        "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - {name: Run tests, run: 'bats suite'}\n"
        "      - {name: Test, run: ./check.sh}\n"
        "      - {name: Run e2e tests, run: ./slow.sh}\n"
        "      - {name: Lint, run: ./other.sh}\n"
    )
    assert [line for line in commands(jobs({"ci.yml": text})[0]) if line.startswith("test")] == [
        "test: bats suite",
        "test: ./check.sh",
    ]


def test_tools_that_actions_add() -> None:
    text = """
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: shivammathur/setup-php@v2
        with: {php-version: '8.3', extensions: 'gd, intl', tools: 'composer:v2'}
      - uses: pnpm/action-setup@v4
        with: {version: 9}
      - uses: dtolnay/rust-toolchain@1.80.0
      - uses: taiki-e/install-action@nextest
      - uses: actions-rs/cargo@v1
        with: {command: test, args: --all}
      - uses: supercharge/redis-github-action@1.7.0
        with: {redis-version: 7}
"""
    job = jobs({"ci.yml": text})[0]
    assert job.versions == {"php": "8.3", "rust": "1.80.0"}
    assert job.tools == {"composer": "v2", "pnpm": "9", "nextest": ""}
    assert job.extensions == ["gd", "intl"]
    assert [service.image for service in job.services] == ["redis:7"]
    assert commands(job) == ["test: cargo test --all"]


def test_a_job_that_runs_a_part_of_the_tests() -> None:
    text = "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps: [{run: '%s'}]\n"
    assert is_partial(jobs({"ci.yml": text % "cargo test -p core"})[0])
    assert is_partial(jobs({"ci.yml": text % "pytest -k fast"})[0])
    assert is_partial(jobs({"ci.yml": text % "cargo test pass"})[0])
    assert not is_partial(jobs({"ci.yml": text % "cargo test --workspace"})[0])
    assert not is_partial(jobs({"ci.yml": text % "python -m pytest"})[0])


@pytest.mark.parametrize(
    "text",
    ["", "just a text", "on: push\njobs: []\n", "on: push\njobs:\n  a: {steps: 3}\n", "a: [\n"],
)
def test_broken_workflows_teach_nothing_and_do_no_harm(text: str) -> None:
    assert all(not job.lines for job in jobs({"ci.yml": text}))


def test_a_job_that_puts_the_project_in_a_folder_with_its_name() -> None:
    place = "src/github.com/${{ github.repository }}"
    text = f"""
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: {{path: "{place}"}}
      - uses: actions/setup-node@v4
        with: {{node-version-file: "{place}/.nvmrc"}}
      - run: |
          export GOPATH=$(pwd)
          cd {place}
          ./hack/test.sh
"""
    files = {".github/workflows/ci.yml": text, ".nvmrc": "20.1\n"}
    job = read_jobs(MemoryTree(files), "/home/dev/app", "me/shop")[0]
    assert [(line.command, line.folder) for line in job.lines] == [("./hack/test.sh", ".")]
    assert job.versions["node"].startswith("20")
