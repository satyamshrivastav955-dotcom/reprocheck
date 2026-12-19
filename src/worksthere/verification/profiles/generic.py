"""Generic profiles for repositories no built-in profile fits.

``generic`` reads a ``worksthere.toml`` that the repository (or the person verifying
it) wrote.  ``make`` runs ``make`` in a toolchain image.  Neither is selected
implicitly, and both go through the same argv review and approval as every profile:
the declared commands are data in the plan, never an invitation to guess.

Example ``worksthere.toml``::

    [generic]
    image = "gcc:14"              # must already be installed locally; never pulled
    memory = "1g"                 # optional Docker memory limit
    artifacts = ["out/app"]       # workspace-relative files or directories to compare

    [[generic.commands]]
    argv = ["make", "all"]
    phase = "verification"        # or "acquisition"
    network = false               # acquisition defaults to true, verification to false
    purpose = "Build the project"
    timeout_seconds = 600
    env = { CC = "gcc" }
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ...models import Ecosystem
from ..planner import (
    AcquisitionPolicy,
    PlannedCommand,
    PlanPhase,
    ProfileError,
    VerificationPlan,
    _command,
)
from ._helpers import has_file, read_toml
from .base import PlanOptions, ProfileSpec, register

GENERIC_PROFILE = "generic"
MAKE_PROFILE = "make"
GENERIC_CONFIG = "worksthere.toml"
DEFAULT_GENERIC_IMAGE = "debian:bookworm-slim"
MAKE_IMAGE = "gcc:14-bookworm"
_MAX_COMMANDS = 16
_MAX_ARGS = 128
_IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,199}$")
_MEMORY = re.compile(r"^[1-9][0-9]{0,5}[mMgG]$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _string_list(value: object, what: str, *, maximum: int) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or len(value) > maximum
        or not all(isinstance(item, str) and item and "\x00" not in item for item in value)
    ):
        raise ProfileError(f"{GENERIC_CONFIG}: {what} must be a non-empty list of strings")
    return tuple(value)


def _generic_command(entry: Any, index: int, timeout: float | None) -> PlannedCommand:
    if not isinstance(entry, dict):
        raise ProfileError(f"{GENERIC_CONFIG}: generic.commands[{index}] must be a table")
    unknown = set(entry) - {"argv", "phase", "network", "purpose", "timeout_seconds", "env"}
    if unknown:
        raise ProfileError(
            f"{GENERIC_CONFIG}: generic.commands[{index}] has unknown keys: "
            + ", ".join(sorted(unknown))
        )
    argv = _string_list(entry.get("argv"), f"generic.commands[{index}].argv", maximum=_MAX_ARGS)
    phase_name = entry.get("phase", "verification")
    if phase_name not in {"acquisition", "verification"}:
        raise ProfileError(f"{GENERIC_CONFIG}: phase must be 'acquisition' or 'verification'")
    phase = PlanPhase(phase_name)
    network = entry.get("network", phase is PlanPhase.ACQUISITION)
    if not isinstance(network, bool):
        raise ProfileError(f"{GENERIC_CONFIG}: network must be true or false")
    purpose = entry.get("purpose", "Run " + " ".join(argv[:3]))
    if not isinstance(purpose, str) or not purpose or len(purpose) > 200:
        raise ProfileError(f"{GENERIC_CONFIG}: purpose must be a short string")
    limit = entry.get("timeout_seconds", timeout)
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 < limit <= 7200
    ):
        raise ProfileError(f"{GENERIC_CONFIG}: timeout_seconds must be between 1 and 7200")
    environment = entry.get("env", {})
    if not isinstance(environment, dict) or not all(
        isinstance(name, str) and _ENV_NAME.match(name) and isinstance(value, str)
        for name, value in environment.items()
    ):
        raise ProfileError(f"{GENERIC_CONFIG}: env must map variable names to strings")
    planned = _command(
        argv[0],
        argv[1:],
        phase=phase,
        network_required=network,
        purpose=purpose,
        timeout_seconds=float(limit) if limit is not None else None,
    )
    if environment:
        from dataclasses import replace

        planned = replace(planned, command=replace(planned.command, env=dict(environment)))
    return planned


def _load_config(root: Path) -> dict[str, Any]:
    document = read_toml(root, GENERIC_CONFIG)
    if document is None:
        raise ProfileError(
            f"generic requires a {GENERIC_CONFIG} declaring [[generic.commands]]; "
            "see docs/compare/profiles.md for the format"
        )
    section = document.get("generic")
    if not isinstance(section, dict):
        raise ProfileError(f"{GENERIC_CONFIG} must contain a [generic] table")
    unknown = set(section) - {"image", "memory", "artifacts", "commands"}
    if unknown:
        raise ProfileError(f"{GENERIC_CONFIG}: unknown generic keys: " + ", ".join(sorted(unknown)))
    return section


def _generic_plan(root: Path, options: PlanOptions) -> VerificationPlan:
    section = _load_config(root)
    entries = section.get("commands")
    if not isinstance(entries, list) or not entries or len(entries) > _MAX_COMMANDS:
        raise ProfileError(f"{GENERIC_CONFIG}: generic.commands must list 1-{_MAX_COMMANDS} tables")
    commands = [
        _generic_command(entry, index, options.timeout) for index, entry in enumerate(entries)
    ]
    if not any(item.phase is PlanPhase.VERIFICATION for item in commands):
        raise ProfileError(f"{GENERIC_CONFIG}: declare at least one verification command")
    seen_verification = False
    for item in commands:
        if item.phase is PlanPhase.VERIFICATION:
            seen_verification = True
        elif seen_verification:
            raise ProfileError(f"{GENERIC_CONFIG}: acquisition commands must precede verification")
    image = section.get("image", DEFAULT_GENERIC_IMAGE)
    if not isinstance(image, str) or not _IMAGE.match(image):
        raise ProfileError(f"{GENERIC_CONFIG}: image is not a valid image reference")
    memory = section.get("memory")
    if memory is not None and (not isinstance(memory, str) or not _MEMORY.match(memory)):
        raise ProfileError(f"{GENERIC_CONFIG}: memory must look like 512m or 2g")
    limitations = [
        f"Commands come from {GENERIC_CONFIG}, not from a built-in profile; WorksThere did not "
        "infer or check that they build the project.",
        "Argv arrays are executed without a shell, but a declared 'sh -c' is a shell by choice.",
    ]
    if any(item.network_required for item in commands if item.phase is PlanPhase.VERIFICATION):
        limitations.append("A verification command has the network enabled; it is not hermetic.")
    return VerificationPlan(
        repository=root,
        profile=GENERIC_PROFILE,
        ecosystem=Ecosystem.UNKNOWN,
        commands=tuple(commands),
        acquisition=AcquisitionPolicy(),
        limitations=tuple(limitations),
        image=image,
        docker_memory=memory,
    )


def _generic_artifacts(root: Path | None) -> tuple[str, ...]:
    if root is None:
        return ()
    try:
        section = _load_config(root)
    except ProfileError:
        return ()
    artifacts = section.get("artifacts", [])
    if isinstance(artifacts, list) and all(isinstance(item, str) for item in artifacts):
        return tuple(artifacts)
    return ()


register(
    ProfileSpec(
        name=GENERIC_PROFILE,
        ecosystem=Ecosystem.UNKNOWN,
        summary="commands, image and artifacts declared in worksthere.toml (explicit opt-in)",
        image=DEFAULT_GENERIC_IMAGE,
        plan=_generic_plan,
        default_artifacts=_generic_artifacts,
        nondeterminism_hints=(
            "any command that reads the clock, a random source, the network or directory order",
        ),
        root_markers=(GENERIC_CONFIG,),
    )
)


# --- make -----------------------------------------------------------------------------


def _make_plan(root: Path, options: PlanOptions) -> VerificationPlan:
    if not any(has_file(root, name) for name in ("Makefile", "makefile", "GNUmakefile")):
        raise ProfileError("make requires a Makefile, makefile or GNUmakefile")
    command = _command(
        "make",
        (),
        phase=PlanPhase.VERIFICATION,
        network_required=False,
        purpose="Run the default make target",
        timeout_seconds=options.timeout,
    )
    return VerificationPlan(
        repository=root,
        profile=MAKE_PROFILE,
        ecosystem=Ecosystem.UNKNOWN,
        commands=(command,),
        acquisition=AcquisitionPolicy(network_required=False, reason="No separate acquisition."),
        limitations=(
            "The default make target is run as written; nothing installs dependencies first, "
            "so the toolchain image must already contain everything the Makefile needs.",
            "No default artifacts are known for a Makefile; select outputs with --artifact.",
        ),
    )


register(
    ProfileSpec(
        name=MAKE_PROFILE,
        aliases=("makefile",),
        ecosystem=Ecosystem.UNKNOWN,
        summary="run the default make target in a gcc toolchain image (explicit opt-in)",
        image=MAKE_IMAGE,
        plan=_make_plan,
        nondeterminism_hints=(
            "__DATE__ and __TIME__ macros embed the build time",
            "wildcard expansion and parallel make make object order depend on the filesystem",
            "embedded absolute paths from __FILE__ and debug info",
        ),
        root_markers=("Makefile", "makefile", "GNUmakefile"),
    )
)
