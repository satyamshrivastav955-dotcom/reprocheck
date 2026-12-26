"""Decide what to run for a project: its own settings, its workflow, then its files."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Final

from .. import versions
from .languages import BY_NAME, Language, holds_program, is_project, ranked
from .languages.base import BASE_IMAGE, HOME, make_targets
from .languages.web import php_tools
from .plan import Part, Plan, Service, Step, Variables, variables
from .shell import joined
from .system import SERVICES, known_service
from .tree import Folder, Tree
from .workflow import Job, Line, fitness, is_partial, read_jobs

MAX_PARTS: Final[int] = 4
CONFIG: Final[str] = "worksthere.toml"


@dataclass(frozen=True)
class Options:
    """Choices the person made on the command line."""

    # Commands given with --run replace the test step.
    run: tuple[str, ...] = ()
    env: Variables = ()
    limit: float | None = None
    local: bool = False
    # Commands from a workflow are written for bash.
    windows: bool = False
    repository: str = ""
    # Versions that the check insists on after another one failed: "python" -> "3.9".
    versions: Variables = ()
    # Install only what was already there on this day.
    day: date | None = None


class ConfigError(ValueError):
    """The project's ``worksthere.toml`` cannot be used."""


def project_folder(tree: Tree) -> str:
    """Where the project lives inside a container."""

    name = re.sub(r"[^A-Za-z0-9._-]+", "-", tree.name).strip("-.") or "project"
    return f"{HOME}/{name}"


def make_plan(tree: Tree, folder: str, options: Options) -> Plan:
    """The commands that show whether the project works for somebody else."""

    here = Folder(tree, folder)
    plan = Plan()
    settings = _settings(here)
    jobs = read_jobs(tree, project_folder(tree), options.repository)
    if settings:
        plan.parts.append(_configured(here, settings, jobs, options))
        return plan
    found = ranked(here)
    # Loose files at the top, such as a script beside two projects, decide nothing.
    if found and (found[0][1] is not None or not _projects_below(here)):
        plan.parts.append(_part(here, found[0][0], jobs, options, found))
        plan.others = _apart(here, plan.parts[0])
    elif options.run:
        plan.parts.append(_custom(here, options))
    else:
        inner = _projects_below(here)
        for path in inner[:MAX_PARTS]:
            below = Folder(tree, here.full(path))
            languages = ranked(below)
            if languages:
                plan.parts.append(_part(below, languages[0][0], jobs, options, languages))
        plan.others = [here.full(path) for path in inner[MAX_PARTS:]]
        if not plan.parts:
            generic = _from_workflow(here, jobs) or _generic(here)
            if generic is not None:
                plan.parts.append(generic)
            elif found:
                plan.parts.append(_part(here, found[0][0], jobs, options, found))
    if not any(part.tested for part in plan.parts):
        board = next((path for path in tree.entries if _FOR_A_BOARD.search(path)), None)
        if board is not None:
            for part in plan.parts:
                part.refusal = (
                    f"It is built into MicroPython for a board, as {board} shows, and this check "
                    "has no board."
                )
    plan.parts = [part for part in plan.parts if part.steps or part.refusal]
    for part in plan.parts:
        _apply(tree, part, options)
    return plan


# Files that MicroPython reads when it is built together with a module in C.
_FOR_A_BOARD: Final = re.compile(r"(?:^|/)micropython\.(?:mk|cmake)$")


def _apart(here: Folder, main: Part) -> list[str]:
    """Projects in another language below this one, such as a website beside a server.

    Those in the same language are usually members of one workspace.  A project that a
    command or a file of the main one mentions is part of its build.
    """

    said = "\n".join(
        [*(step.command for step in main.steps), *(here.text(name) or "" for name in _BUILD_FILES)]
    )
    apart = []
    for path in _projects_below(here):
        found = ranked(Folder(here.tree, here.full(path)))
        if not found or found[0][0].name == main.language:
            continue
        if found[0][1] is None and not holds_program(Folder(here.tree, here.full(path))):
            continue
        if not re.search(rf"(?<![\w-]){re.escape(path)}(?![\w-])", said):
            apart.append(here.full(path))
    return apart


# Files that say which folders belong to one build.
_BUILD_FILES: Final[tuple[str, ...]] = (
    "package.json", "pnpm-workspace.yaml", "pyproject.toml", "setup.py", "setup.cfg",
    "MANIFEST.in", "Makefile", "CMakeLists.txt", "meson.build", "Cargo.toml", "go.work",
    "pom.xml", "settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts",
    "tox.ini", "noxfile.py", "justfile", "composer.json", "Gemfile", "Rakefile",
)  # fmt: skip


