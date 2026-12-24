"""An execution plan frozen against one captured source tree."""

from __future__ import annotations

import os
import shutil
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Iterator, Mapping

from ..fingerprint import fingerprint_repository
from ..models import ContentFingerprint, JSONValue, dumps_json
from ..source import files_left_out, select_source
from ..verification.planner import ProfileError, VerificationPlan, plan_verification
from ..verification.workspace import materialize_workspace

_INCLUDE_TESTS: ContextVar[bool] = ContextVar("worksthere_include_tests", default=True)


_VARIATION: ContextVar[tuple[tuple[str, ...], bool]] = ContextVar(
    "worksthere_variation", default=((), False)
)


def set_variation(factors: tuple[str, ...], attribute: bool) -> None:
    """Choose environment variation for the second run (--vary) and attribution runs."""

    _VARIATION.set((factors, attribute and bool(factors)))


def current_variation() -> tuple[tuple[str, ...], bool]:
    return _VARIATION.get()


_RESOURCES: ContextVar[tuple[str | None, str | None]] = ContextVar(
    "worksthere_resources", default=(None, None)
)


def set_resources(cpus: str | None, memory: str | None) -> None:
    """Override the Docker CPU and memory limits (--docker-cpus / --docker-memory)."""

    _RESOURCES.set((cpus, memory))


def current_resources() -> tuple[str | None, str | None]:
    return _RESOURCES.get()


_TIMEOUT: ContextVar[float | None] = ContextVar("worksthere_timeout", default=None)


def set_timeout(seconds: float | None) -> None:
    """Per-command timeout for frozen plans (--timeout); None keeps the 600 s default."""

    _TIMEOUT.set(seconds)


def set_include_tests(value: bool) -> None:
    """Choose whether frozen plans include the project's own test suite (--skip-tests)."""

    _INCLUDE_TESTS.set(value)


def plan_payload(plan: VerificationPlan) -> dict[str, JSONValue]:
    from ..verification.executor import sanitize_environment

    return {
        "profile": plan.profile,
        "ecosystem": plan.ecosystem.value,
        "commands": [
            {
                "argv": list(item.argv),
                "cwd": item.command.cwd or ".",
                "environment_override_digest": sha256(
                    dumps_json(dict(item.command.env)).encode()
                ).hexdigest(),
                "environment_override_names": [str(name) for name in sorted(item.command.env)],
                "effective_override_names": [
                    str(name)
                    for name in sorted(sanitize_environment(source={}, overrides=item.command.env))
                ],
                "timeout_seconds": item.command.timeout_seconds,
                "phase": item.phase.value,
                "network_required": item.network_required,
                "purpose": item.purpose,
            }
            for item in plan.commands
        ],
        "limitations": list(plan.limitations),
        "image": plan.image,
        "docker_memory": plan.docker_memory,
    }


def plan_digest(plan: VerificationPlan) -> str:
    return sha256(dumps_json(plan_payload(plan)).encode("utf-8")).hexdigest()


def source_metadata_digest(repository: Path) -> str:
    """Bind selected permissions as well as the existing path/byte identity."""
    payload: dict[str, JSONValue] = {}
    for item in select_source(repository.resolve(strict=True)).copied:
        if item.link_target is not None:
            payload[item.path] = "symlink:" + item.link_target
            continue
        path = repository.joinpath(*item.path.split("/"))
        payload[item.path] = stat.S_IMODE(path.lstat().st_mode)
    return sha256(dumps_json(payload).encode()).hexdigest()


