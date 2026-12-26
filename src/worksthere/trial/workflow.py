"""Learn from a project's GitHub workflows how it is installed and tested.

A workflow is the one place where a project writes down commands that are known to
work on a fresh machine.  This module reads it without running anything: it picks one
Linux combination of a matrix, follows the project's own reusable workflows and
composite actions, fills in expressions and sorts the commands by purpose.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from .. import versions
from .expressions import UNKNOWN, condition, evaluate, substitute
from .plan import Service, variables
from .shell import apt_packages, joined, kind, pieces, units, without_reports
from .tree import Tree

_MAX_COMBINATIONS: Final[int] = 512
_MAX_DEPTH: Final[int] = 4


@dataclass(frozen=True)
class Line:
    """One command of a job."""

    kind: str
    command: str
    folder: str = "."
    env: tuple[tuple[str, str], ...] = ()
    # Every ${{ ... }} in it could be filled in.
    known: bool = True


@dataclass
class Job:
    """What one job installs, builds and tests on a fresh Linux machine."""

    file: str
    name: str
    lines: list[Line] = field(default_factory=list)
    # "python" -> "3.12", from the setup actions.
    versions: dict[str, str] = field(default_factory=dict)
    # Tools the job adds, with a version when it names one.
    tools: dict[str, str] = field(default_factory=dict)
    packages: list[str] = field(default_factory=list)
    services: list[Service] = field(default_factory=list)
    extensions: list[str] = field(default_factory=list)
    image: str = ""
    # Where it puts the project, when that is a folder below the usual one.
    root: str = ""
    submodules: bool = False
    # How many combinations of its matrix run on Linux.
    width: int = 1
    score: float = 0.0

    @property
    def source(self) -> str:
        return f"{self.file.rsplit('/', 1)[-1]}, job {self.name}"

    def settle(self) -> None:
        """Write the folders as seen from the project, wherever the job has put it."""

        if self.root in {"", "."}:
            return
        moved = []
        for line in self.lines:
            if re.match(r"(?:export\s+)?GOPATH=", line.command):
                # The project is no longer in the place that this is about.
                continue
            folder = line.folder
            if folder == self.root or folder.startswith(f"{self.root}/"):
                folder = folder[len(self.root) + 1 :] or "."
            moved.append(replace(line, folder=folder))
        self.lines = moved

    def of(self, *kinds: str) -> list[Line]:
        return [line for line in self.lines if line.kind in kinds]


def read_jobs(tree: Tree, workspace: str, repository: str = "") -> list[Job]:
    """Every job that could test the project on Linux, best first."""

    found: list[Job] = []
    for path in sorted(tree.entries):
        if not re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path):
            continue
        data = _document(tree, path)
        if not isinstance(data, dict):
            continue
        weight = _trigger_weight(data.get("on"))
        if weight is None:
            continue
        reader = _Reader(tree, workspace, repository)
        try:
            jobs = list(reader.workflow(path, data, {}))
        except (RecursionError, TypeError, AttributeError):
            # A workflow with an unexpected shape teaches nothing.
            continue
        for job in jobs:
            job.score = _score(job, path) + weight
            found.append(job)
    found.sort(key=lambda job: -job.score)
    return found


def _document(tree: Tree, path: str) -> Any:
    from .yamlread import parse_yaml

    return tree.document(path, parse_yaml, "yaml")


def _names(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value}
    return set(value) if isinstance(value, (list, dict)) else set()


def _trigger_weight(on: Any) -> float | None:
    events = _names(on)
    if events and events <= {"issues", "issue_comment", "pull_request_target", "label", "release"}:
        return None
    if events & {"pull_request", "merge_group"}:
        return 3.0
    if "push" in events:
        push = on.get("push") if isinstance(on, dict) else None
        return -6.0 if isinstance(push, dict) and "tags" in push and "branches" not in push else 2.0
    return -4.0


def _score(job: Job, path: str) -> float:
    name = f"{path.rsplit('/', 1)[-1]} {job.name}".lower()
    score = 0.0
    tests = job.of("test")
    if tests:
        score += 20
    elif job.of("build"):
        score += 5
    if re.search(r"\b(?:ci|tests?|build|unit|main|check|linux|ubuntu|python-app|node)\b", name):
        score += 3
    if re.search(
        r"lint|doc|release|deploy|publish|e2e|integration|bench|fuzz|canary|nightly|coverage|"
        r"codeql|scorecard|stale|label|format|style|typecheck|mypy|audit|security|wheels?|"
        r"downstream|minimal|lowest|oldest|msrv|wasm|cross|musl|\barm|sanitiz|valgrind|size|"
        r"compat|ecosystem|leak|stress|race|graal|native|reproduc|smoke|32|endian|i386|guard|"
        r"version|bump|migrat|redistribut|baseline|\bchecks?\b|check-|unstable|update|sync|copilot|"
        r"agent|perf|phpstan|psalm|static|schema|types?\b|installer|cuda|gpu|[al]san\b|qemu|loom|"
        r"\balpha\b|riscv|s390|ppc|powerpc|mips|sparc|loong",
        name,
    ):
        score -= 8
    # The job that tries many versions is the main one.
    score += min(job.width - 1, 6) * 0.5
    score -= 5 * sum(1 for line in job.of("install", "build", "test") if not line.known)
    # A compiler for another processor.
    score -= 8 * any(re.search(r"^gcc-.*-linux|^qemu", name) for name in job.packages)
    score -= 10 * bool(job.of("docker")) + 3 * bool(job.of("browser"))
    score -= sum(1.5 for line in job.of("other") if not _is_simple(line.command))
    # A part of the tests says less than all of them.
    score -= 4 * all(_NARROW.search(line.command) for line in tests) if tests else 0
    return score - len(job.services) - 0.1 * len(job.lines)


# Options that pick out some of the tests.
_SELECTED: Final = re.compile(
    r"\s(?:--package|--filter|-run|-k|--shard|--features?|-F|--test|--bench\w*)[ =]\S"
    r"|\bcargo\b.*\s-p[ =]\S"
    r"|\bcargo (?:\+\S+ )?test (?!-)\w"
    r"|\s-m[ =][\"']?(?!not\b|pytest|unittest|tox|nox|coverage|pip|trial|nose)\w"
)
_NARROW: Final = re.compile(rf"{_SELECTED.pattern}|\s(?:test-|test:)\S+")
_SIMPLE: Final = re.compile(
    r"^(?:cp|mv|mkdir|touch|chmod|ln|sed|export|echo|printf|git config|rm|unset|ulimit)\s"
    r"|^[A-Za-z_]\w*=\S*$"
)


def _is_simple(command: str) -> bool:
    """Whether a command only prepares files or variables."""

    return all(_SIMPLE.match(piece) for piece in pieces(command))


# --- matrices --------------------------------------------------------------------------


def combinations(matrix: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every combination GitHub would run, with ``include`` and ``exclude`` applied."""

    axes = {
        key: value
        for key, value in matrix.items()
        if key not in {"include", "exclude"} and isinstance(value, list)
    }
    base = [
        dict(zip(axes, values, strict=True))
        for values in itertools.islice(itertools.product(*axes.values()), _MAX_COMBINATIONS)
    ]
    base = base if axes else []
    excluded = [item for item in _dicts(matrix.get("exclude"))]
    kept = [
        dict(item)
        for item in base
        if not any(all(item.get(k) == v for k, v in rule.items()) for rule in excluded)
    ]
    originals = [dict(item) for item in kept]
    for extra in _dicts(matrix.get("include")):
        shared = {key: value for key, value in extra.items() if key in axes}
        targets = [
            item
            for item, original in zip(kept, originals, strict=False)
            if all(original.get(key) == value for key, value in shared.items())
        ]
        if targets and axes:
            for item in targets:
                item.update(extra)
        else:
            kept.append(dict(extra))
    return kept


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _close(value: str, default: int) -> float:
    match = re.search(r"(\d+)(?:\.(\d+))?", value)
    if match is None:
        return 0.0
    number = int(match[2]) if match[2] and match[1] in {"1", "3"} else int(match[1])
    return 30.0 - 3 * abs(number - default)