def _projects_below(here: Folder) -> list[str]:
    """Folders that hold a project of their own, nearest first."""

    found: list[str] = []
    folders = sorted(
        {posixpath.dirname(path) for path in here.files if "/" in path},
        key=lambda path: (path.count("/"), path),
    )
    for path in folders:
        # Java is often one folder deeper than the rest.
        deepest = 3 if Folder(here.tree, here.full(path)).first(*_JAVA_BUILDS) else 2
        if path.count("/") > deepest or re.search(
            r"(?:^|/)(?:docs?|examples?|samples?|vendor|third_party|node_modules|msvs|msvc|"
            r"vs\d+|visual-?studio|xcode|\..*)(?:/|$)",
            path,
            re.IGNORECASE,
        ):
            continue
        if any(path.startswith(parent + "/") for parent in found):
            continue
        folder = Folder(here.tree, here.full(path))
        if is_project(folder) and not _only_holds_java(folder):
            found.append(path)
    if not here.top("*.py"):
        # "backend/app.py" beside "frontend/package.json", without a list of packages.
        found += [
            path
            for path in folders
            if "/" not in path
            and not any(f"{other}/".startswith(f"{path}/") for other in found)
            and holds_program(Folder(here.tree, here.full(path)))
        ]
    used = _built_by_others(here, found)
    return [path for path in found if path not in used]


_JAVA_BUILDS: Final = ("pom.xml", "build.gradle", "build.gradle.kts")


def _only_holds_java(folder: Folder) -> bool:
    """Whether a folder, such as one for a Docker image, only has a Java project further down."""

    found = ranked(folder)
    loose = bool(found) and found[0][0].name == "java" and found[0][1] is None
    return loose and bool(folder.match(*_JAVA_BUILDS))


def _built_by_others(here: Folder, folders: list[str]) -> set[str]:
    """.NET projects that another one refers to, such as the library that tests check."""

    used = set()
    for path in folders:
        folder = Folder(here.tree, here.full(path))
        for file in folder.top("*.csproj", "*.fsproj", "*.vbproj"):
            text = folder.text(file) or ""
            for other in re.findall(r"<ProjectReference\s+Include=\"([^\"]+)\"", text):
                target = posixpath.normpath(f"{path}/{other.replace(chr(92), '/')}")
                used.add(posixpath.dirname(target))
    return used


# --- the project's own settings --------------------------------------------------------


def _settings(here: Folder) -> dict[str, Any]:
    name = CONFIG if here.first(CONFIG) else None
    if name is None:
        return {}
    data = here.toml(name)
    table = data.get("check", {})
    if not data or not isinstance(table, dict):
        raise ConfigError(f"{CONFIG} is not valid TOML, or [check] is not a table.")
    known = {
        "image",
        "packages",
        "prepare",
        "install",
        "build",
        "test",
        "start",
        "env",
        "timeout",
        "services",
        "language",
    }
    unknown = sorted(set(table) - known)
    if unknown:
        raise ConfigError(f"{CONFIG} has unknown settings in [check]: {', '.join(unknown)}.")
    return table


def _commands(settings: dict[str, Any], name: str) -> list[str]:
    value = settings.get(name, [])
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    raise ConfigError(f"{CONFIG}: {name} must be a command or a list of commands.")


def _configured(here: Folder, settings: dict[str, Any], jobs: list[Job], options: Options) -> Part:
    """The project's settings win; what they leave out comes from its files."""

    named = settings.get("language")
    if named is not None and named not in BY_NAME:
        raise ConfigError(f"{CONFIG}: language must be one of {', '.join(BY_NAME)}.")
    found: list[tuple[Language, str | None]] = ranked(here)
    if named:
        found = [(BY_NAME[named], None)]
    own = {name for name in ("install", "build", "test", "start") if name in settings}
    if found:
        base = _part(here, found[0][0], [] if own else jobs, options, found)
    else:
        base = _custom(here, options)
        base.steps = []
    if own:
        base.alternative = None
        steps = []
        for name in ("install", "build", "test", "start"):
            if name in settings:
                steps += [
                    Step(
                        name,
                        command,
                        CONFIG,
                        folder=here.path,
                        limit=15.0 if name == "start" else None,
                        stays_up=name == "start",
                    )
                    for command in _commands(settings, name)
                ]
            elif not {"test", "start"} & own:
                steps += base.named(name)
            elif name in {"install", "build"}:
                steps += base.named(name)
        base.steps = steps
    image = settings.get("image")
    if image is not None:
        if not isinstance(image, str):
            raise ConfigError(f"{CONFIG}: image must be text.")
        base.image, base.runtime, base.manager = image, image, ""
        if own >= {"install"} or not found:
            base.tools, base.prepare, base.venv = [], [], False
            base.env.pop("VIRTUAL_ENV", None)
            base.path = []
    base.packages += _commands(settings, "packages")
    base.prepare += _commands(settings, "prepare")
    env = settings.get("env", {})
    if not isinstance(env, dict):
        raise ConfigError(f"{CONFIG}: env must be a table.")
    base.env.update({name: str(value) for name, value in env.items()})
    base.services = [_service(name) for name in _commands(settings, "services")] or base.services
    limit = settings.get("timeout")
    if isinstance(limit, (int, float)) and limit > 0:
        base.steps = [
            step if step.limit and step.name != "notebook" else replace(step, limit=float(limit))
            for step in base.steps
        ]
    base.source = CONFIG
    return base


