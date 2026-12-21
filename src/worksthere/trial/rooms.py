"""Where commands run: a fresh container, or this computer with an empty home.

A container receives the project as a stream of files.  Nothing of this computer is
mounted, so a command inside can only change its own copy.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final

from .languages.base import HOME
from .plan import Part, Service
from .tree import CONTAINER_USER, Tree, write_tar

LABEL: Final[str] = "worksthere"
CACHE_VOLUME: Final[str] = "worksthere-cache"
_KEPT_START: Final[int] = 400_000
_KEPT_END: Final[int] = 1_600_000
_CAPABILITIES: Final[tuple[str, ...]] = (
    # What package installation as administrator needs, and nothing else.
    "CHOWN",
    "DAC_OVERRIDE",
    "FOWNER",
    "FSETID",
    "KILL",
    "SETFCAP",
    "SETGID",
    "SETUID",
)
_CACHE_VARIABLES: Final[dict[str, str]] = {
    "PIP_CACHE_DIR": "pip",
    "UV_CACHE_DIR": "uv",
    "npm_config_cache": "npm",
    "npm_config_store_dir": "pnpm",
    "YARN_CACHE_FOLDER": "yarn",
    "YARN_GLOBAL_FOLDER": "yarn-global",
    "BUN_INSTALL_CACHE_DIR": "bun",
    "GOMODCACHE": "go-mod",
    "COMPOSER_CACHE_DIR": "composer",
    "NUGET_HTTP_CACHE_PATH": "nuget",
}

Listener = Callable[[str], None]
Tick = Callable[[], None]


class RoomError(RuntimeError):
    """The clean room could not be prepared; nothing is known about the project."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


@dataclass
class Outcome:
    """What a command did."""

    code: int
    seconds: float
    output: str
    timed_out: bool = False
    out_of_memory: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


# --- running a program -----------------------------------------------------------------


class _Keeper:
    """Keep the start and the end of a long output."""

    def __init__(self) -> None:
        self.start: list[str] = []
        self.end: list[str] = []
        self.start_size = self.end_size = 0
        self.dropped = False

    def add(self, line: str) -> None:
        if self.start_size < _KEPT_START:
            self.start.append(line)
            self.start_size += len(line) + 1
            return
        self.end.append(line)
        self.end_size += len(line) + 1
        if self.end_size > 2 * _KEPT_END:
            while self.end_size > _KEPT_END:
                self.end_size -= len(self.end.pop(0)) + 1
            self.dropped = True

    def text(self) -> str:
        middle = ["[... output left out ...]"] if self.dropped else []
        return "\n".join([*self.start, *middle, *self.end])


def _read_lines(stream: IO[bytes], lines: queue.Queue[str | None]) -> None:
    pending = b""
    while chunk := stream.read1(65536):  # type: ignore[attr-defined]
        pending += chunk
        *whole, pending = pending.split(b"\n")
        for line in whole:
            lines.put(line.decode("utf-8", "replace"))
        if len(pending) > 1_000_000:
            lines.put(pending.decode("utf-8", "replace"))
            pending = b""
    if pending:
        lines.put(pending.decode("utf-8", "replace"))
    lines.put(None)


def run_program(
    argv: list[str] | str,
    *,
    limit: float | None = None,
    feed: Callable[[IO[bytes]], None] | None = None,
    listen: Listener | None = None,
    tick: Tick | None = None,
    stop: Callable[[subprocess.Popen[bytes]], None] | None = None,
    **options: Any,
) -> Outcome:
    """Run a program, passing on its output line by line."""

    started = time.monotonic()
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE if feed else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        **options,
    )
    lines: queue.Queue[str | None] = queue.Queue(maxsize=100_000)
    assert process.stdout is not None
    threading.Thread(target=_read_lines, args=(process.stdout, lines), daemon=True).start()
    if feed is not None:
        threading.Thread(target=_feed, args=(process, feed), daemon=True).start()
    kept = _Keeper()
    timed_out = False
    try:
        while True:
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                line = ""
                if process.poll() is not None and lines.empty() and _drained(lines):
                    break
            else:
                if line is None:
                    break
                line = _clean(line)
                kept.add(line)
                if listen is not None:
                    listen(line)
            if tick is not None:
                tick()
            if limit is not None and time.monotonic() - started > limit:
                timed_out = True
                break
        if timed_out:
            (stop or _kill)(process)
        code = process.wait(timeout=60)
    except BaseException:
        (stop or _kill)(process)
        raise
    return Outcome(code, time.monotonic() - started, kept.text(), timed_out)