def preference(key: str, value: Any) -> float:
    """How well one matrix value suits a plain, current Linux machine."""

    if isinstance(value, dict):
        return sum(preference(name, item) for name, item in value.items())
    if not isinstance(value, str):
        return 0.0
    name, text = key.lower(), value.lower()
    if re.search(r"windows|win32|win-|macos|darwin|msvc|msys|mingw|freebsd|android|ios\b", text):
        return -1000.0
    if re.search(r"ubuntu|linux|debian", text) and "/" not in text:
        return 100.0 - 5 * ("arm" in text or "aarch" in text) + 2 * ("latest" in text)
    if re.search(r"experimental|allow|continue|minimal|lowest|oldest", name):
        return -10.0 if text in {"true", "1", "yes"} else 0.0
    if re.search(
        r"pypy|graalpy|jruby|truffleruby|nightly|head|\btip\b|-dev|alpha|beta|-rc|dev$", text
    ):
        return -40.0
    if "python" in name or re.fullmatch(r"py(?:_?ver(?:sion)?)?", name):
        return -40.0 if text.endswith("t") else _close(text, versions.DEFAULT_PYTHON)
    if "node" in name:
        match = re.search(r"\d+", text)
        odd = bool(match) and int(match[0] if match else 0) % 2 == 1
        return _close(text, versions.DEFAULT_NODE) / 2 - 20 * odd
    if re.search(r"java|jdk|jvm", name):
        return _close(text.removeprefix("1."), versions.DEFAULT_JAVA)
    if "ruby" in name:
        wanted = {line: 30.0 - 3 * i for i, line in enumerate(("3.4", "3.3", "4.0", "3.2", "3.1"))}
        return next((score for line, score in wanted.items() if line in text), -10.0)
    if "php" in name:
        wanted = {line: 30.0 - 3 * i for i, line in enumerate(("8.4", "8.3", "8.5", "8.2", "8.1"))}
        return next((score for line, score in wanted.items() if line in text), -10.0)
    if name == "go" or "go-version" in name or name in {"golang", "go_version", "goversion"}:
        return 30.0 if text == "stable" else _close(text, versions.DEFAULT_GO)
    if re.search(r"rust|toolchain|channel", name):
        return 30.0 if text == "stable" else 5.0
    if re.search(r"dotnet|framework|tfm", name):
        return _close(text, versions.DEFAULT_DOTNET)
    if re.search(
        r"tox|session|env|task|command|script|suite|target|name|job|type|group|mode", name
    ):
        if re.search(
            r"lint|doc|style|typing|types|mypy|pre-commit|cover|bench|min|e2e|integr", text
        ):
            return -30.0
        return 20.0 if re.search(r"^py\d*|test|unit", text) else 0.0
    if re.search(r"\bdb\b|database", name):
        return 20.0 if "sqlite" in text else 0.0
    if re.search(r"arm|aarch|i[36]86|x86$|musl|s390|ppc|riscv|wasm|32", text) and "arch" in name:
        return -20.0
    if re.search(r"lowest|minimum|minimal|oldest|\bmin\b", text):
        return -10.0
    if "version" in name and (number := re.match(r"v?(\d{1,3})(?:\.(\d{1,3}))?(?![\d-])", text)):
        # Of a library in several versions, the newest one is what people get today.
        return (int(number[1]) * 1000 + int(number[2] or 0)) / 1_000_000
    return 0.0