def launch_environment_for(
    repository: Path, backend: str, source: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The variables a run starts from; local runs lose the project's own tools."""
    from ..verification.engine import clean_path
    from ..verification.executor import sanitize_environment

    environment = sanitize_environment(source=source)
    if backend == "host":
        environment["PATH"] = clean_path(environment["PATH"], repository)
    return environment


def execution_contract(
    frozen: FrozenPlan,
    *,
    backend: str,
    mode: str,
    artifacts: tuple[str, ...] = (),
    launch_environment: Mapping[str, str] | None = None,
) -> dict[str, JSONValue]:
    """Record the reviewed source, commands, selections, and executor defaults."""
    from ..verification.executor import (
        DEFAULT_DOCKER_CPUS,
        DEFAULT_DOCKER_MEMORY,
        DEFAULT_DOCKER_PIDS_LIMIT,
        DEFAULT_HOST_CPU_SECONDS,
        DEFAULT_MAX_OUTPUT_BYTES,
        DEFAULT_TIMEOUT_SECONDS,
        docker_image_for_plan,
        docker_memory_for_plan,
    )

    environment = launch_environment_for(frozen.repository, backend, launch_environment)
    from ..verification.docker_identity import inspect_image
    from ..verification.engine import container_engine

    image_evidence = (
        inspect_image(docker_image_for_plan(frozen.plan)) if backend == "docker" else None
    )
    payload: dict[str, JSONValue] = {
        "schema_version": "execution-contract-v2",
        "repository_location_digest": sha256(
            str(frozen.repository.absolute()).casefold().encode()
        ).hexdigest()
        if os.name == "nt"
        else sha256(str(frozen.repository.absolute()).encode()).hexdigest(),
        "source": frozen.source.to_dict(),
        "source_metadata_digest": frozen.metadata_digest,
        "source_mode": frozen.source_mode,
        "plan": plan_payload(frozen.plan),
        "executor_policy": "workbench-v2",
        "backend": backend,
        "container_engine": container_engine() if backend == "docker" else None,
        "mode": mode,
        "runs": 2 if mode == "experiment" else 1,
        "artifacts": list(artifacts),
        "image_reference": docker_image_for_plan(frozen.plan) if backend == "docker" else None,
        "image_digest_resolved": image_evidence is not None,
        "image_evidence": image_evidence,
        "artifact_policy": "artifacts-v2" if mode == "experiment" else None,
        "variation": list(current_variation()[0]) if mode == "experiment" else [],
        "attribute": current_variation()[1] if mode == "experiment" else False,
        "docker_pull_policy": "never; install image explicitly before review",
        "environment_policy": "allowlisted host values; an empty temporary home"
        if backend == "host"
        else "allowlisted host values; Docker removes host platform paths",
        "launch_environment_digest": sha256(dumps_json(environment).encode()).hexdigest(),
        "host_executable_inputs": executable_inputs(frozen.plan, environment)
        if backend == "host"
        else None,
        "default_timeout_seconds": int(DEFAULT_TIMEOUT_SECONDS),
        "maximum_output_bytes_per_stream": DEFAULT_MAX_OUTPUT_BYTES,
        "docker_limits": {
            "cpus": current_resources()[0] or DEFAULT_DOCKER_CPUS,
            "memory": docker_memory_for_plan(
                frozen.plan, current_resources()[1] or DEFAULT_DOCKER_MEMORY
            ),
            "pids": DEFAULT_DOCKER_PIDS_LIMIT,
        }
        if backend == "docker"
        else None,
        "host_limits": {"cpu_seconds": DEFAULT_HOST_CPU_SECONDS, "address_space_bytes": None}
        if backend == "host"
        else None,
    }
    payload["digest"] = sha256(dumps_json(payload).encode()).hexdigest()
    return payload


def executable_inputs(
    plan: VerificationPlan, environment: Mapping[str, str]
) -> dict[str, JSONValue]:
    """Bind bounded executable bytes without exporting absolute host paths.

    Helpers, shared libraries and interpreter modules remain outside this measured
    identity; host execution is not hermetic.
    """
    inputs: dict[str, JSONValue] = {}
    for item in plan.commands:
        name = item.command.executable
        resolved = shutil.which(name, path=environment.get("PATH"))
        if resolved is None:
            inputs[name] = {"available": False}
            continue
        path = Path(resolved)
        try:
            if path.stat().st_size > 32 * 1024 * 1024:
                digest = None
            else:
                with path.open("rb") as stream:
                    data = stream.read(32 * 1024 * 1024 + 1)
                digest = sha256(data).hexdigest() if len(data) <= 32 * 1024 * 1024 else None
            inputs[name] = {
                "available": True,
                "location_digest": sha256(str(path.absolute()).encode()).hexdigest(),
                "sha256": digest,
                "scope": "launcher bytes only; helpers and libraries unmeasured",
            }
        except OSError:
            inputs[name] = {"available": True, "sha256": None, "scope": "unreadable launcher"}
    return inputs


@dataclass(frozen=True)
class FrozenPlan:
    repository: Path
    workspace: Path
    source: ContentFingerprint
    plan: VerificationPlan
    digest: str
    metadata_digest: str
    # How the files were chosen: "git", "folder" or "snapshot".
    source_mode: str = "folder"
    # Present in the project folder but unknown to git, so nobody else has them.
    left_out: tuple[str, ...] = ()

    def validate(self) -> None:
        if fingerprint_repository(self.repository) != self.source:
            raise ValueError("Source changed after plan review; create and review a fresh plan.")
        if fingerprint_repository(self.workspace) != self.source:
            raise ValueError("Captured source changed after plan review.")
        if (
            source_metadata_digest(self.repository) != self.metadata_digest
            or source_metadata_digest(self.workspace) != self.metadata_digest
        ):
            raise ValueError("Source permissions changed after review; review a fresh plan.")
        if plan_digest(self.plan) != self.digest:
            raise ValueError("Commands changed after plan review; review a fresh plan.")


def _uncommitted_manifests(left_out: tuple[str, ...]) -> list[str]:
    """Root manifests and lockfiles that exist here but that nobody else receives."""

    from ..verification.profiles import all_profiles
    from ..verification.profiles.generic import GENERIC_CONFIG

    known = {marker for spec in all_profiles() for marker in spec.root_markers}
    known |= {GENERIC_CONFIG, "Cargo.lock", "package-lock.json", "pnpm-lock.yaml"}
    known |= {"uv.lock", "yarn.lock"}
    return [name for name in left_out if name in known]


@contextmanager
def freeze_plan(repository: Path, profile: str | None = None) -> Iterator[FrozenPlan]:
    root = repository.expanduser().resolve(strict=True)
    source = fingerprint_repository(root)
    metadata = source_metadata_digest(root)
    selection = select_source(root)
    left_out = files_left_out(root) if selection.mode == "git" else ()
    with materialize_workspace(root) as snapshot:
        if fingerprint_repository(snapshot) != source:
            raise ValueError("Source changed while capturing the experiment snapshot.")
        if source_metadata_digest(snapshot) != metadata:
            raise ValueError("Source permissions changed while capturing the snapshot.")
        include = _INCLUDE_TESTS.get()
        timeout = _TIMEOUT.get()
        try:
            plan = plan_verification(
                snapshot,
                profile=profile,
                include_tests=include,
                include_test=include,
                timeout_seconds=timeout if timeout is not None else 600.0,
            )
        except ProfileError as error:
            manifests = _uncommitted_manifests(left_out)
            if not manifests:
                raise
            raise ProfileError(
                f"{error}; not in git, so not considered: " + ", ".join(manifests)
            ) from error
        plan = replace(
            plan,
            limitations=plan.limitations + selection.notes(),
            commands=tuple(
                replace(
                    item,
                    command=replace(item.command, env=MappingProxyType(dict(item.command.env))),
                )
                for item in plan.commands
            ),
        )
        yield FrozenPlan(
            root,
            snapshot,
            source,
            plan,
            plan_digest(plan),
            metadata,
            source_mode=selection.mode,
            left_out=left_out,
        )