def _drained(lines: queue.Queue[str | None]) -> bool:
    # A grandchild may hold the pipe open after the program itself has ended.
    time.sleep(0.5)
    return lines.empty()


def _feed(process: subprocess.Popen[bytes], feed: Callable[[IO[bytes]], None]) -> None:
    assert process.stdin is not None
    try:
        with process.stdin as stream:
            feed(stream)
    except OSError:
        # The program ended early; its exit code tells the rest.
        pass


def _kill(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()


_ESCAPES: Final = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")


def _clean(line: str) -> str:
    """One line of output as a person would finally see it."""

    line = _ESCAPES.sub("", line.rstrip("\r"))
    if "\r" in line:
        # A progress bar rewrites its line; only the last state counts.
        line = next((part for part in reversed(line.split("\r")) if part.strip()), "")
    return "".join(c for c in line if c == "\t" or c >= " ")


# --- container engines -----------------------------------------------------------------


@dataclass(frozen=True)
class Engine:
    """An installed container engine that answers."""

    program: str
    title: str
    memory: int = 0
    linux: bool = True

    @property
    def podman(self) -> bool:
        return self.title == "Podman"

    def image(self, reference: str) -> str:
        """Podman does not guess a registry when it cannot ask."""

        first, slash, _ = reference.partition("/")
        if not self.podman or (slash and ("." in first or ":" in first or first == "localhost")):
            return reference
        return "docker.io/" + (reference if slash else "library/" + reference)


def find_engine() -> Engine | None:
    """The first engine that answers; ``None`` when none is installed.

    Raises :class:`RoomError` when one is installed but not running.
    """

    stopped = None
    # For computers that have both.
    chosen = os.environ.get("WORKSTHERE_ENGINE", "").lower()
    for title in ("Docker", "Podman"):
        program = shutil.which(title.lower())
        if program is None or chosen and chosen != title.lower():
            continue
        try:
            completed = subprocess.run(
                [program, "info", "--format", "{{json .}}"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            stopped = stopped or title
            continue
        engine = _engine(program, title, completed.stdout) if completed.returncode == 0 else None
        if engine is not None:
            return engine
        stopped = stopped or title
    if stopped is None:
        return None
    start = {
        "Docker": "Start Docker Desktop, or on Linux: sudo systemctl start docker",
        "Podman": "Run: podman machine start",
    }[stopped]
    raise RoomError(f"{stopped} is installed but not running.", start)


def _engine(program: str, title: str, output: bytes) -> Engine | None:
    try:
        data = json.loads(output)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if "host" in data:
        # The "docker" command may be Podman under another name.
        host = data["host"] if isinstance(data["host"], dict) else {}
        return Engine(program, "Podman", int(host.get("memTotal") or 0))
    if not data.get("ServerVersion"):
        return None
    system = str(data.get("OSType") or "linux")
    return Engine(program, title, int(data.get("MemTotal") or 0), system == "linux")


# --- a container -----------------------------------------------------------------------


@dataclass
class ContainerRoom:
    """One fresh container, used for every step of one part."""

    engine: Engine
    image: str
    # Where the project lives inside.
    project: str
    # Downloads may be kept between runs; only for the person's own projects.
    cache: bool = False
    hosts: tuple[str, ...] = ()
    name: str = field(default_factory=lambda: f"worksthere-{os.urandom(5).hex()}")
    services: list[str] = field(default_factory=list)
    shell: str = "bash"
    kind: str = "container"
    # Everything newer than this file was made by the project's own commands.
    marker: str = "/tmp/.worksthere-start"
    _oom: int = 0

    @property
    def title(self) -> str:
        return self.engine.title

    def _call(self, *arguments: str, **options: Any) -> Outcome:
        return run_program([self.engine.program, *arguments], **options)

    # --- opening ---------------------------------------------------------------------

    def has_image(self, image: str | None = None) -> bool:
        reference = self.engine.image(image or self.image)
        return self._call("image", "inspect", "--format", "{{.Id}}", reference, limit=60).ok

    def pull(self, listen: Listener | None = None, tick: Tick | None = None) -> None:
        self._pull(self.image, listen, tick)

    def _pull(self, image: str, listen: Listener | None, tick: Tick | None) -> None:
        reference = self.engine.image(image)
        for attempt in range(3):
            outcome = self._call("pull", reference, listen=listen, tick=tick, limit=1800)
            if outcome.ok:
                return
            if re.search(r"not found|manifest unknown|denied|unauthorized", outcome.output):
                raise RoomError(f"The image {image} does not exist or is private.")
            time.sleep(3 * (attempt + 1))
        lines = [line for line in outcome.output.splitlines() if line.strip()]
        raise RoomError(
            f"The image {image} could not be downloaded.", lines[-1][:300] if lines else ""
        )

    def open(self) -> None:
        arguments = [
            "run",
            "--detach",
            "--name",
            self.name,
            "--label",
            f"{LABEL}=1",
            "--entrypoint",
            "tail",
            "--user",
            "0:0",
            "--workdir",
            "/",
            "--cap-drop",
            "ALL",
            *(part for name in _CAPABILITIES for part in ("--cap-add", name)),
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "4096",
            "--shm-size",
            "1g",
        ]
        if self.engine.podman:
            arguments += ["--security-opt", "label=disable"]
        else:
            arguments += ["--init"]
        if self.engine.memory:
            # Leave the engine room to breathe, so that a hungry test cannot stop it.
            limit = str(max(self.engine.memory * 85 // 100, 512 * 1024**2))
            arguments += ["--memory", limit, "--memory-swap", limit]
        for host in self.hosts:
            arguments += ["--add-host", f"{host}:127.0.0.1"]
        if self.cache:
            arguments += ["--volume", f"{CACHE_VOLUME}:/cache"]
        arguments += [self.engine.image(self.image), "-f", "/dev/null"]
        outcome = self._call(*arguments, limit=300)
        if not outcome.ok:
            self.close()
            raise RoomError("The container did not start.", outcome.output.strip()[-400:])
        prepared = self._exec(_PREPARE.format(user=CONTAINER_USER, home=HOME), root=True, limit=120)
        if not prepared.ok:
            self.close()
            raise RoomError("The container could not be prepared.", prepared.output.strip()[-400:])
        if "no bash" in prepared.output:
            self.shell = "sh"
        if "cache is busy" in prepared.output:
            self.cache = False

    def _exec(self, script: str, *, root: bool, limit: float) -> Outcome:
        user = "0:0" if root else f"{CONTAINER_USER}:{CONTAINER_USER}"
        return self._call("exec", "--user", user, self.name, "sh", "-c", script, limit=limit)

    def send(self, tree: Tree) -> int:
        """Stream the project into the container; return the number of files."""

        sent = 0

        def feed(stream: IO[bytes]) -> None:
            nonlocal sent
            sent = write_tar(tree, stream)

        user = f"{CONTAINER_USER}:{CONTAINER_USER}"
        unpack = 'mkdir -p "$1" && exec tar -xf - -C "$1"'
        outcome = self._call(
            "exec", "--interactive", "--user", user, self.name, "sh", "-c", unpack, "sh",
            self.project, feed=feed, limit=1800,
        )  # fmt: skip
        if not outcome.ok or not sent:
            raise RoomError(
                "The project could not be copied into the container.", outcome.output.strip()[-400:]
            )
        self._exec(f"touch {self.marker}", root=False, limit=30)
        return sent

    # --- services --------------------------------------------------------------------

    def start_services(self, services: Iterable[Service], tick: Tick | None = None) -> list[str]:
        """Start databases next to the project; return the names that did not start."""

        failed = []
        for number, service in enumerate(services):
            name = f"{self.name}-{number}"
            if not self.has_image(service.image):
                try:
                    self._pull(service.image, None, tick)
                except RoomError:
                    failed.append(service.name)
                    continue
            environment = [part for k, v in service.env for part in ("--env", f"{k}={v}")]
            outcome = self._call(
                "run", "--detach", "--name", name, "--label", f"{LABEL}=1",
                # Sharing the network makes the service reachable on localhost.
                "--network", f"container:{self.name}", "--pids-limit", "1024",
                *environment, self.engine.image(service.image), limit=300, tick=tick,
            )  # fmt: skip
            self.services.append(name)
            if not outcome.ok or not self._healthy(name, service, tick):
                failed.append(service.name)
        return failed

    def _healthy(self, name: str, service: Service, tick: Tick | None) -> bool:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if service.health:
                ready = self._call("exec", name, "sh", "-c", service.health, limit=30).ok
            else:
                probe = " && ".join(
                    f"(exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null" for port in service.ports
                )
                ready = self._call("exec", self.name, "bash", "-c", probe or "true", limit=30).ok
            if ready:
                return True
            if tick is not None:
                tick()
            time.sleep(1)
        return False

    # --- commands --------------------------------------------------------------------

    def environment(self, part: Part) -> dict[str, str]:
        values = {
            "HOME": HOME,
            "USER": "dev",
            "LOGNAME": "dev",
            "SHELL": "/bin/bash",
            "LANG": "C.UTF-8",
            "TERM": "dumb",
            # A cached result would claim that tests ran when they did not.
            "GOCACHE": "/tmp/go-build",
            "npm_config_side_effects_cache": "false",
            "GITHUB_WORKSPACE": self.project,
            "GITHUB_ENV": "/tmp/github_env",
            "GITHUB_PATH": "/tmp/github_path",
            "GITHUB_OUTPUT": "/tmp/github_output",
            "GITHUB_STEP_SUMMARY": "/tmp/github_summary",
            "RUNNER_TEMP": "/tmp",
            "RUNNER_OS": "Linux",
        }
        if part.language != "python":
            # Scripts of the project may call pip, and only this container is at risk.
            values["PIP_BREAK_SYSTEM_PACKAGES"] = "1"
        if self.cache:
            values.update({name: f"/cache/{folder}" for name, folder in _CACHE_VARIABLES.items()})
        values.update(part.env)
        return values

    def run(
        self,
        command: str,
        *,
        folder: str = ".",
        env: Mapping[str, str],
        path: Iterable[str] = (),
        limit: float | None = None,
        root: bool = False,
        listen: Listener | None = None,
        tick: Tick | None = None,
    ) -> Outcome:
        """Run a shell command as an ordinary person, or as administrator."""

        place = self.project if folder == "." else f"{self.project}/{folder}"
        user = "0:0" if root else f"{CONTAINER_USER}:{CONTAINER_USER}"
        folders = [*path, f"{HOME}/.local/bin"]
        script = f'export PATH="{":".join(folders)}:$PATH"\n{command}'
        options = ["-e", "-o", "pipefail"] if root and self.shell == "bash" else ["-e"]
        arguments = ["exec", "--user", user, "--workdir", "/" if root else place]
        if root:
            env = {
                "HOME": "/root",
                "LANG": "C.UTF-8",
                "DEBIAN_FRONTEND": "noninteractive",
                "TERM": "dumb",
            }
        for name, value in env.items():
            arguments += ["--env", f"{name}={value}"]
        outcome = self._call(
            *arguments, self.name, self.shell, *options, "-c", script,
            limit=limit, listen=listen, tick=tick,
        )  # fmt: skip
        if outcome.timed_out and not root:
            # Only the client has ended.  The program would disturb the next step.
            self._exec("kill -9 -1; true", root=False, limit=30)
        if not outcome.ok:
            outcome.out_of_memory = self._ran_out_of_memory()
        return outcome

    def _ran_out_of_memory(self) -> bool:
        found = self._exec(
            "cat /sys/fs/cgroup/memory.events /sys/fs/cgroup/memory/memory.oom_control "
            "2>/dev/null; true",
            root=True,
            limit=30,
        )
        kills = sum(int(n) for n in re.findall(r"^oom_kill (\d+)", found.output, re.MULTILINE))
        before, self._oom = self._oom, kills
        return kills > before

    def settings_from_steps(self) -> tuple[dict[str, str], list[str]]:
        """Variables and folders that a workflow step left for the next ones."""

        script = "cat /tmp/github_path 2>/dev/null; echo ----; cat /tmp/github_env 2>/dev/null"
        found = self._exec(script + "; true", root=False, limit=30).output
        folders, _, table = found.partition("----\n")
        values = dict(
            re.findall(r"^([A-Za-z_]\w*)=(.*)$", re.sub(r"<<(\w+)\n.*?\n\1", "", table), re.M)
        )
        return values, [line for line in folders.splitlines() if line.startswith("/")]

    def close(self) -> None:
        for name in [*self.services, self.name]:
            try:
                self._call("rm", "--force", "--volumes", name, limit=60)
            except (OSError, subprocess.TimeoutExpired):
                continue
        self.services = []


# "tail" keeps the container alive; everything else is run by "exec".
_PREPARE: Final[str] = r"""
set -e
add() {{ [ ! -f "/etc/$1" ] || grep -q '^dev:' "/etc/$1" || echo "$2" >> "/etc/$1"; }}
add passwd 'dev:x:{user}:{user}:dev:{home}:/bin/bash'
add group 'dev:x:{user}:'
add shadow 'dev:*:19000:0:99999:7:::'
mkdir -p {home}/.local/bin {home}/.cache /tmp
chmod 1777 /tmp
if [ -d /cache ]; then
    # One room at a time uses the cache; "sleep" holds the lock until the container is removed.
    exec 9> /cache/.lock
    if flock -n 9 2> /dev/null; then
        sleep 2147483647 < /dev/null > /dev/null 2>&1 &
        # A wheel built earlier would hide that a system library is missing.
        rm -rf /cache/pip/wheels /cache/uv/sdists-v* /cache/uv/built-wheels-v*
        chown {user}:{user} /cache
        if [ -d /usr/local/cargo ]; then
            mkdir -p /cache/cargo-registry && chown {user}:{user} /cache/cargo-registry
            rm -rf /usr/local/cargo/registry
            ln -s /cache/cargo-registry /usr/local/cargo/registry
        fi
    else
        echo cache is busy
    fi
    exec 9>&-
fi
chown {user}:{user} {home} {home}/.local {home}/.local/bin {home}/.cache
command -v bash > /dev/null || echo no bash
"""


def leftovers(engine: Engine) -> list[str]:
    """Containers of runs that were stopped before they could clean up."""

    outcome = run_program(
        [engine.program, "ps", "--all", "--quiet", "--filter", f"label={LABEL}=1"], limit=60
    )
    return outcome.output.split() if outcome.ok else []


# --- this computer ---------------------------------------------------------------------


class LocalRoom:
    """A temporary folder with an empty home on this computer."""

    kind = "local"
    title = "this computer"

    def __init__(self, part: Part, project: str, cache: Path | None = None) -> None:
        self.part = part
        # The path that plans use, and the real folders behind it.
        self.project = project
        self.home = Path()
        self.root = Path()
        self.cache = cache
        self._context: Any = None
        self._home: Any = None
        self._launch = dict(os.environ)

    def open(self) -> None:
        from ..verification.engine import local_home

        self._context = local_home(Path.cwd().resolve(), self._launch)
        home = self._home = self._context.__enter__()
        self.home = home.path
        self.root = home.path / self.project.rsplit("/", 1)[-1]
        self.root.mkdir()
        missing = self._missing_program(home.environment["PATH"])
        if missing:
            self.close()
            raise RoomError(
                f"{missing} is not installed on this computer.",
                "Install it, or use Docker or Podman, which bring their own.",
            )
        # Windows programs cannot even create random numbers without SYSTEMROOT.
        for name in ("SYSTEMROOT", "PATHEXT"):
            if name in os.environ:
                home.environment[name] = os.environ[name]
        temporary = home.path / "tmp"
        temporary.mkdir()
        for name in ("TEMP", "TMP", "TMPDIR"):
            home.environment[name] = str(temporary)
        if self.cache is not None:
            for name, folder in _CACHE_VARIABLES.items():
                home.environment[name] = str(self.cache / folder)

    def add_python(self) -> None:
        """Give the project a Python environment of its own.

        Plain pip would otherwise install into this computer's Python.
        """

        home = self._home
        environment = {**self._launch, **home.environment}
        target = home.path / "venv"
        python = self.part.interpreter or shutil.which("python3", path=environment["PATH"])
        python = python or shutil.which("python", path=environment["PATH"])
        if python is None:
            raise RoomError("Python was not found on this computer.")
        uv = shutil.which("uv", path=environment["PATH"])
        # uv makes the same environment much faster.
        commands = (
            [[uv, "venv", "--quiet", "--seed", "--no-project", "--python", python]] if uv else []
        )
        commands.append([python, "-m", "venv"])
        for command in commands:
            made = run_program([*command, str(target)], limit=180, env=environment, cwd=home.path)
            if made.ok:
                programs = target / ("Scripts" if os.name == "nt" else "bin")
                home.environment["PATH"] = str(programs) + os.pathsep + home.environment["PATH"]
                home.environment["VIRTUAL_ENV"] = str(target)
                return
            shutil.rmtree(target, ignore_errors=True)
        raise RoomError(
            "This computer's Python could not make a new environment.",
            made.output.strip()[-300:],
        )

    def _missing_program(self, path: str) -> str | None:
        for name in self.part.programs:
            if name == "python" and self.part.interpreter:
                continue
            names = (name, "python3") if name == "python" else (name,)
            if not any(shutil.which(item, path=path) for item in names):
                return name
        return None

    def send(self, tree: Tree) -> int:
        """Write the project's files into the temporary folder."""

        count = 0
        for path, entry in tree.entries.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            source = path
            if entry.link is not None:
                try:
                    os.symlink(entry.link, target)
                    count += 1
                    continue
                except OSError:
                    # Windows allows links only to administrators; a copy reads the same.
                    real = tree.follow(path)
                    if real is None:
                        continue
                    source = real
            size, stream = tree.stream(source)
            with stream, target.open("wb") as output:
                shutil.copyfileobj(stream, output)
            if entry.executable and os.name != "nt":
                target.chmod(0o755)
            count += 1
        git = tree.git_directory()
        if git is not None:
            shutil.copytree(git, self.root / ".git")
        return count

    def start_services(self, services: Iterable[Service], tick: Tick | None = None) -> list[str]:
        return [service.name for service in services]

    def environment(self, part: Part) -> dict[str, str]:
        values = {**self._home.environment, "TERM": "dumb"}
        for name, value in part.env.items():
            if name != "VIRTUAL_ENV":
                values[name] = self._real(value)
        return values

    def _real(self, text: str) -> str:
        """Replace the container's folders by the ones on this computer."""

        text = text.replace(self.project, str(self.root))
        return text.replace(HOME, str(self.home))

    def run(
        self,
        command: str,
        *,
        folder: str = ".",
        env: Mapping[str, str],
        path: Iterable[str] = (),
        limit: float | None = None,
        root: bool = False,
        listen: Listener | None = None,
        tick: Tick | None = None,
    ) -> Outcome:
        environment = dict(env)
        folders = [self._real(item) for item in path if not item.startswith(f"{HOME}/venv")]
        environment["PATH"] = os.pathsep.join([*folders, environment["PATH"]])
        options: dict[str, Any] = {"cwd": self.root / folder, "env": environment}
        argv: list[str] | str
        if sys.platform == "win32":
            shell = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "cmd.exe")
            argv = f'"{shell}" /d /s /c "{self._real(command)}"'
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            program = shutil.which("bash") or "/bin/sh"
            argv = [program, "-e", "-c", self._real(command)]
            options["start_new_session"] = True
        outcome = run_program(
            argv, limit=limit, listen=listen, tick=tick, stop=_stop_tree, **options
        )
        # The temporary folder means nothing to a reader; the usual name does.
        outcome.output = self._usual(outcome.output)
        return outcome

    def _usual(self, text: str) -> str:
        for real, usual in ((str(self.root), self.project), (str(self.home), HOME)):
            text = text.replace(real, usual).replace(real.replace("\\", "/"), usual)
            text = text.replace(real.replace("\\", "\\\\"), usual)
        return text

    def settings_from_steps(self) -> tuple[dict[str, str], list[str]]:
        return {}, []

    def close(self) -> None:
        if self._context is not None:
            context, self._context = self._context, None
            context.__exit__(None, None, None)


def _stop_tree(process: subprocess.Popen[bytes]) -> None:
    """Stop a program and everything it started."""

    if process.poll() is not None:
        return
    if sys.platform == "win32":
        taskkill = os.path.join(
            os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "taskkill.exe"
        )
        subprocess.run(
            [taskkill, "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()


Room = ContainerRoom | LocalRoom

__all__ = [
    "CACHE_VOLUME",
    "ContainerRoom",
    "Engine",
    "LABEL",
    "LocalRoom",
    "Outcome",
    "Room",
    "RoomError",
    "find_engine",
    "leftovers",
    "run_program",
]
