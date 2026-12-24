"""Approval-gated subprocess execution for verification plans."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sysconfig
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import IO, Callable, Mapping

from ..application.events import EventSink, emit
from ..models import (
    CommandExecution,
    CommandSpec,
    EnvironmentFingerprint,
    Evidence,
    ResultState,
    VerificationClass,
    VerificationRun,
)
from .engine import (
    LOCAL_LIMITATION,
    LocalHome,
    container_engine,
    container_user,
    engine_environment,
    engine_image,
    installs_with_pip,
    is_podman,
    local_home,
)
from .planner import PlannedCommand, PlanPhase, VerificationPlan
from .redaction import bounded_redact
from .variation import BASE_MOUNT, RunVariation, relocate, set_tree_mtime
from .workspace import WorkspaceError, materialize_workspace

DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024
DEFAULT_DOCKER_CPUS = "1"
DEFAULT_DOCKER_MEMORY = "512m"
DEFAULT_DOCKER_PIDS_LIMIT = "128"
DEFAULT_TIMEOUT_SECONDS = 600.0
# A stop for runaway processes only.  The time limit is what bounds a slow build; a
# compiler using every core passes two CPU minutes long before that.
DEFAULT_HOST_CPU_SECONDS = 3600
PYTHON_DOCKER_IMAGE = "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"
NODE_DOCKER_IMAGE = "node:22-slim"
DEFAULT_ENV_ALLOWLIST = frozenset(
    {
        "CI",
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "PATH",
        "PATHEXT",
        "PYTHONIOENCODING",
        "PYTHONUNBUFFERED",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USER",
        "USERNAME",
    }
)
_SECRET_ENV_RE = __import__("re").compile(
    r"(?i)(?:token|secret|password|passwd|api[_-]?key|private[_-]?key|credential)"
)
# Docker client failures start a line with the client's own prefix.  Matching only
# at line starts (and only for the exit codes the client uses) keeps a test that
# merely *prints* these words from being reclassified as an infrastructure error.
_DOCKER_STARTUP_ERROR_RE = re.compile(
    r"^\s*(?:docker(?:\.exe)?: |error response from daemon|"
    r"cannot connect to the docker daemon|"
    r"the command ['\"]?docker(?:\.exe)?['\"]? could not be found)",
    re.IGNORECASE | re.MULTILINE,
)
_DOCKER_CLIENT_EXIT_CODES = frozenset({1, 125, 126, 127})
# Podman starts its own failures with a bare "Error:", which programs print too.  Its
# exit code 125 is reserved for Podman itself; 126 and 127 also need the runtime's name.
_PODMAN_ERROR_RE = re.compile(r"^Error: ", re.MULTILINE)
_PODMAN_RUNTIME_ERROR_RE = re.compile(
    r"^Error: .*\b(?:crun|runc|OCI runtime|cannot connect to podman)\b",
    re.IGNORECASE | re.MULTILINE,
)
_CONTAINER_HOST_ENV_NAMES = frozenset(
    {"PATH", "PATHEXT", "HOME", "USER", "USERNAME", "TEMP", "TMP", "TMPDIR", "SYSTEMROOT"}
)


def docker_image_for_profile(profile: str) -> str:
    """Return the default image tag for a registered verification profile."""

    from .profiles import get_profile

    spec = get_profile(profile)
    return spec.image if spec is not None else PYTHON_DOCKER_IMAGE


def docker_image_for_plan(plan: VerificationPlan) -> str:
    """The plan's own image when it declares one, else its profile's default."""

    return plan.image or docker_image_for_profile(plan.profile)


def docker_memory_for_plan(plan: VerificationPlan, configured: str) -> str:
    """Raise the default memory limit for profiles that need more; never lower a choice."""

    if configured != DEFAULT_DOCKER_MEMORY:
        return configured
    from .profiles import get_profile

    spec = get_profile(plan.profile)
    return plan.docker_memory or (spec.docker_memory if spec is not None else None) or configured


class VerificationStatus(str, Enum):
    """Operational status of an approved or policy-gated verification."""

    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"
    TIMEOUT = "timeout"
    INFRA_ERROR = "infra_error"
    DENIED = "denied"
    PREPARED = "prepared"
    CANCELED = "canceled"
    ACQUISITION_FAILED = "acquisition_failed"


# A shorter name is useful to callers that model command execution rather than
# the complete verification run.
ExecutionStatus = VerificationStatus


def _is_allowed_name(name: str, allowlist: frozenset[str]) -> bool:
    return name in allowlist and not _SECRET_ENV_RE.search(name)


def _container_environment(
    environment: Mapping[str, str],
    *,
    profile: str | None = None,
    mount: str = BASE_MOUNT,
) -> dict[str, str]:
    """Filter host platform variables, then apply trusted Docker profile controls."""

    container_environment = {
        name: value for name, value in environment.items() if name not in _CONTAINER_HOST_ENV_NAMES
    }
    from .profiles import get_profile

    spec = get_profile(profile)
    if spec is not None and spec.docker_env:
        # Each phase gets a fresh container; only the per-run workspace persists, so
        # profiles keep their tool caches under it.
        container_environment.update(
            {name: relocate(value, mount) for name, value in spec.docker_env.items()}
        )
    return container_environment


def _mount_field(value: str) -> str:
    """Quote one ``--mount`` field the way Docker parses it (CSV), so a path that
    contains a comma or a quote cannot add or change mount options."""

    if any(character in value for character in (",", '"', "\n", "\r")):
        return '"' + value.replace('"', '""') + '"'
    return value


def _is_docker_startup_error(stderr: str, exit_code: int | None = None) -> bool:
    """Return whether Docker failed before the requested process could start.

    A successful exit (0) is never a startup error, and the exit code must be one
    the Docker client itself produces.
    """

    if exit_code is not None and exit_code not in _DOCKER_CLIENT_EXIT_CODES:
        return False
    return _DOCKER_STARTUP_ERROR_RE.search(stderr) is not None


def _is_podman_startup_error(stderr: str, exit_code: int | None) -> bool:
    if exit_code == 125:
        return _PODMAN_ERROR_RE.search(stderr) is not None
    return exit_code in {126, 127} and _PODMAN_RUNTIME_ERROR_RE.search(stderr) is not None


def sanitize_environment(
    source: Mapping[str, str] | None = None,
    *,
    overrides: Mapping[str, str] | None = None,
    allowlist: frozenset[str] = DEFAULT_ENV_ALLOWLIST,
    default_path: bool = True,
) -> dict[str, str]:
    """Return only explicitly allowlisted, non-secret environment variables."""

    values = os.environ if source is None else source
    sanitized = {
        name: value
        for name, value in values.items()
        if _is_allowed_name(name, allowlist) and isinstance(value, str)
    }
    for name, value in (overrides or {}).items():
        if _is_allowed_name(name, allowlist) and isinstance(value, str):
            sanitized[name] = value
    if default_path:
        sanitized.setdefault("PATH", os.defpath)
    return sanitized


def evidence_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Portable observations retain names without disclosing host path/user values."""
    return {
        name: "<REDACTED_HOST_VALUE>" if name in _CONTAINER_HOST_ENV_NAMES else value
        for name, value in environment.items()
    }


