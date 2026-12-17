"""Python: pip, uv, Poetry, PDM, Pipenv, Hatch, tox, conda, notebooks and plain scripts."""

from __future__ import annotations

import ast
import configparser
import posixpath
import re
from typing import Any, Final

from ... import versions
from ..plan import Part, Step
from ..pyimports import (
    DISPLAY_MODULES,
    Imports,
    imports_of,
    normalized,
    notebook_installs,
    package_for,
    python_files,
    scan,
)
from ..tree import Folder
from .base import HOME, Language, forced, make_targets, readme_version

_TEST_NAMES: Final[tuple[str, ...]] = (
    "test",
    "tests",
    "testing",
    "dev",
    "develop",
    "development",
    "pytest",
    "ci",
)
_REQUIREMENTS: Final[tuple[str, ...]] = (
    "requirements.txt",
    "requirements/base.txt",
    "requirements/requirements.txt",
    "requirements/prod.txt",
    "requirements/production.txt",
)
_TEST_REQUIREMENTS: Final[tuple[str, ...]] = (
    "requirements-dev.txt",
    "requirements_dev.txt",
    "requirements.dev.txt",
    "dev-requirements.txt",
    "dev_requirements.txt",
    "requirements-test.txt",
    "requirements_test.txt",
    "requirements-tests.txt",
    "requirements-testing.txt",
    "test-requirements.txt",
    "test_requirements.txt",
    "tests-requirements.txt",
    "tests/requirements.txt",
    "test/requirements.txt",
    "requirements/dev.txt",
    "requirements/develop.txt",
    "requirements/development.txt",
    "requirements/test.txt",
    "requirements/tests.txt",
    "requirements/testing.txt",
    "requirements/ci.txt",
    "requirements/local.txt",
)
_ENTRY_POINTS: Final[tuple[str, ...]] = (
    "main.py",
    "app.py",
    "run.py",
    "server.py",
    "bot.py",
    "cli.py",
    "game.py",
    "__main__.py",
    "src/main.py",
    "src/app.py",
    "app/main.py",
)
START_SECONDS: Final[float] = 12.0