def _service(text: str) -> Service:
    """A service from the settings: ``postgres`` or ``postgres:16``."""

    name, _, version = text.partition(":")
    known = known_service(name)
    if known is None:
        raise ConfigError(
            f"{CONFIG}: unknown service {name}. Known: {', '.join(sorted(SERVICES))}."
        )
    usual = SERVICES[known]
    return replace(usual, image=text if version else usual.image, source=CONFIG)


# --- one language ----------------------------------------------------------------------


def _part(
    here: Folder,
    language: Language,
    jobs: list[Job],
    options: Options,
    others: list[tuple[Language, str | None]],
) -> Part:
    suited = sorted(jobs, key=lambda job: -_suits(job, language.name, here.path))
    job = suited[0] if suited and _suits(suited[0], language.name, here.path) > 0 else None
    hint = job.versions.get(language.name, "") if job is not None else ""
    wanted = dict(options.versions).get(language.name)
    hint = f"={wanted}" if wanted else hint
    recipe = language.recipe(here, hint)
    if recipe is None:
        recipe = Part(here.path, language.name, language.title, "", BASE_IMAGE)
    recipe.steps = [replace(step, folder=here.path) for step in recipe.steps]
    if options.run:
        own = [Step("test", command, "--run", folder=here.path) for command in options.run]
        recipe.steps = [*recipe.named("install", "setup", "build"), *own]
        if not recipe.manager:
            recipe.steps = own
        recipe.refusal = ""
        return recipe
    if job is None:
        return recipe
    _learn(recipe, job, language.name, here)
    planned = None if options.windows else _from_job(recipe, job, here)
    if planned is None:
        if job.services:
            # Its tests say where the databases are, also when its other commands are unclear.
            for line in job.of("test"):
                if line.known:
                    recipe.env = {**dict(line.env), **recipe.env}
        return recipe
    if is_partial(job) and recipe.tested:
        recipe.alternative = planned
        return recipe
    if recipe.steps:
        planned.alternative = recipe
    return planned


def _suits(job: Job, language: str, folder: str) -> float:
    score = fitness(job, language)
    lines = job.of("test") or job.of("install", "build")
    if any(line.folder == folder for line in lines):
        return score + 6 * (folder != ".")
    # The job may not touch this folder at all.
    return score - 20


def _learn(part: Part, job: Job, language: str, here: Folder) -> None:
    """Take from a workflow what the project's own files do not say."""

    for name in job.packages:
        if name not in part.packages:
            part.packages.append(name)
    part.services += [service for service in job.services if service not in part.services]
    for name, version in job.versions.items():
        if name != language:
            part.prepare += _extra_language(name, version, here)
    if language == "php" and part.manager:
        part.prepare = [line for line in part.prepare if "install-php-extensions" not in line]
        part.prepare.append(php_tools(here, job.extensions))
    for name, version in job.tools.items():
        root, own = _tool(name, version, part)
        part.prepare += [line for line in root if line not in part.prepare]
        part.tools += [line for line in own if line not in part.tools]


# Commands that prepare files before the tests, in the way every shell knows.
_EASY: Final = re.compile(
    r"^(?:cp|mv|mkdir|touch|chmod|ln|sed|export|echo|printf|cat|rm|git config|git clone|"
    r"python3? -c|python3? -m|node -e|unset|ulimit|source|\.)\b|"
    r"^[A-Za-z_]\w*=(?:\S*|\$\(.*\))$"
)