def _omitted_environment_names(
    source: Mapping[str, str], *, allowlist: frozenset[str]
) -> tuple[str, ...]:
    return tuple(sorted(name for name in source if not _is_allowed_name(name, allowlist)))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _environment_fingerprint(
    environment: Mapping[str, str], backend: str
) -> EnvironmentFingerprint:
    digest_input = json.dumps(
        {"backend": backend, "names": sorted(environment), "values": environment},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return EnvironmentFingerprint(
        os_name="unknown" if backend == "docker" else platform.system(),
        architecture="unknown"
        if backend == "docker"
        else (platform.machine() or sysconfig.get_platform()),
        os_version=None if backend == "docker" else platform.platform(),
        python_version=None if backend == "docker" else platform.python_version(),
        runtime_versions={} if backend == "docker" else {"python": platform.python_version()},
        tool_versions={"backend": backend, "measurement_scope": "launcher environment"},
        environment_digest=hashlib.sha256(digest_input).hexdigest(),
    )


def verification_completed(plan: VerificationPlan, commands: tuple[CommandExecution, ...]) -> bool:
    """A pass requires the complete required argv sequence, including verification."""
    return (
        any(item.phase is PlanPhase.VERIFICATION for item in plan.commands)
        and len(commands) == len(plan.commands)
        and all(
            observed.succeeded
            and observed.result_state is ResultState.VERIFIED_PASS
            and (observed.command.executable, *observed.command.args) == planned.argv
            and (observed.command.cwd or ".") == (planned.command.cwd or ".")
            for planned, observed in zip(plan.commands, commands, strict=True)
        )
    )


def _resource_preexec(
    *,
    cpu_seconds: int | None,
    address_space_bytes: int | None,
) -> tuple[Callable[[], None] | None, tuple[str, ...]]:
    if os.name == "nt":
        return None, ("Process resource limits are unavailable on this platform.",)
    if threading.active_count() > 1:
        return None, ("Host resource limits omitted while terminal threads are active.",)
    try:
        import resource
    except ImportError:
        return None, ("Process resource limits are unavailable on this platform.",)

    def limit_resources() -> None:
        setrlimit = getattr(resource, "setrlimit", None)
        if callable(setrlimit):
            rlimit_cpu = getattr(resource, "RLIMIT_CPU", None)
            if cpu_seconds is not None and rlimit_cpu is not None:
                setrlimit(rlimit_cpu, (cpu_seconds, cpu_seconds))
            rlimit_as = getattr(resource, "RLIMIT_AS", None)
            if address_space_bytes is not None and rlimit_as is not None:
                setrlimit(rlimit_as, (address_space_bytes, address_space_bytes))

    return limit_resources, ()


class _OutputCollector:
    def __init__(self, stream: IO[bytes], maximum: int) -> None:
        self._stream = stream
        self._maximum = maximum
        # Keep the beginning and the end: a test runner's summary is at the end.
        self._head_limit = maximum // 2
        self._tail_limit = maximum - self._head_limit
        self._head = bytearray()
        self._tail = bytearray()
        self._total = 0
        self.error: str | None = None
        self._thread = threading.Thread(target=self._collect, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _collect(self) -> None:
        try:
            self._read()
        except (OSError, ValueError):
            self.error = "Output pipe could not be read completely."

    def _read(self) -> None:
        stream = self._stream
        while True:
            chunk = stream.read(8192)
            if not chunk:
                return
            self._total += len(chunk)
            room = self._head_limit - len(self._head)
            if room > 0:
                self._head += chunk[:room]
                chunk = chunk[room:]
            if chunk and self._tail_limit:
                self._tail += chunk
                if len(self._tail) > self._tail_limit:
                    del self._tail[: len(self._tail) - self._tail_limit]

    def join(self) -> None:
        self._thread.join(timeout=5.0)

    @property
    def complete(self) -> bool:
        return not self._thread.is_alive() and self.error is None

    def value(self) -> str:
        if self._total <= self._maximum:
            value = bytes(self._head) + bytes(self._tail)
        else:
            marker = b"<TRUNCATED>"
            room = max(0, self._maximum - len(marker))
            head = bytes(self._head)[: room // 2]
            tail = bytes(self._tail)[len(self._tail) - (room - len(head)) :] if room else b""
            value = (head + marker + tail)[: self._maximum]
        return value.decode("utf-8", errors="replace")


@dataclass(frozen=True)
class _ProcessOutcome:
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    error: str | None = None
    canceled: bool = False


def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        if process.poll() is not None:
            # An exited root no longer identifies a Windows process tree safely.
            # Escaped descendants require stronger isolation; do not kill a reused PID.
            return
        try:
            # Kill the owned tree while its root PID still exists; a cooperative
            # parent can exit on CTRL_BREAK while leaving descendants behind.
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return

    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)

    if callable(killpg) and callable(getpgid):
        group_id = process.pid  # start_new_session creates this owned group.
        try:
            killpg(group_id, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            try:
                process.terminate()
            except OSError:
                pass
        try:
            process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        # The leader may exit before descendants that ignore SIGTERM. Keep the
        # captured group ID and reap the entire group regardless of leader status.
        try:
            killpg(group_id, sigkill)
        except (OSError, ProcessLookupError):
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
    else:
        try:
            process.terminate()
            process.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()


def _run_argv(
    argv: tuple[str, ...],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: float | None,
    maximum_output_bytes: int,
    cpu_seconds: int | None,
    address_space_bytes: int | None,
    cancellation: threading.Event | None = None,
) -> _ProcessOutcome:
    if not argv or any(not isinstance(item, str) or not item for item in argv):
        return _ProcessOutcome(None, "", "", False, "command argv must contain non-empty strings")
    preexec, _ = _resource_preexec(
        cpu_seconds=cpu_seconds,
        address_space_bytes=address_space_bytes,
    )
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    try:
        executable = shutil.which(argv[0], path=environment.get("PATH")) or argv[0]
        resolved_argv = (executable, *argv[1:])
        process = subprocess.Popen(
            resolved_argv,
            cwd=str(cwd),
            env=dict(environment),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            start_new_session=os.name != "nt",
            creationflags=creationflags,
            preexec_fn=preexec,
        )
    except FileNotFoundError:
        return _ProcessOutcome(
            None, "", "", False, bounded_redact(f"{argv[0]} was not found on this computer.")
        )
    except (OSError, ValueError) as error:
        return _ProcessOutcome(None, "", "", False, bounded_redact(str(error)))

    if process.stdout is None or process.stderr is None:  # pragma: no cover - Popen contract guard
        process.kill()
        process.wait()
        return _ProcessOutcome(None, "", "", False, "process output pipes were unavailable")
    stdout = _OutputCollector(process.stdout, maximum_output_bytes)
    stderr = _OutputCollector(process.stderr, maximum_output_bytes)
    stdout.start()
    stderr.start()
    timed_out = False
    canceled = False
    try:
        deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
        while process.poll() is None:
            if cancellation is not None and cancellation.is_set():
                canceled = True
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                break
            try:
                process.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue
        if timed_out or canceled:
            _terminate_process_group(process)
    except KeyboardInterrupt:
        _terminate_process_group(process)
        if cancellation is None:
            raise
        cancellation.set()
        canceled = True
    except BaseException:
        _terminate_process_group(process)
        raise
    finally:
        stdout.join()
        stderr.join()
    incomplete = not stdout.complete or not stderr.complete
    if incomplete:
        # An exited leader can leave owned descendants holding its output pipes.
        # Do not report complete command evidence while capture is still active.
        _terminate_process_group(process)
        stdout.join()
        stderr.join()
    return _ProcessOutcome(
        process.returncode,
        stdout.value(),
        stderr.value(),
        timed_out,
        error="Output capture incomplete; a pipe failed or a descendant retained command pipes."
        if incomplete
        else None,
        canceled=canceled,
    )


def _safe_cwd(workspace: Path, command: CommandSpec) -> Path:
    relative_value = command.cwd or "."
    relative = PurePosixPath(relative_value)
    if (
        relative.is_absolute()
        or any(part in {"", ".."} for part in relative.parts)
        or relative.as_posix() != relative_value
    ):
        raise WorkspaceError(f"command cwd must be workspace-relative: {relative_value!r}")
    candidate = workspace.joinpath(*relative.parts)
    try:
        candidate.resolve(strict=True).relative_to(workspace.resolve(strict=True))
    except (OSError, RuntimeError, ValueError) as error:
        raise WorkspaceError(f"command cwd escapes workspace: {relative_value!r}") from error
    if not candidate.is_dir():
        raise WorkspaceError(f"command cwd is not a directory: {relative_value!r}")
    return candidate


def _phase_class(planned: PlannedCommand) -> VerificationClass:
    if planned.purpose.lower().find("test") >= 0:
        return VerificationClass.TEST
    if planned.purpose.lower().find("build") >= 0:
        return VerificationClass.BUILD
    return VerificationClass.COMMAND


def _executed_check_id(plan: VerificationPlan, planned: PlannedCommand) -> str | None:
    """Attribute only recognized profile test/build execution, never acquisition.

    RC-CMD-001 owns the runnable-command evidence. Executing a command cannot
    verify documentation parity, dependency locking, CI setup, or portability.
    """

    from .profiles import get_profile

    spec = get_profile(plan.profile)
    return spec.check_id(plan, planned) if spec is not None else None


@dataclass(frozen=True)
class ExecutionResult:
    """Complete result of one plan execution or policy decision."""

    status: VerificationStatus
    profile: str
    run: VerificationRun
    evidence: tuple[Evidence, ...]
    environment: EnvironmentFingerprint
    limitations: tuple[str, ...] = ()
    variation: Mapping[str, str] = field(default_factory=dict)

    @property
    def commands(self) -> tuple[CommandExecution, ...]:
        return self.run.commands


class SubprocessExecutor:
    """Execute plans with an explicit approval and backend policy gate."""

    def __init__(
        self,
        *,
        backend: str = "host",
        allow_host_exec: bool = False,
        docker_executable: str | None = None,
        docker_image: str | None = None,
        docker_cpus: str = DEFAULT_DOCKER_CPUS,
        docker_memory: str = DEFAULT_DOCKER_MEMORY,
        docker_pids_limit: str = DEFAULT_DOCKER_PIDS_LIMIT,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        default_timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        cpu_seconds: int | None = DEFAULT_HOST_CPU_SECONDS,
        address_space_bytes: int | None = None,
        environment_allowlist: frozenset[str] = DEFAULT_ENV_ALLOWLIST,
        event_sink: EventSink | None = None,
        cancellation: threading.Event | None = None,
        launch_environment: Mapping[str, str] | None = None,
        docker_evidence: Mapping[str, str] | None = None,
        variation: RunVariation | None = None,
    ) -> None:
        if backend not in {"host", "docker"}:
            raise ValueError("backend must be 'host' or 'docker'")
        if max_output_bytes < 0:
            raise ValueError("max_output_bytes must be non-negative")
        self.backend = backend
        self.allow_host_exec = allow_host_exec
        self.docker_executable = docker_executable or container_engine() or "docker"
        self.docker_image = docker_image
        self.docker_evidence = docker_evidence
        if variation is not None and variation.factors and backend != "docker":
            raise ValueError("environment variation requires the docker backend")
        self.variation = variation
        self.docker_cpus = docker_cpus
        self.docker_memory = docker_memory
        self.docker_pids_limit = docker_pids_limit
        self.max_output_bytes = max_output_bytes
        self.default_timeout_seconds = default_timeout_seconds
        self.cpu_seconds = cpu_seconds
        self.address_space_bytes = address_space_bytes
        self.environment_allowlist = environment_allowlist
        self.event_sink = event_sink
        self.cancellation = cancellation or threading.Event()
        self.launch_environment = sanitize_environment(
            source=launch_environment, allowlist=environment_allowlist
        )

    @property
    def mount(self) -> str:
        return self.variation.workspace_mount if self.variation else BASE_MOUNT

    @property
    def docker_available(self) -> bool:
        return shutil.which(self.docker_executable) is not None

    def _engine_process_environment(self) -> dict[str, str]:
        """What the engine's own process sees; the container gets only ``--env`` values."""

        return {**self.launch_environment, **engine_environment(self.docker_executable)}

    def _startup_failed(self, outcome: _ProcessOutcome) -> bool:
        if self.backend != "docker":
            return False
        if is_podman(self.docker_executable):
            return _is_podman_startup_error(outcome.stderr, outcome.exit_code)
        return _is_docker_startup_error(outcome.stderr, outcome.exit_code)

    def _environment(self, command: CommandSpec) -> tuple[dict[str, str], tuple[str, ...]]:
        explicit = dict(command.env)
        environment = sanitize_environment(
            source=self.launch_environment,
            overrides=explicit,
            allowlist=self.environment_allowlist,
        )
        omitted = _omitted_environment_names(
            {**dict(os.environ), **explicit},
            allowlist=self.environment_allowlist,
        )
        limitations: tuple[str, ...] = ()
        if omitted:
            limitations = (
                f"{len(omitted)} environment variable(s) outside the allowlist were omitted "
                "(names withheld).",
            )
        return environment, limitations

    def _docker_argv(
        self,
        planned: PlannedCommand,
        *,
        workspace: Path,
        environment: Mapping[str, str],
        image: str,
        cidfile: Path | None = None,
        memory: str | None = None,
        mount: str = BASE_MOUNT,
    ) -> tuple[str, ...]:
        network = "bridge" if planned.network_required else "none"
        env_args: list[str] = []
        user = container_user(self.docker_executable)
        if user is not None and "HOME" not in environment:
            # The image does not know this user, and tools keep their caches at home.
            from .profiles._helpers import RELATIVE_CACHE_DIR

            env_args.extend(("--env", f"HOME={mount}/{RELATIVE_CACHE_DIR}/home"))
        for name in sorted(environment):
            env_args.extend(("--env", f"{name}={environment[name]}"))
        return (
            self.docker_executable,
            "run",
            "--rm",
            "--pull=never",
            *(("--cidfile", str(cidfile)) if cidfile is not None else ()),
            "--network",
            network,
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            *(("--user", user) if user is not None else ()),
            # SELinux systems otherwise hide the workspace from the container.
            *(("--security-opt=label=disable",) if is_podman(self.docker_executable) else ()),
            *(
                ("--hostname", self.variation.hostname)
                if self.variation and self.variation.hostname
                else ()
            ),
            "--cpus",
            (self.variation.cpus if self.variation and self.variation.cpus else self.docker_cpus),
            "--memory",
            memory or self.docker_memory,
            "--pids-limit",
            self.docker_pids_limit,
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--mount",
            f"type=bind,{_mount_field('src=' + str(workspace))},dst={mount}",
            "--workdir",
            mount
            + ("/" + (planned.command.cwd or "") if planned.command.cwd not in {None, "."} else ""),
            *env_args,
            engine_image(self.docker_executable, image),
            *planned.argv,
        )

    def _stop_container(self, cidfile: Path) -> str | None:
        """Remove only the container ID recorded by this owned invocation."""
        try:
            container_id = cidfile.read_text(encoding="ascii").strip()
            if not re.fullmatch(r"[a-f0-9]{12,64}", container_id):
                return "Owned container cleanup: invalid container ID; no removal attempted."
            completed = subprocess.run(
                [self.docker_executable, "rm", "--force", container_id],
                env=self._engine_process_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            if completed.returncode != 0:
                # --rm may already have removed it; confirm absence rather than guessing.
                inspected = subprocess.run(
                    [
                        self.docker_executable,
                        "container",
                        "ls",
                        "--all",
                        "--quiet",
                        "--no-trunc",
                        "--filter",
                        f"id={container_id}",
                    ],
                    env=self._engine_process_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
                if inspected.returncode != 0:
                    return "Owned container cleanup could not be confirmed: Docker query failed."
                if inspected.stdout.strip():
                    return "Owned container cleanup failed; the recorded container still exists."
        except FileNotFoundError:
            if cidfile.exists():
                return "Owned container cleanup failed: Docker executable unavailable."
        except (OSError, subprocess.TimeoutExpired, UnicodeError) as error:
            return "Owned container cleanup could not be confirmed: " + bounded_redact(str(error))
        return None

    def _control_result(
        self,
        plan: VerificationPlan,
        status: VerificationStatus,
        message: str,
        *,
        environment: EnvironmentFingerprint,
        run_id: str,
        limitations: tuple[str, ...] = (),
    ) -> ExecutionResult:
        observed = _now()
        run = VerificationRun(
            run_id=run_id,
            verification_class=VerificationClass.COMMAND,
            state=ResultState.NOT_VERIFIED,
            environment=environment,
            started_at=observed,
            finished_at=observed,
            error=message,
        )
        return ExecutionResult(status, plan.profile, run, (), environment, limitations)

    def execute(
        self,
        plan: VerificationPlan,
        *,
        approved: bool | None = None,
        run_id: str | None = None,
        workspace_source: Path | None = None,
        workspace_observer: Callable[[Path], None] | None = None,
    ) -> ExecutionResult:
        """Execute a plan only when approval and backend policy both permit it."""

        if approved is not None and not isinstance(approved, bool):
            raise TypeError("approved must be an explicit boolean")
        effective_run_id = run_id or f"{plan.profile}-run"
        safe_environment = self.launch_environment
        environment = _environment_fingerprint(
            _container_environment(safe_environment, profile=plan.profile)
            if self.backend == "docker"
            else safe_environment,
            self.backend,
        )
        # Include all effective command overrides in the run's input identity.
        command_inputs = [self._environment(item.command)[0] for item in plan.commands]
        if self.backend == "docker":
            command_inputs = [
                _container_environment(item, profile=plan.profile) for item in command_inputs
            ]
        environment = replace(
            environment,
            environment_digest=hashlib.sha256(
                json.dumps(
                    {"launch": environment.environment_digest, "commands": command_inputs},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest(),
        )
        environment = replace(
            environment,
            tool_versions={
                **environment.tool_versions,
                "image_reference": self.docker_image or docker_image_for_plan(plan)
                if self.backend == "docker"
                else "not_applicable",
                "executor_settings_digest": hashlib.sha256(
                    json.dumps(
                        {
                            "docker_executable": self.docker_executable
                            if self.backend == "docker"
                            else None,
                            "docker_cpus": self.docker_cpus,
                            "docker_memory": docker_memory_for_plan(plan, self.docker_memory),
                            "docker_pids_limit": self.docker_pids_limit,
                            "max_output_bytes": self.max_output_bytes,
                            "default_timeout_seconds": self.default_timeout_seconds,
                            "cpu_seconds": self.cpu_seconds,
                            "address_space_bytes": self.address_space_bytes,
                            "environment_allowlist": sorted(self.environment_allowlist),
                        },
                        sort_keys=True,
                    ).encode()
                ).hexdigest(),
            },
        )
        if self.backend == "docker" and self.docker_evidence is not None:
            environment = replace(
                environment,
                os_name=self.docker_evidence["os"],
                architecture=self.docker_evidence["architecture"],
                tool_versions={
                    **environment.tool_versions,
                    "image_id": self.docker_evidence["id"],
                    "measurement_scope": "installed image identity and launch inputs",
                },
            )
        if approved is not True:
            return self._control_result(
                plan,
                VerificationStatus.DENIED,
                "Explicit approval boolean was not granted; no command was executed.",
                environment=environment,
                run_id=effective_run_id,
            )
        if self.backend == "host" and not self.allow_host_exec:
            return self._control_result(
                plan,
                VerificationStatus.BLOCKED,
                "Host execution requires allow_host_exec=True.",
                environment=environment,
                run_id=effective_run_id,
                limitations=(
                    "Host execution was blocked because the explicit allow_host_exec policy "
                    "was absent.",
                ),
            )
        if self.backend == "docker" and not self.docker_available:
            return self._control_result(
                plan,
                VerificationStatus.BLOCKED,
                "No container engine was found. Install Docker or Podman, or use --local to "
                "run on this computer from an empty home folder.",
                environment=environment,
                run_id=effective_run_id,
                limitations=("Neither Docker nor Podman is available; nothing was executed.",),
            )

        limitations: set[str] = set(plan.limitations)
        if self.backend == "host":
            limitations.add(
                "Host execution is not a complete sandbox; repository commands may affect the host."
            )
            limitations.add(LOCAL_LIMITATION)
        else:
            limitations.add(
                "Child runtime and dependency resolution versions are not measured separately. "
                + (
                    "Installed image OS, architecture, and immutable ID were recorded."
                    if self.docker_evidence
                    else "Image OS, architecture and immutable ID were unavailable; "
                    "mutable tags remain outside proven equivalence."
                )
            )
            limitations.add(
                "Container execution is isolated from this computer, but sandbox completeness "
                "is not claimed."
            )
            from .profiles import get_profile

            profile_spec = get_profile(plan.profile)
            if profile_spec is not None and profile_spec.docker_limitations:
                limitations.update(profile_spec.docker_limitations)
            else:
                limitations.add(
                    "Host platform environment variables, including PATH, were not forwarded into "
                    "the container; image defaults are used."
                )
        _, resource_limitations = _resource_preexec(
            cpu_seconds=self.cpu_seconds,
            address_space_bytes=self.address_space_bytes,
        )
        limitations.update(resource_limitations)

        started = _now()
        command_executions: list[CommandExecution] = []
        evidence: list[Evidence] = []
        run_error: str | None = None
        overall_status = VerificationStatus.PASS
        cleanup_failures: list[str] = []
        home: LocalHome | None = None
        try:
            source = workspace_source or plan.repository
            from ..application.contracts import source_metadata_digest
            from ..fingerprint import fingerprint_repository

            source_identity = fingerprint_repository(source)
            source_metadata = source_metadata_digest(source)
            with (
                materialize_workspace(source) as workspace,
                local_home(plan.repository, safe_environment)
                if self.backend == "host"
                else nullcontext() as home,
            ):
                if (
                    fingerprint_repository(workspace) != source_identity
                    or source_metadata_digest(workspace) != source_metadata
                ):
                    raise WorkspaceError(
                        "Inputs changed while materializing the independent workspace."
                    )
                if self.variation is not None and self.variation.mtime is not None:
                    set_tree_mtime(workspace, self.variation.mtime)
                if home is not None and installs_with_pip(item.argv for item in plan.commands):
                    problem = home.use_virtualenv(safe_environment)
                    if problem is not None:
                        raise WorkspaceError(problem)
                emit(self.event_sink, "workspace", effective_run_id, "Independent workspace ready")
                for index, planned in enumerate(plan.commands):
                    if self.cancellation is not None and self.cancellation.is_set():
                        overall_status = VerificationStatus.CANCELED
                        break
                    command = planned.command
                    command_environment, env_limitations = self._environment(command)
                    limitations.update(env_limitations)
                    container_environment = (
                        _container_environment(
                            command_environment, profile=plan.profile, mount=self.mount
                        )
                        if self.backend == "docker"
                        else command_environment
                    )
                    if self.variation is not None and self.backend == "docker":
                        container_environment = {**container_environment, **self.variation.env}
                    safe_command = CommandSpec(
                        executable=command.executable,
                        args=command.args,
                        cwd=command.cwd,
                        env=evidence_environment(container_environment),
                        timeout_seconds=command.timeout_seconds,
                        description=command.description,
                    )
                    try:
                        cwd = _safe_cwd(workspace, command)
                        argv = planned.argv
                        cidfile = workspace.parent / f"{workspace.name}-command-{index}.cid"
                        if self.backend == "docker":
                            image = self.docker_image or docker_image_for_plan(plan)
                            argv = self._docker_argv(
                                planned,
                                workspace=workspace,
                                environment=container_environment,
                                image=image,
                                cidfile=cidfile,
                                memory=docker_memory_for_plan(plan, self.docker_memory),
                                mount=self.mount,
                            )
                            cwd = workspace
                        # Only the process sees these; evidence keeps the declared values.
                        if home is not None:
                            process_environment = {
                                **command_environment,
                                **home.environment,
                                **sanitize_environment(
                                    source={},
                                    overrides=command.env,
                                    allowlist=self.environment_allowlist,
                                    default_path=False,
                                ),
                            }
                        else:
                            process_environment = {
                                **command_environment,
                                **engine_environment(self.docker_executable),
                            }
                        timeout = command.timeout_seconds or self.default_timeout_seconds
                        if timeout <= 0:
                            raise ValueError("command timeout must be positive")
                        command_started = _now()
                        monotonic_started = time.monotonic()
                        emit(
                            self.event_sink,
                            "command_started",
                            effective_run_id,
                            planned.purpose,
                            planned.phase.value,
                        )
                        try:
                            process_outcome = _run_argv(
                                argv,
                                cwd=cwd,
                                environment=process_environment,
                                timeout_seconds=timeout,
                                maximum_output_bytes=self.max_output_bytes,
                                cpu_seconds=self.cpu_seconds,
                                address_space_bytes=self.address_space_bytes,
                                cancellation=self.cancellation,
                            )
                        finally:
                            if self.backend == "docker":
                                try:
                                    cleanup_error = self._stop_container(cidfile)
                                    if cleanup_error:
                                        cleanup_failures.append(cleanup_error)
                                except OSError as error:
                                    cleanup_failures.append(
                                        "Owned container cleanup failed: "
                                        + bounded_redact(str(error))
                                    )
                                try:
                                    cidfile.unlink(missing_ok=True)
                                except OSError as error:
                                    cleanup_failures.append(
                                        "Container ID file cleanup failed: "
                                        + bounded_redact(str(error))
                                    )
                        duration_ms = int((time.monotonic() - monotonic_started) * 1000)
                        finished = _now()
                        if process_outcome.canceled:
                            command_status = VerificationStatus.CANCELED
                            result_state = ResultState.NOT_VERIFIED
                        elif process_outcome.timed_out:
                            command_status = VerificationStatus.TIMEOUT
                            result_state = ResultState.NOT_VERIFIED
                        elif process_outcome.error is not None:
                            command_status = VerificationStatus.INFRA_ERROR
                            result_state = ResultState.NOT_VERIFIED
                        elif self._startup_failed(process_outcome):
                            command_status = VerificationStatus.INFRA_ERROR
                            result_state = ResultState.NOT_VERIFIED
                        elif process_outcome.exit_code == 0:
                            command_status = VerificationStatus.PASS
                            result_state = ResultState.VERIFIED_PASS
                        else:
                            command_status = (
                                VerificationStatus.ACQUISITION_FAILED
                                if planned.phase is PlanPhase.ACQUISITION
                                else VerificationStatus.FAIL
                            )
                            result_state = ResultState.VERIFIED_FAIL
                        safe_command_execution = CommandExecution(
                            command=safe_command,
                            result_state=result_state,
                            exit_code=process_outcome.exit_code,
                            stdout=bounded_redact(process_outcome.stdout),
                            stderr=bounded_redact(
                                process_outcome.stderr
                                + (f"\n{process_outcome.error}" if process_outcome.error else "")
                            ),
                            started_at=command_started,
                            finished_at=finished,
                            duration_ms=duration_ms,
                            timed_out=process_outcome.timed_out,
                        )
                    except KeyboardInterrupt:
                        self.cancellation.set()
                        command_status = VerificationStatus.CANCELED
                        safe_command_execution = CommandExecution(
                            command=safe_command,
                            result_state=ResultState.NOT_VERIFIED,
                            stderr="Interrupted; command completion was not observed.",
                            started_at=_now(),
                            finished_at=_now(),
                        )
                    except (OSError, ValueError, WorkspaceError) as error:
                        command_status = VerificationStatus.INFRA_ERROR
                        run_error = bounded_redact(
                            "; ".join((str(error), *getattr(error, "__notes__", ())))
                        )
                        safe_command_execution = CommandExecution(
                            command=safe_command,
                            result_state=ResultState.NOT_VERIFIED,
                            stderr=run_error,
                            started_at=_now(),
                            finished_at=_now(),
                        )

                    command_executions.append(safe_command_execution)
                    emit(
                        self.event_sink,
                        "command_finished",
                        effective_run_id,
                        f"{planned.purpose}: {command_status.value}",
                        planned.phase.value,
                    )
                    evidence_id = f"{effective_run_id}-command-{index + 1}"
                    evidence.append(
                        Evidence(
                            id=evidence_id,
                            check_id=_executed_check_id(plan, planned),
                            verification_class=_phase_class(planned),
                            summary=f"{planned.purpose}: {command_status.value}",
                            details={
                                "argv": list(planned.argv),
                                "phase": planned.phase.value,
                                "network_required": planned.network_required,
                                "status": command_status.value,
                            },
                            command=safe_command_execution,
                            observed_at=safe_command_execution.finished_at,
                        )
                    )
                    if command_status is not VerificationStatus.PASS:
                        overall_status = command_status
                        limitations.add(
                            "Verification stopped after "
                            f"{planned.purpose} returned {command_status.value}."
                        )
                        break
                if workspace_observer is not None:
                    try:
                        workspace_observer(workspace)
                    except (OSError, ValueError, WorkspaceError) as error:
                        if overall_status is VerificationStatus.PASS:
                            overall_status = VerificationStatus.INFRA_ERROR
                        run_error = bounded_redact("; ".join(filter(None, (run_error, str(error)))))
        except KeyboardInterrupt:
            self.cancellation.set()
            overall_status = VerificationStatus.CANCELED
            run_error = "Interrupted; partial evidence does not establish verification."
        except (OSError, RuntimeError, WorkspaceError) as error:
            if overall_status is VerificationStatus.PASS:
                overall_status = VerificationStatus.INFRA_ERROR
            run_error = bounded_redact(
                "; ".join(filter(None, (run_error, str(error), *getattr(error, "__notes__", ()))))
            )

        finished = _now()
        if home is not None:
            limitations.update(home.warnings)
        if cleanup_failures:
            limitations.update(cleanup_failures)
            run_error = bounded_redact("; ".join(filter(None, (run_error, *cleanup_failures))))
            if overall_status is VerificationStatus.PASS:
                overall_status = VerificationStatus.INFRA_ERROR
        if overall_status is VerificationStatus.PASS and not any(
            item.phase is PlanPhase.VERIFICATION for item in plan.commands
        ):
            overall_status = VerificationStatus.PREPARED
            limitations.add(
                "Environment prepared; no verification command was planned or executed."
            )
        if overall_status is VerificationStatus.PASS and not verification_completed(
            plan, tuple(command_executions)
        ):
            overall_status = VerificationStatus.INFRA_ERROR
            run_error = "Required verification command evidence is incomplete."
        if overall_status is VerificationStatus.CANCELED:
            limitations.add("Execution canceled; partial evidence does not establish verification.")
        if overall_status is VerificationStatus.PASS:
            run_state = ResultState.VERIFIED_PASS
        elif overall_status is VerificationStatus.FAIL:
            run_state = ResultState.VERIFIED_FAIL
        else:
            run_state = ResultState.NOT_VERIFIED
        run = VerificationRun(
            run_id=effective_run_id,
            verification_class=VerificationClass.COMMAND,
            state=run_state,
            commands=tuple(command_executions),
            environment=environment,
            evidence_ids=tuple(item.id for item in evidence),
            started_at=started,
            finished_at=finished,
            error=run_error,
        )
        emit(self.event_sink, "run_finished", effective_run_id, overall_status.value)
        return ExecutionResult(
            status=overall_status,
            profile=plan.profile,
            run=run,
            evidence=tuple(evidence),
            environment=environment,
            limitations=tuple(sorted(limitations)),
            variation=self.variation.describe() if self.variation else {},
        )


class HostSubprocessExecutor(SubprocessExecutor):
    """Convenience host backend that still requires approval at execution time."""

    def __init__(self, *, allow_host_exec: bool = False, **kwargs: object) -> None:
        super().__init__(backend="host", allow_host_exec=allow_host_exec, **kwargs)  # type: ignore[arg-type]


class DockerSubprocessExecutor(SubprocessExecutor):
    """Docker backend that reports unavailable instead of falling back to host."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(backend="docker", **kwargs)  # type: ignore[arg-type]


DockerExecutor = DockerSubprocessExecutor
VerificationExecutor = SubprocessExecutor


def execute_plan(
    plan: VerificationPlan,
    *,
    approved: bool | None = None,
    allow_host_exec: bool = False,
    backend: str = "host",
    run_id: str | None = None,
    workspace_source: Path | None = None,
    workspace_observer: Callable[[Path], None] | None = None,
    **executor_options: object,
) -> ExecutionResult:
    """Convenience function for one explicit verification execution."""

    executor = SubprocessExecutor(
        backend=backend,
        allow_host_exec=allow_host_exec,
        **executor_options,  # type: ignore[arg-type]
    )
    return executor.execute(
        plan,
        approved=approved,
        run_id=run_id,
        workspace_source=workspace_source,
        workspace_observer=workspace_observer,
    )


execute_verification = execute_plan


__all__ = [
    "DEFAULT_ENV_ALLOWLIST",
    "DEFAULT_DOCKER_CPUS",
    "DEFAULT_DOCKER_MEMORY",
    "DEFAULT_DOCKER_PIDS_LIMIT",
    "NODE_DOCKER_IMAGE",
    "PYTHON_DOCKER_IMAGE",
    "DEFAULT_HOST_CPU_SECONDS",
    "DEFAULT_MAX_OUTPUT_BYTES",
    "DEFAULT_TIMEOUT_SECONDS",
    "ExecutionResult",
    "ExecutionStatus",
    "DockerExecutor",
    "DockerSubprocessExecutor",
    "HostSubprocessExecutor",
    "SubprocessExecutor",
    "VerificationExecutor",
    "VerificationStatus",
    "execute_plan",
    "execute_verification",
    "sanitize_environment",
    "docker_image_for_plan",
    "docker_image_for_profile",
    "docker_memory_for_plan",
]