# --- reading ---------------------------------------------------------------------------


class _Reader:
    def __init__(self, tree: Tree, workspace: str, repository: str) -> None:
        self.tree = tree
        self.workspace = workspace
        self.repository = repository
        self.depth = 0

    def _facts(self, inputs: Mapping[str, Any]) -> dict[str, Any]:
        owner = self.repository.split("/")[0] if self.repository else UNKNOWN
        return {
            "github": {
                "event_name": "push",
                "ref": "refs/heads/main",
                "ref_name": "main",
                "ref_type": "branch",
                "base_ref": "",
                "head_ref": "",
                "workspace": self.workspace,
                "sha": self.tree.commit or "0" * 40,
                "repository": self.repository or UNKNOWN,
                "repository_owner": owner,
                "event": UNKNOWN,
                "token": UNKNOWN,
                "actor": "someone",
                "run_id": "1",
                "run_number": "1",
                "run_attempt": "1",
                "action_path": self.workspace,
            },
            "runner": {
                "os": "Linux",
                "arch": "X64",
                "temp": "/tmp",
                "tool_cache": "/opt/hostedtoolcache",
                "debug": "",
            },
            "inputs": inputs,
            "env": {},
            "vars": {},
            "matrix": {},
            "strategy": {"job-index": "0", "job-total": "1", "fail-fast": "true"},
            "steps": {
                "*": {
                    "outputs": {"cache-hit": "", "*": UNKNOWN},
                    "outcome": "success",
                    "conclusion": "success",
                }
            },
        }

    def workflow(self, path: str, data: dict[str, Any], given: Mapping[str, Any]) -> Iterator[Job]:
        facts = self._facts(self._inputs(data, given))
        env = _known_env(data.get("env"), facts)
        facts["env"] = env
        folder = _run_folder(data, ".")
        jobs = data.get("jobs")
        for name, job in jobs.items() if isinstance(jobs, dict) else ():
            if not isinstance(job, dict):
                continue
            uses = job.get("uses")
            if isinstance(uses, str):
                yield from self._called(uses, job, facts, name)
                continue
            found = self._job(path, name, job, facts, env, folder)
            if found is not None:
                yield found

    def _inputs(self, data: dict[str, Any], given: Mapping[str, Any]) -> dict[str, Any]:
        """Inputs of a reusable workflow: what the caller gave, else the defaults."""

        on = data.get("on")
        values: dict[str, Any] = {}
        for event in ("workflow_dispatch", "workflow_call"):
            table = on.get(event) if isinstance(on, dict) else None
            table = table.get("inputs") if isinstance(table, dict) else None
            for name, item in table.items() if isinstance(table, dict) else ():
                values[name] = item.get("default", "") if isinstance(item, dict) else ""
        values.update(given)
        return values

    def _called(
        self, uses: str, job: dict[str, Any], facts: dict[str, Any], name: str
    ) -> Iterator[Job]:
        path = uses.split("@", 1)[0].removeprefix("./")
        if not uses.startswith("./") or self.depth >= _MAX_DEPTH:
            return
        data = _document(self.tree, path)
        if not isinstance(data, dict) or condition(job.get("if"), facts) is False:
            return
        chosen = self._matrix(job, facts)
        if chosen is None:
            return
        chosen.pop("*width", None)
        local = {**facts, "matrix": chosen}
        given = {
            key: _filled(value, local)
            for key, value in (job.get("with") or {}).items()
            if isinstance(value, str)
        }
        self.depth += 1
        for inner in self.workflow(path, data, given):
            inner.name = f"{name} / {inner.name}"
            yield inner
        self.depth -= 1

    def _matrix(self, job: dict[str, Any], facts: dict[str, Any]) -> Any:
        """The best Linux combination, an empty table without a matrix, or ``None``."""

        strategy = job.get("strategy")
        matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
        if matrix is None:
            return {}
        if isinstance(matrix, str):
            matrix = evaluate(matrix, facts)
        if not isinstance(matrix, dict):
            return {"*": UNKNOWN}
        table: dict[str, Any] = {}
        for key, value in matrix.items():
            if isinstance(value, str):
                value = evaluate(value, facts)
            table[key] = value if isinstance(value, list) else [UNKNOWN]
        found = combinations(table)
        if not found:
            return {}
        scores = [sum(preference(key, value) for key, value in item.items()) for item in found]
        best = scores.index(max(scores))
        if scores[best] <= -500:
            return None
        return {**found[best], "*width": str(sum(score > -500 for score in scores))}

    def _job(
        self,
        path: str,
        name: str,
        job: dict[str, Any],
        facts: dict[str, Any],
        env: dict[str, str],
        folder: str,
    ) -> Job | None:
        if condition(job.get("if"), facts) is False:
            return None
        chosen = self._matrix(job, facts)
        if chosen is None:
            return None
        width = int(chosen.pop("*width", "1")) if isinstance(chosen, dict) else 1
        facts = {**facts, "matrix": chosen}
        runs_on = job.get("runs-on")
        machine = " ".join(
            _filled(item, facts)
            for item in (runs_on if isinstance(runs_on, list) else [runs_on])
            if isinstance(item, str)
        ).lower()
        if re.search(r"windows|macos|mac-", machine):
            return None
        env = {**env, **_known_env(job.get("env"), facts)}
        facts["env"] = env
        found = Job(path, name, width=width)
        container = job.get("container")
        image = container.get("image") if isinstance(container, dict) else container
        if isinstance(image, str):
            text, known = substitute(image, facts)
            found.image = text if known else ""
            if isinstance(container, dict):
                env = {**env, **_known_env(container.get("env"), facts)}
                facts["env"] = env
        self._services(found, job.get("services"), facts)
        self._steps(found, job.get("steps"), facts, env, _run_folder(job, folder))
        found.settle()
        return found

    def _services(self, job: Job, table: Any, facts: dict[str, Any]) -> None:
        for name, item in table.items() if isinstance(table, dict) else ():
            if not isinstance(item, dict) or not isinstance(item.get("image"), str):
                continue
            image, known = substitute(item["image"], facts)
            if not known or not image:
                continue
            ports = []
            for port in item.get("ports") or []:
                match = re.search(r"(\d+)(?:/\w+)?$", _filled(str(port), facts))
                if match:
                    ports.append(int(match[1]))
            health = re.search(
                r"--health-cmd[= ]+(\"[^\"]*\"|'[^']*'|\S+)", str(item.get("options") or "")
            )
            job.services.append(
                Service(
                    name,
                    image,
                    variables(_known_env(item.get("env"), facts)),
                    tuple(ports),
                    health[1].strip("\"'") if health else "",
                    job.source,
                )
            )

    def _steps(
        self, job: Job, steps: Any, facts: dict[str, Any], env: dict[str, str], folder: str
    ) -> None:
        for step in steps if isinstance(steps, list) else ():
            if not isinstance(step, dict):
                continue
            local = {**env, **_known_env(step.get("env"), {**facts, "env": env})}
            here = {**facts, "env": local}
            wanted = condition(step.get("if"), here)
            if wanted is False:
                continue
            if isinstance(step.get("uses"), str):
                self._uses(job, step, here, local, folder)
            elif isinstance(step.get("run"), str):
                shell = _filled(str(step.get("shell") or ""), here)
                if re.search(r"pwsh|powershell|cmd|msys", shell):
                    continue
                place = _folder_of(step.get("working-directory"), here, folder, self.workspace)
                before = len(job.lines)
                self._run(job, step["run"], here, env, local, place, certain=wanted is True)
                if _NAMED_TEST.search(str(step.get("name") or "").strip()):
                    _trust_name(job, step["run"], before, place)

    def _run(
        self,
        job: Job,
        script: str,
        facts: dict[str, Any],
        inherited: dict[str, str],
        env: dict[str, str],
        folder: str,
        *,
        certain: bool,
    ) -> None:
        for unit in units(script):
            packages = apt_packages(unit)
            if packages is not None:
                job.packages += [name for name in packages if name not in job.packages]
            text, known = substitute(without_reports(unit), facts)
            purpose = kind(text)
            if purpose == "skip" or (packages is not None and purpose == "install"):
                continue
            if not certain and purpose not in {"install", "build", "test"}:
                continue
            place = re.fullmatch(r"cd\s+([\w./-]+)", joined(text))
            if place:
                # Later commands of the same script run in that folder.
                folder = _join(folder, place[1])
                continue
            job.lines.append(Line(purpose, text, folder, variables(env), known))

    def _uses(
        self,
        job: Job,
        step: dict[str, Any],
        facts: dict[str, Any],
        env: dict[str, str],
        folder: str,
    ) -> None:
        uses = step["uses"].strip()
        given = {
            key: _filled(value, facts)
            for key, value in (step.get("with") or {}).items()
            if isinstance(value, str)
        }
        if uses.startswith("./"):
            self._composite(job, uses, given, facts, env, folder)
            return
        action, _, ref = uses.partition("@")
        self._action(job, action.lower(), ref, given, variables(env), folder)

    def _composite(
        self,
        job: Job,
        uses: str,
        given: dict[str, str],
        facts: dict[str, Any],
        env: dict[str, str],
        folder: str,
    ) -> None:
        base = uses.removeprefix("./").strip("/")
        prefix = f"{base}/" if base else ""
        documents = [_document(self.tree, prefix + name) for name in ("action.yml", "action.yaml")]
        data = next((found for found in documents if isinstance(found, dict)), None)
        runs = data.get("runs") if data else None
        if not isinstance(runs, dict) or self.depth >= _MAX_DEPTH or data is None:
            return
        inputs: dict[str, Any] = {}
        for name, item in (data.get("inputs") or {}).items():
            default = item.get("default", "") if isinstance(item, dict) else ""
            inputs[name] = _filled(default, facts) if isinstance(default, str) else ""
        inputs.update(given)
        self.depth += 1
        self._steps(job, runs.get("steps"), {**facts, "inputs": inputs}, env, folder)
        self.depth -= 1

    def _action(
        self,
        job: Job,
        action: str,
        ref: str,
        given: dict[str, str],
        env: tuple[tuple[str, str], ...],
        folder: str,
    ) -> None:
        def line(purpose: str, command: str) -> None:
            place = given.get("working-directory") or ""
            where = _join(folder, place) if place else folder
            job.lines.append(Line(purpose, command.strip(), where, env))

        for language, name, key in _SETUP_ACTIONS:
            if action == name:
                value = given.get(key, "")
                file = given.get(f"{key}-file", "")
                if job.root and file.startswith(f"{job.root}/"):
                    file = file[len(job.root) + 1 :]
                if not value and file:
                    value = (self.tree.text(_join(".", file)) or "").strip() if "." in file else ""
                    value = value if len(value) < 40 else ""
                if value and not re.fullmatch(r"(?:3|\d+)?\.?[x*]|latest|stable|lts/\*", value):
                    job.versions[language] = _best_of(language, value)
                else:
                    job.versions.setdefault(language, "")
        if action == "actions/checkout":
            job.submodules |= given.get("submodules", "false") not in {"", "false"}
            other = given.get("repository", "")
            if other and other != self.repository and given.get("path"):
                target = given["path"]
                line("other", f"git clone --depth 1 https://github.com/{other} {target}")
            elif given.get("path"):
                job.root = _join(".", given["path"])
        elif action == "ruby/setup-ruby":
            if given.get("bundler-cache") == "true":
                line("install", "bundle install")
        elif action == "shivammathur/setup-php":
            for name in re.split(r"[,\s]+", given.get("extensions", "")):
                if re.fullmatch(r"[a-z][\w-]*", name) and name != "none":
                    job.extensions.append(name.lower())
            for name in re.split(r"[,\s]+", given.get("tools", "")):
                tool, _, version = name.partition(":")
                if tool:
                    job.tools[tool] = version
        elif action in _RUST_ACTIONS:
            named = ref if action == "dtolnay/rust-toolchain" else ""
            toolchain = given.get("toolchain") or named
            if re.fullmatch(r"[\d.]+|stable|beta|nightly(?:-\d{4}-\d\d-\d\d)?", toolchain or ""):
                job.versions["rust"] = toolchain
            for component in re.split(r"[,\s]+", given.get("components", "")):
                if component:
                    job.tools[f"rust:{component}"] = ""
        elif action == "actions-rs/cargo":
            command = f"cargo {given.get('command', '')} {given.get('args', '')}"
            purpose = kind(command)
            if purpose != "skip":
                line(purpose, command)
        elif action in {"gradle/gradle-build-action", "gradle/actions/setup-gradle"}:
            if given.get("arguments"):
                command = f"./gradlew {given['arguments']}"
                line(kind(command), command)
        elif action == "bahmutov/npm-install":
            line("install", given.get("install-command") or "npm ci")
        elif action in {"cypress-io/github-action"} or "chromedriver" in action:
            job.lines.append(Line("browser", action, folder, env))
        elif action == "awalsh128/cache-apt-pkgs-action":
            job.packages += given.get("packages", "").split()
        elif action == "arduino/setup-protoc":
            job.packages.append("protobuf-compiler")
        elif action in {"taiki-e/install-action", "baptiste0928/cargo-install"}:
            named = given.get("tool") or given.get("crate") or ("" if ref[:1].isdigit() else ref)
            for name in re.split(r"[,\s]+", named):
                tool, _, version = name.partition("@")
                if tool and tool not in {"v2", "main"}:
                    job.tools[tool] = version
        elif action in {"mamba-org/setup-micromamba", "conda-incubator/setup-miniconda"}:
            job.tools["conda"] = given.get("environment-file", "")
        elif action.startswith("julia-actions/"):
            if action.endswith("buildpkg"):
                line("install", "julia --project=. -e 'using Pkg; Pkg.instantiate(); Pkg.build()'")
            elif action.endswith("runtest"):
                line("test", "julia --project=. -e 'using Pkg; Pkg.test()'")
        elif action in _TOOL_ACTIONS:
            job.tools[_TOOL_ACTIONS[action]] = given.get("version", "")
        elif action in _DATABASE_ACTIONS:
            name, image, port, key = _DATABASE_ACTIONS[action]
            version = given.get(key, "") or "latest"
            job.services.append(Service(name, f"{image}:{version}", (), (port,), source=job.source))