def _names(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def requirement_name(line: str) -> str | None:
    """The normalized project name in a requirement line."""

    line = line.split("#", 1)[0].strip()
    match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[|[<>=!~;@ ]|$)", line)
    if match is not None:
        return normalized(match[1])
    egg = re.search(r"#egg=([\w.-]+)", line) or re.search(r"/([\w.-]+?)(?:\.git)?(?:@|$)", line)
    return normalized(egg[1]) if egg and "://" in line else None


class Project:
    """What the project's files say about its dependencies."""

    def __init__(self, folder: Folder) -> None:
        self.folder = folder
        data = folder.toml("pyproject.toml")
        self.pyproject = data
        self.table: dict[str, Any] = _table(data, "project")
        self.tool: dict[str, Any] = _table(data, "tool")
        self.setup_cfg = _ini(folder.text("setup.cfg"))
        self.setup_py = folder.text("setup.py")
        self.requirements = [name for name in _REQUIREMENTS if folder.first(name)][:1]
        self.test_requirements = [name for name in _TEST_REQUIREMENTS if folder.first(name)]
        if not self.requirements and not self.test_requirements:
            self.requirements = [
                name
                for name in folder.top("*requirements*.txt", "*requirement*.txt")
                if not re.search(r"doc|lint|optional|gpu|cuda|constraint", name)
            ][:1]
        self.extras = self._extras()
        self.groups = {
            name: _names(items) for name, items in _table(data, "dependency-groups").items()
        }

    @property
    def packaged(self) -> bool:
        """``pip install .`` can build it."""

        return (
            self.setup_py is not None
            or "build-system" in self.pyproject
            or (self.setup_cfg.has_section("metadata"))
        )

    def _extras(self) -> dict[str, list[str]]:
        extras = {
            name: _names(items)
            for name, items in _table(self.table, "optional-dependencies").items()
        }
        if self.setup_cfg.has_section("options.extras_require"):
            for name, value in self.setup_cfg.items("options.extras_require"):
                extras.setdefault(name, value.strip().splitlines())
        for name, items in _setup_extras(self.setup_py or "").items():
            extras.setdefault(name, items)
        return extras

    def test_extras(self) -> list[str]:
        """The extras that hold what the tests need."""

        return [name for name in self.extras if normalized(name) in _TEST_NAMES]

    def test_groups(self) -> list[str]:
        return [name for name in self.groups if normalized(name) in _TEST_NAMES]

    def declared(self) -> dict[str, str]:
        """Every distribution the project names, and the place that names it."""

        found: dict[str, str] = {}

        def add(lines: list[str], place: str) -> None:
            for line in lines:
                name = requirement_name(line)
                if name:
                    found.setdefault(name, place)

        add(_names(self.table.get("dependencies")), "pyproject.toml")
        required = self.setup_cfg.get("options", "install_requires", fallback="")
        add(required.splitlines(), "setup.cfg")
        strings = re.findall(r"[\"']([A-Za-z][\w.\-\[\]<>=!~;, ]*)[\"']", self.setup_py or "")
        add(strings, "setup.py")
        for name in [*self.requirements, *self.test_requirements]:
            add(self._lines(name), name)
        for name, items in self.extras.items():
            add(items, f"the {name} extra")
        for name, items in self.groups.items():
            add(items, f"the {name} group")
        poetry = _table(self.tool, "poetry")
        tables = [_table(poetry, "dependencies"), _table(poetry, "dev-dependencies")]
        tables += [
            _table(group, "dependencies")
            for group in _table(poetry, "group").values()
            if isinstance(group, dict)
        ]
        for table in tables:
            add(list(table), "pyproject.toml")
        pdm = _table(_table(self.tool, "pdm"), "dev-dependencies")
        for items in pdm.values():
            add(_names(items), "pyproject.toml")
        add(_names(_table(self.tool, "uv").get("dev-dependencies")), "pyproject.toml")
        for environment in _table(_table(self.tool, "hatch"), "envs").values():
            if isinstance(environment, dict):
                for key in ("dependencies", "extra-dependencies"):
                    add(_names(environment.get(key)), "pyproject.toml")
        pipfile = self.folder.toml("Pipfile")
        for key in ("packages", "dev-packages"):
            add(list(_table(pipfile, key)), "Pipfile")
        for item in _conda_packages(self.folder):
            add([item], "environment.yml")
        for section in _ini(self.folder.text("tox.ini")).values():
            add((section.get("deps") or "").splitlines(), "tox.ini")
        return found

    def _lines(self, name: str, depth: int = 0) -> list[str]:
        """The lines of a requirements file, following ``-r other.txt``."""

        lines: list[str] = []
        for line in (self.folder.text(name) or "").splitlines():
            nested = re.match(r"\s*(?:-r|--requirement)[ =]*(\S+)", line)
            if nested and depth < 4:
                other = posixpath.normpath(posixpath.join(posixpath.dirname(name), nested[1]))
                lines += self._lines(other, depth + 1)
            elif not line.lstrip().startswith("-"):
                lines.append(line)
        return lines


def _table(value: Any, name: str) -> dict[str, Any]:
    found = value.get(name) if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


def _ini(text: str | None) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text or "")
    except configparser.Error:
        return configparser.ConfigParser()
    return parser