def _from_job(recipe: Part, job: Job, here: Folder) -> Part | None:
    """The workflow's own commands, when they are clear enough to run."""

    if job.of("docker") or not job.of("test"):
        return None
    lines = [line for line in job.lines if line.kind != "browser"]
    last = max(index for index, line in enumerate(lines) if line.kind == "test")
    lines = lines[: last + 1]
    if any(not line.known for line in lines):
        return None
    strange = [
        line for line in lines if line.kind == "other" and not _EASY.match(joined(line.command))
    ]
    if len(strange) > 1 or len(lines) > 14:
        return None
    # "npm test" in the workflow is of no use when nothing was installed before it.
    installs = any(line.kind == "install" for line in lines)
    steps = [_step(line, job) for line in lines]
    if not installs and recipe.named("install") and _needs_install(recipe, lines):
        steps = [*recipe.named("install"), *steps]
    steps = _merged(steps)
    planned = replace(
        recipe,
        steps=steps,
        source=job.source,
        env={**recipe.env},
        path=[*recipe.path],
        prepare=[*recipe.prepare],
        packages=[*recipe.packages],
        tools=[*recipe.tools],
        services=[*recipe.services],
        notes=[*recipe.notes],
        warnings=[],
        alternative=None,
    )
    if any(re.search(r"\btox-gh\b|\btox-gh-actions\b", line.command) for line in lines):
        # With this variable, tox runs only what belongs to the Python version of the job.
        planned.env["GITHUB_ACTIONS"] = "true"
    if job.of("browser"):
        planned.notes.append("Browser tests from the workflow were not run.")
    if job.image and recipe.language == "c":
        planned.image = job.image
    return planned


def _needs_install(recipe: Part, lines: list[Line]) -> bool:
    text = " ".join(joined(line.command) for line in lines)
    # These tools install what they need themselves.
    return not re.search(r"\b(?:tox|nox|uv run|hatch|poetry run|mvnw?|gradlew?|make|bazel)\b", text)


def _step(line: Line, job: Job) -> Step:
    name = {"other": "setup"}.get(line.kind, line.kind)
    command = line.command
    env = dict(line.env)
    env.setdefault("CI", "true")
    return Step(
        name,
        command,
        job.source,
        shown=_short(command),
        folder=line.folder,
        env=variables(env),
    )


def _short(command: str) -> str:
    text = re.sub(r"^(?:[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|\S*)\s+)+", "", joined(command))
    return text or joined(command)


def _merged(steps: list[Step]) -> list[Step]:
    """Join neighbouring steps of one kind that set variables for each other."""

    result: list[Step] = []
    for step in steps:
        previous = result[-1] if result else None
        sets = previous is not None and re.search(
            r"(?:^|\n)\s*(?:export |source |\. |cd |unset |"
            r"[A-Za-z_]\w*=(?:\S*|\$\([^\n]*\)|`[^`\n]*`|\"[^\"\n]*\"|'[^'\n]*')\s*$)",
            previous.command,
        )
        if previous is not None and sets and previous.folder == step.folder:
            result[-1] = replace(
                step, command=f"{previous.command}\n{step.command}", env=step.env or previous.env
            )
        else:
            result.append(step)
    return result


# --- additional tools ------------------------------------------------------------------


def _extra_language(name: str, version: str, here: Folder) -> list[str]:
    """Commands that add a second language to the room."""

    if name == "node":
        major = versions.node_major(version) if version else None
        major = major if major in versions.NODE_MAJORS else versions.DEFAULT_NODE
        return [install_node(major)]
    if name == "python":
        return ["apt-get install -y -qq python3 python3-pip python3-venv"]
    if name == "go":
        match = re.match(r"1\.(\d+)", version)
        minor = int(match[1]) if match else versions.DEFAULT_GO
        return [install_go(minor)]
    if name == "rust":
        return [install_rust(version or "stable")]
    if name == "java":
        number = versions.java_number(version) or versions.DEFAULT_JAVA
        return [install_java(number)]
    if name == "ruby":
        return ["apt-get install -y -qq ruby-full"]
    if name in {"bun", "deno"}:
        install = "npm install --global --silent"
        exact = f"{install} {name}@{version} || " if re.fullmatch(r"[\d.]+", version) else ""
        # Not every version is on npm.
        return [f"command -v npm > /dev/null && {{ {exact}{install} {name}; }} || true"]
    return []


def install_node(major: int | None) -> str:
    return (
        f"cd /tmp && base=https://nodejs.org/dist/latest-v{major}.x && "
        "arch=$(dpkg --print-architecture | sed 's/amd64/x64/') && "
        'file=$(curl -fsSL $base/SHASUMS256.txt | grep -o "node-v[0-9.]*-linux-$arch.tar.gz" '
        "| head -1) && curl -fsSL $base/$file | tar -xz -C /usr/local --strip-components=1"
    )