_SETUP_ACTIONS: Final[tuple[tuple[str, str, str], ...]] = (
    ("python", "actions/setup-python", "python-version"),
    ("python", "astral-sh/setup-uv", "python-version"),
    ("python", "pdm-project/setup-pdm", "python-version"),
    ("node", "actions/setup-node", "node-version"),
    ("node", "volta-cli/action", "node-version"),
    ("go", "actions/setup-go", "go-version"),
    ("java", "actions/setup-java", "java-version"),
    ("java", "graalvm/setup-graalvm", "java-version"),
    ("dotnet", "actions/setup-dotnet", "dotnet-version"),
    ("ruby", "ruby/setup-ruby", "ruby-version"),
    ("php", "shivammathur/setup-php", "php-version"),
    ("elixir", "erlef/setup-beam", "elixir-version"),
    ("erlang", "erlef/setup-beam", "otp-version"),
    ("julia", "julia-actions/setup-julia", "version"),
    ("dart", "dart-lang/setup-dart", "sdk"),
    ("flutter", "subosito/flutter-action", "flutter-version"),
    ("haskell", "haskell-actions/setup", "ghc-version"),
    ("swift", "swift-actions/setup-swift", "swift-version"),
    ("deno", "denoland/setup-deno", "deno-version"),
    ("bun", "oven-sh/setup-bun", "bun-version"),
    ("r", "r-lib/actions/setup-r", "r-version"),
)
_RUST_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "dtolnay/rust-toolchain",
        "actions-rs/toolchain",
        "actions-rust-lang/setup-rust-toolchain",
        "hecrj/setup-rust-action",
        "moonrepo/setup-rust",
        "actions-rust-lang/rustup",
    }
)
_TOOL_ACTIONS: Final[dict[str, str]] = {
    "astral-sh/setup-uv": "uv",
    "snok/install-poetry": "poetry",
    "abatilo/actions-poetry": "poetry",
    "gr1n/setup-poetry": "poetry",
    "packetcoders/action-setup-cache-python-poetry": "poetry",
    "pdm-project/setup-pdm": "pdm",
    "pypa/hatch": "hatch",
    "pnpm/action-setup": "pnpm",
    "oven-sh/setup-bun": "bun",
    "extractions/setup-just": "just",
    "taiki-e/setup-just": "just",
    "arduino/setup-task": "task",
    "go-task/setup-task": "task",
    "prefix-dev/setup-pixi": "pixi",
    "lukka/get-cmake": "cmake",
    "jwlawson/actions-setup-cmake": "cmake",
    "seanmiddleditch/gha-setup-ninja": "ninja",
    "ashutoshvarma/setup-ninja": "ninja",
    "sbt/setup-sbt": "sbt",
    "gradle/actions/wrapper-validation": "",
}
_DATABASE_ACTIONS: Final[dict[str, tuple[str, str, int, str]]] = {
    "supercharge/redis-github-action": ("redis", "redis", 6379, "redis-version"),
    "supercharge/mongodb-github-action": ("mongodb", "mongo", 27017, "mongodb-version"),
}