def _setup_extras(text: str) -> dict[str, list[str]]:
    """The ``extras_require`` table of a ``setup.py``, when it is written out."""

    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return {}
    variables = {
        node.targets[0].id: node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "extras_require":
            value: ast.expr | None = node.value
            if isinstance(value, ast.Name):
                value = variables.get(value.id)
            if isinstance(value, ast.Dict):
                return {
                    key.value: [
                        item.value
                        for item in ast.walk(entry)
                        if isinstance(item, ast.Constant) and isinstance(item.value, str)
                    ]
                    for key, entry in zip(value.keys, value.values, strict=True)
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                }
    return {}


def _conda_file(folder: Folder) -> str | None:
    return folder.first("environment.yml", "environment.yaml", "conda.yml", "conda.yaml")


def _conda_packages(folder: Folder) -> list[str]:
    name = _conda_file(folder)
    data = folder.yaml(name) if name else None
    items = data.get("dependencies") if isinstance(data, dict) else None
    found: list[str] = []
    for item in items if isinstance(items, list) else ():
        if isinstance(item, str):
            found.append(item.rsplit("::", 1)[-1])
        elif isinstance(item, dict):
            found += _names(item.get("pip"))
    return found


# --- tests -----------------------------------------------------------------------------


def _test_files(folder: Folder) -> list[str]:
    return [
        path
        for path in python_files(folder)
        if re.search(r"(?:^|/)(?:test_[^/]*|[^/]*_test|tests)\.py$", path)
        and re.search(
            r"^\s*(?:async )?def test|^\s*class \w*Test|TestCase\b",
            folder.text(path) or "",
            re.MULTILINE,
        )
    ]


def _pytest_configured(project: Project) -> bool:
    folder = project.folder
    return bool(
        folder.first("pytest.ini", ".pytest.ini", "conftest.py", "tests/conftest.py", "pytest.toml")
        or "pytest" in project.tool
        or project.setup_cfg.has_section("tool:pytest")
        or _ini(folder.text("tox.ini")).has_section("pytest")
    )


def _uses_pytest(folder: Folder, tests: list[str]) -> bool:
    """Whether some test only runs with pytest."""

    for path in tests:
        text = folder.text(path) or ""
        if re.search(r"^\s*(?:import pytest|from pytest)|^(?:async )?def test", text, re.MULTILINE):
            return True
    return False


def _test_command(project: Project, declared: dict[str, str]) -> tuple[str, str] | None:
    """The command that runs the tests, and where it was found."""

    folder = project.folder
    tests = _test_files(folder)
    configured = _pytest_configured(project)
    if folder.first("manage.py") and "pytest-django" not in declared:
        return ("python manage.py test --noinput", "manage.py") if tests else None
    if configured or "pytest" in declared or _uses_pytest(folder, tests):
        if not tests and not (configured and folder.match("*test*.py")):
            return None
        place = declared.get("pytest", "") or ("pytest settings" if configured else tests[0])
        return "pytest", place
    if not tests:
        return None
    first = tests[0].split("/")
    if len(first) > 1 and first[0] in {"tests", "test"}:
        top = " -t ." if folder.first(f"{first[0]}/__init__.py") else ""
        pattern = "" if first[-1].startswith("test") else ' -p "*test*.py"'
        return f"python -m unittest discover -s {first[0]}{top}{pattern}", tests[0]
    return "python -m unittest discover", tests[0]


# --- the recipe ------------------------------------------------------------------------


def image_for(version: str) -> str:
    # uv publishes Python 3.15 on Debian trixie only.
    return f"ghcr.io/astral-sh/uv:python{version}-{'trixie' if version == '3.15' else 'bookworm'}"


def _version(folder: Folder, hint: str) -> tuple[str, list[str]]:
    wanted = forced(hint)
    if wanted:
        return wanted, []
    request = versions.python_version(folder)
    notes = [request.note] if request is not None and request.note else []
    if request is not None and request.source != "requires-python":
        return request.version, notes
    match = re.match(r"3\.(\d+)", hint)
    if match and int(match[1]) in versions.PYTHON_MINORS:
        return f"3.{match[1]}", notes
    if request is not None:
        return request.version, notes
    pipfile = _table(folder.toml("Pipfile"), "requires").get("python_version")
    conda = next((p for p in _conda_packages(folder) if re.match(r"python\s*[=<>]", p)), "")
    named = pipfile if isinstance(pipfile, str) else conda
    named = named or readme_version(folder, "Python", r"3\.\d+") or ""
    match = re.search(r"3\.(\d+)", named)
    if match and int(match[1]) in versions.PYTHON_MINORS:
        return f"3.{match[1]}", notes
    return f"3.{versions.DEFAULT_PYTHON}", notes


def _part(folder: Folder, version: str, manager: str) -> Part:
    return Part(
        folder=folder.path,
        language="python",
        runtime=f"Python {version}",
        manager=manager,
        image=image_for(version),
        env={
            "PYTHONUNBUFFERED": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_PROGRESS_BAR": "off",
            "UV_LINK_MODE": "copy",
            "UV_NO_PROGRESS": "1",
            # uv's own image puts tools into a folder that only root may change.
            "UV_TOOL_BIN_DIR": f"{HOME}/.local/bin",
            # Windows without a screen, for libraries that draw.
            "MPLBACKEND": "Agg",
            "SDL_VIDEODRIVER": "dummy",
            "SDL_AUDIODRIVER": "dummy",
            "QT_QPA_PLATFORM": "offscreen",
        },
        programs=("python",),
    )


def _use_venv(part: Part) -> None:
    """Give pip an environment of its own, as a careful person would."""

    part.venv = True
    part.env["VIRTUAL_ENV"] = f"{HOME}/venv"
    part.path.insert(0, f"{HOME}/venv/bin")
    part.tools.append(f"python -m venv {HOME}/venv")


def _quoted(items: list[str]) -> str:
    return ",".join(items)


def recipe(folder: Folder, hint: str = "") -> Part | None:
    project = Project(folder)
    declared = project.declared()
    version, notes = _version(folder, hint)
    manager = _manager(project)
    part = _part(folder, version, manager)
    part.notes += notes
    test = _test_command(project, declared)
    runner = _INSTALLERS[manager](project, part)
    _add_checks(project, part, declared, test, runner)
    return part


def _manager(project: Project) -> str:
    folder, tool = project.folder, project.tool
    if folder.first("uv.lock"):
        return "uv"
    if folder.first("poetry.lock") or ("poetry" in tool and not project.table):
        return "poetry"
    if folder.first("pdm.lock"):
        return "pdm"
    if folder.first("Pipfile"):
        return "pipenv"
    if project.groups or "uv" in tool:
        return "uv"
    if project.table and not project.packaged and not project.requirements:
        return "uv"
    if _conda_file(folder) and not project.requirements and not project.packaged:
        return "conda"
    tests = project.test_extras() or project.test_requirements
    if not tests and _hatch_test(project):
        return "hatch"
    if not tests and _tox_ready(project):
        return "tox"
    return "pip"


def _hatch_test(project: Project) -> str | None:
    """The hatch command that runs the tests, when the project defines one."""

    environments = _table(_table(project.tool, "hatch"), "envs")
    for name in ("default", "test", "tests", "hatch-test"):
        environment = environments.get(name)
        if not isinstance(environment, dict):
            continue
        scripts = _table(environment, "scripts")
        script = next((s for s in ("test", "tests", "run", "all") if s in scripts), None)
        if name == "hatch-test":
            return "hatch test"
        if script:
            return f"hatch run {script}" if name == "default" else f"hatch run {name}:{script}"
    return None


def _tox_ready(project: Project) -> bool:
    folder = project.folder
    data = _ini(folder.text("tox.ini"))
    if data.has_section("testenv"):
        section = data["testenv"]
        return "commands" in section and ("deps" in section or "extras" in section)
    tox = _table(project.tool, "tox")
    base = _table(tox, "env_run_base")
    return "commands" in base


def _pip(project: Project, part: Part) -> str:
    _use_venv(part)
    editable = project.packaged and not (project.requirements and not _own_package(project))
    for name in project.requirements:
        part.steps.append(Step("install", f"pip install -r {name}", name))
    if editable:
        extras = project.test_extras()
        what = f'".[{_quoted(extras)}]"' if extras else "."
        source = "pyproject.toml" if project.folder.first("pyproject.toml") else "setup.py"
        part.steps.append(Step("install", f"pip install -e {what}", source))
    for name in project.test_requirements:
        part.steps.append(Step("install", f"pip install -r {name}", name))
    return ""


def _own_package(project: Project) -> bool:
    """Whether the project itself is a package its tests import."""

    if project.setup_py is not None or project.setup_cfg.has_section("metadata"):
        return True
    return bool(project.table.get("name"))


def _uv(project: Project, part: Part) -> str:
    options = "".join(f" --extra {name}" for name in project.test_extras())
    options += "".join(f" --group {name}" for name in project.test_groups() if name != "dev")
    if "workspace" in _table(project.tool, "uv"):
        options += " --all-packages"
    locked = project.folder.first("uv.lock")
    part.steps.append(
        Step(
            "install",
            f"uv sync{' --locked' if locked else ''}{options}",
            "uv.lock" if locked else "pyproject.toml",
            fallback=f"uv sync{options}" if locked else "",
            warning="uv.lock is out of date. Run: uv lock" if locked else "",
        )
    )
    part.programs = ("uv",)
    return "uv run "


def _poetry(project: Project, part: Part) -> str:
    poetry = _table(project.tool, "poetry")
    groups = [
        name
        for name, group in _table(poetry, "group").items()
        if isinstance(group, dict) and group.get("optional") and normalized(name) in _TEST_NAMES
    ]
    extras = [
        name for name in _table(poetry, "extras") if normalized(name) in _TEST_NAMES
    ] or project.test_extras()
    options = f" --with {_quoted(groups)}" if groups else ""
    options += f' --extras "{" ".join(extras)}"' if extras else ""
    locked = project.folder.first("poetry.lock")
    part.tools.append("uv tool install --quiet poetry")
    part.env["POETRY_VIRTUALENVS_IN_PROJECT"] = "true"
    part.env["POETRY_NO_INTERACTION"] = "1"
    part.steps.append(
        Step(
            "install",
            f"poetry install{options}",
            "poetry.lock" if locked else "pyproject.toml",
            fallback=f"poetry lock && poetry install{options}" if locked else "",
            warning="poetry.lock is out of date. Run: poetry lock" if locked else "",
        )
    )
    part.programs = ("poetry",)
    return "poetry run "


def _pdm(project: Project, part: Part) -> str:
    part.tools.append("uv tool install --quiet pdm")
    names = [*project.test_extras(), *project.test_groups()]
    options = "".join(f" -G {name}" for name in names)
    part.steps.append(
        Step(
            "install",
            f"pdm install --frozen-lockfile{options}",
            "pdm.lock",
            fallback=f"pdm install{options}",
            warning="pdm.lock is out of date. Run: pdm lock",
        )
    )
    part.programs = ("pdm",)
    return "pdm run "


def _pipenv(project: Project, part: Part) -> str:
    part.tools.append("uv tool install --quiet pipenv")
    part.env["PIPENV_VENV_IN_PROJECT"] = "1"
    locked = project.folder.first("Pipfile.lock")
    part.steps.append(
        Step(
            "install",
            "pipenv sync --dev" if locked else "pipenv install --dev",
            "Pipfile.lock" if locked else "Pipfile",
            fallback="pipenv install --dev" if locked else "",
            warning="Pipfile.lock is out of date. Run: pipenv lock" if locked else "",
        )
    )
    part.programs = ("pipenv",)
    return "pipenv run "


def _hatch(project: Project, part: Part) -> str:
    part.tools.append("uv tool install --quiet hatch")
    part.programs = ("hatch",)
    return "hatch run "


def _tox(project: Project, part: Part) -> str:
    part.tools.append("uv tool install --quiet tox --with tox-uv")
    part.programs = ("tox",)
    return ""


def _conda(project: Project, part: Part) -> str:
    name = _conda_file(project.folder) or "environment.yml"
    part.prepare.append(
        "curl -fsSL https://micro.mamba.pm/api/micromamba/linux-$(dpkg --print-architecture "
        "| sed 's/amd64/64/;s/arm64/aarch64/')/latest | tar -xj -C /usr/local bin/micromamba"
    )
    part.env["MAMBA_ROOT_PREFIX"] = f"{HOME}/micromamba"
    part.path.insert(0, f"{HOME}/env/bin")
    part.env["CONDA_PREFIX"] = f"{HOME}/env"
    part.steps.append(
        Step(
            "install",
            f"micromamba create -y -q -p {HOME}/env -f {name}",
            name,
            shown=f"conda env create -f {name}",
        )
    )
    part.programs = ("conda",)
    return ""


_INSTALLERS: Final = {
    "pip": _pip,
    "uv": _uv,
    "poetry": _poetry,
    "pdm": _pdm,
    "pipenv": _pipenv,
    "hatch": _hatch,
    "tox": _tox,
    "conda": _conda,
}


def _add_checks(
    project: Project,
    part: Part,
    declared: dict[str, str],
    test: tuple[str, str] | None,
    runner: str,
) -> None:
    folder = project.folder
    if part.manager == "hatch":
        command = _hatch_test(project) or "hatch test"
        part.steps.append(Step("test", command, "pyproject.toml"))
        return
    if part.manager == "tox" and test is not None:
        part.steps.append(Step("test", "tox run -e py", "tox.ini"))
        return
    if test is not None:
        command, source = test
        if command == "pytest" and "pytest" not in declared:
            part.warnings.append(
                "pytest is not declared. Add it to the project's development dependencies."
            )
            if runner == "uv run ":
                runner = "uv run --with pytest "
            else:
                part.steps.append(Step("install", f"{_own_pip(part, runner)} pytest", source))
        part.steps.append(Step("test", runner + command, source))
        return
    target = next((name for name in make_targets(folder) if name in {"test", "tests"}), None)
    if target:
        part.steps.append(Step("test", f"{runner}make {target}", "Makefile"))
        return
    _add_start(project, part, runner)


def _own_pip(part: Part, runner: str) -> str:
    return "uv pip install" if part.manager == "conda" else f"{runner}pip install"


def _add_start(project: Project, part: Part, runner: str) -> None:
    """Without tests, check every import and see whether the program starts."""

    folder = project.folder
    notebooks = [path for path in folder.match("*.ipynb") if ".ipynb_checkpoints" not in path]
    found = scan(folder, notebooks=bool(notebooks))
    outside = sorted(found.outside)
    for path in notebooks:
        installed = notebook_installs(folder.text(path) or "")
        outside = [name for name in outside if normalized(package_for(name)) not in installed]
    if outside:
        listing = " ".join(outside)
        script = (
            "import importlib.util as u, sys; "
            "sys.path.insert(0, ''); "
            "m = [n for n in sys.argv[1:] if u.find_spec(n) is None]; "
            "[print('ModuleNotFoundError: No module named ' + repr(n)) for n in m]; "
            "sys.exit(bool(m))"
        )
        part.steps.append(
            Step(
                "imports",
                f'{runner}python -c "{script}" {listing}',
                "import lines",
                shown=f"{len(outside)} imported package{'s' if len(outside) != 1 else ''}",
            )
        )
    if folder.first("manage.py"):
        part.steps.append(Step("start", f"{runner}python manage.py check", "manage.py"))
        return
    entry = _entry(folder, found)
    if entry is not None:
        command, source = entry
        part.steps.append(
            Step("start", runner + command, source, limit=START_SECONDS, stays_up=True)
        )
    elif not outside and found.files:
        part.steps.append(
            Step(
                "imports",
                f"{runner}python -m compileall -q .",
                "Python files",
                shown=f"{found.files} Python file{'s' if found.files != 1 else ''}",
            )
        )


def _entry(folder: Folder, found: Imports) -> tuple[str, str] | None:
    """The command that starts the program, when one file is clearly the program."""

    names = [name for name in _ENTRY_POINTS if folder.first(name)]
    scripts = folder.top("*.py")
    if not names:
        own = [
            name
            for name in scripts
            if name not in {"setup.py", "conftest.py", "__init__.py", "config.py", "settings.py"}
        ]
        guarded = [name for name in own if "__main__" in (folder.text(name) or "")]
        names = guarded if len(guarded) == 1 else (own if len(own) == 1 else [])
    if not names:
        return None
    name = names[0]
    text = folder.text(name) or ""
    try:
        used = {module.split(".", 1)[0] for module, _, _ in imports_of(text)}
    except (SyntaxError, ValueError, RecursionError):
        used = set()
    if (used | set(found.outside) | found.standard) & DISPLAY_MODULES:
        return None
    if "streamlit" in used:
        return f"streamlit run {name} --server.headless true", name
    web = re.search(r"^(\w+)\s*(?::\s*\w+\s*)?=\s*(FastAPI|Starlette|Litestar)\(", text, re.M)
    if web and "uvicorn.run" not in text:
        module = name.removesuffix(".py").replace("/", ".")
        return f"uvicorn {module}:{web[1]}", name
    if re.search(r"^\w+\s*=\s*Flask\(", text, re.M) and ".run(" not in text:
        return f"flask --app {name.removesuffix('.py')} run", name
    # Arguments are unknown, so a program that asks for some has still started.
    return f"python {name}", name


def _detects(folder: Folder) -> bool:
    return bool(python_files(folder)) or bool(folder.match("*.ipynb"))


LANGUAGE: Final = Language(
    name="python",
    title="Python",
    manifests=(
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "requirements.txt",
        "Pipfile",
        "environment.yml",
        "environment.yaml",
        "manage.py",
        "tox.ini",
    ),
    suffixes=(".py", ".ipynb", ".pyx"),
    recipe=recipe,
    loose=True,
)

__all__ = ["LANGUAGE", "Project", "image_for", "recipe", "requirement_name"]