def install_go(minor: int) -> str:
    version = f"1.{minor}.0" if minor >= 21 else f"1.{minor}"
    return (
        f"curl -fsSL https://go.dev/dl/go{version}.linux-$(dpkg --print-architecture).tar.gz "
        "| tar -xz -C /usr/local && ln -sf /usr/local/go/bin/* /usr/local/bin/"
    )


def install_rust(toolchain: str) -> str:
    return (
        "export RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo && "
        "curl -fsSL https://sh.rustup.rs | sh -s -- -y -q --profile minimal "
        f"--default-toolchain {toolchain} && chmod -R a+w $RUSTUP_HOME $CARGO_HOME"
    )


def install_java(number: int) -> str:
    return (
        "mkdir -p /opt/java && "
        "arch=$(dpkg --print-architecture | sed 's/amd64/x64/;s/arm64/aarch64/') && "
        f"curl -fsSL https://api.adoptium.net/v3/binary/latest/{number}/ga/linux/$arch/jdk/hotspot/"
        "normal/eclipse | tar -xz -C /opt/java --strip-components=1 && "
        "ln -sf /opt/java/bin/* /usr/local/bin/"
    )


def _tool(name: str, version: str, part: Part) -> tuple[list[str], list[str]]:
    """What an administrator and what the person runs to add a tool."""

    plain = version if re.fullmatch(r"\d[\w.-]*", version) else ""
    if name in {"poetry", "pdm", "hatch", "pipenv"}:
        pinned = f"=={plain}" if plain else ""
        return [], [f"uv tool install --quiet --force {name}{pinned}"]
    if name == "pnpm":
        already = any("pnpm@" in line for line in part.prepare)
        if part.language != "node" or already:
            return [], []
        return [f"npm install --global --silent pnpm@{plain or 'latest-10'}"], []
    if name in {"cmake", "ninja"}:
        part.packages += [{"ninja": "ninja-build"}.get(name, name)]
    if name == "just":
        return ["curl -fsSL https://just.systems/install.sh | bash -s -- --to /usr/local/bin"], []
    if name == "task":
        return ["curl -fsSL https://taskfile.dev/install.sh | sh -s -- -d -b /usr/local/bin"], []
    if name.startswith("rust:"):
        return [], [f"rustup component add {name.removeprefix('rust:')}"]
    if name in {"cargo-nextest", "nextest"}:
        return [
            "curl -fsSL https://get.nexte.st/latest/linux | tar -xz -C /usr/local/cargo/bin"
        ], []
    return [], []


# --- anything else ---------------------------------------------------------------------


def _from_workflow(here: Folder, jobs: list[Job]) -> Part | None:
    """The tests of the workflow, for scripts and for languages this tool does not know."""

    for job in jobs:
        tests = job.of("test")
        if tests and all(line.folder == here.path for line in tests):
            planned = _from_job(Part(here.path, "", "Workflow", "", BASE_IMAGE), job, here)
            # Without the action that installs a language its commands cannot run.
            if planned is not None and not job.versions:
                _learn(planned, job, "", here)
                return planned
    return None


def _generic(here: Folder) -> Part | None:
    """A Dockerfile or a Makefile, when no language is recognised."""

    if here.first("Dockerfile"):
        return Part(
            here.path,
            "dockerfile",
            "Dockerfile",
            "",
            "",
            steps=[Step("build", "docker build .", "Dockerfile", folder=here.path)],
        )
    targets = make_targets(here)
    if targets:
        part = Part(here.path, "make", "Make", "", BASE_IMAGE, programs=("make",))
        part.steps.append(Step("build", "make", "Makefile", folder=here.path))
        name = next((name for name in ("test", "check", "tests") if name in targets), None)
        if name:
            part.steps.append(Step("test", f"make {name}", "Makefile", folder=here.path))
        return part
    return None


def _custom(here: Folder, options: Options) -> Part:
    return Part(
        here.path,
        "",
        "Your command",
        "",
        BASE_IMAGE,
        steps=[Step("test", command, "--run", folder=here.path) for command in options.run],
    )


def _apply(tree: Tree, part: Part, options: Options) -> None:
    """Add the person's own variables and time limit to a part."""

    current: Part | None = part
    while current is not None:
        if options.day is not None:
            from .past import rewind

            rewind(Folder(tree, current.folder), current, options.day)
        current.env.update(dict(options.env))
        if options.limit:
            current.steps = [
                step
                if step.stays_up and step.name != "notebook"
                else replace(step, limit=options.limit)
                for step in current.steps
            ]
        current = current.alternative


__all__ = [
    "CONFIG",
    "ConfigError",
    "MAX_PARTS",
    "Options",
    "install_node",
    "make_plan",
    "project_folder",
]