_NAMED_TEST: Final = re.compile(
    r"^(?:(?:run|execute) )?(?:the )?(?:(?!e2e|lint|install|upload|setup|prepare|build|cache|"
    r"download|integration|browser|coverage|skip)\w+ )?(?:tests?|test suite|unit ?tests?)$",
    re.IGNORECASE,
)


def _trust_name(job: Job, script: str, start: int, folder: str) -> None:
    """A step called "Run tests" runs tests, also with a tool that this one does not know."""

    added = job.lines[start:]
    if any(line.kind == "test" for line in added):
        return
    for index in range(len(job.lines) - 1, start - 1, -1):
        line = job.lines[index]
        if line.kind == "other" and not _is_simple(line.command):
            job.lines[index] = replace(line, kind="test")
            return
    # A script such as ./check.sh is otherwise taken for a check of the style.
    command = script.strip()
    if not added and re.fullmatch(r"(?:(?:ba|z)?sh )?(?:\./|\w[\w-]*/)[\w./-]+", command):
        job.lines.append(Line("test", command, folder))


def _best_of(language: str, value: str) -> str:
    """One version out of a value that may list several, one per line."""

    items = [item.strip() for item in value.splitlines() if item.strip()]
    return max(items, key=lambda item: preference(language, item)) if items else ""


def _filled(value: str, facts: Mapping[str, Any]) -> str:
    text, known = substitute(value, facts)
    return text if known else ""


def _known_env(table: Any, facts: Mapping[str, Any]) -> dict[str, str]:
    """Environment variables whose values do not depend on a secret."""

    values: dict[str, str] = {}
    for name, value in table.items() if isinstance(table, dict) else ():
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z_]\w*", name):
            text, known = substitute(value, {**facts, "env": {**facts["env"], **values}})
            if known:
                values[name] = text
    return values


def _run_folder(table: dict[str, Any], default: str) -> str:
    defaults = table.get("defaults")
    run = defaults.get("run") if isinstance(defaults, dict) else None
    folder = run.get("working-directory") if isinstance(run, dict) else None
    return _join(".", folder) if isinstance(folder, str) and "$" not in folder else default


def _folder_of(value: Any, facts: Mapping[str, Any], default: str, workspace: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return default
    text = _filled(value, facts).strip().removeprefix(workspace).lstrip("/")
    return _join(".", text) if text else default


def _join(folder: str, name: str) -> str:
    import posixpath

    path = posixpath.normpath(posixpath.join(folder, name.strip()))
    return "." if path.startswith(("..", "/")) else path


_TYPICAL: Final[dict[str, str]] = {
    "python": r"\b(?:python3?|pip3?|uv|pytest|tox|nox|poetry|pdm|pipenv|hatch|unittest)\b",
    "node": r"\b(?:npm|npx|yarn|pnpm|bun|node|jest|vitest)\b",
    "go": r"\b(?:go|gotestsum)\s",
    "rust": r"\b(?:cargo|rustup|cross)\b",
    "java": r"\b(?:mvnw?|gradlew?|java|javac|ant|sbt)\b",
    "dotnet": r"\bdotnet\b",
    "php": r"\b(?:composer|php|phpunit|pest)\b",
    "ruby": r"\b(?:bundle|rake|rspec|ruby|rails|gem)\b",
    "c": r"\b(?:cmake|ctest|make|meson|ninja|configure|gcc|clang)\b",
}


def fitness(job: Job, language: str) -> float:
    """The job's score as a way to test a project in ``language``."""

    pattern = _TYPICAL.get(language, rf"\b{re.escape(language)}\b")
    lines = job.of("install", "build", "test")
    typical = sum(1 for line in lines if re.search(pattern, line.command))
    score = job.score + 6 * (language in job.versions) + min(typical, 3) * 2
    others = {name for name in job.versions if name != language and name in _TYPICAL}
    if not typical and language not in job.versions:
        score -= 6 + 4 * bool(others)
    tests = [line.command for line in job.of("test")]
    if tests and not any(re.search(pattern, test) for test in tests):
        # The tests of the website of a PHP library say nothing about the library.
        foreign = "|".join(_TYPICAL[name] for name in _TYPICAL if name not in {language, "c"})
        score -= 30 * all(re.search(foreign, test) for test in tests)
    return score


def is_partial(job: Job) -> bool:
    """Whether the job only runs a chosen part of the tests."""

    return all(_SELECTED.search(joined(line.command)) for line in job.of("test"))


__all__ = [
    "Job",
    "Line",
    "combinations",
    "fitness",
    "is_partial",
    "preference",
    "read_jobs",
]
