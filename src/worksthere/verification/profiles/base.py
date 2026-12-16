"""The profile contract: how one ecosystem plans, runs and names its artifacts.

A profile is data plus three small callables.  The core (executor, experiment,
receipts, reporting) never branches on an ecosystem name; it asks the registry.
Adding an ecosystem means adding one module that builds a :class:`ProfileSpec`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Mapping

from ...models import Ecosystem

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids an import cycle
    from ..planner import PlannedCommand, VerificationPlan


@dataclass(frozen=True)
class PlanOptions:
    """Caller choices that every profile may honour."""

    include_tests: bool = True
    include_test: bool = True
    include_build: bool = True
    timeout: float | None = 600.0


PlanFunction = Callable[[Path, PlanOptions], "VerificationPlan"]
ArtifactFunction = Callable[[Path | None], tuple[str, ...]]
CheckIdFunction = Callable[["VerificationPlan", "PlannedCommand"], "str | None"]


def _no_artifacts(root: Path | None) -> tuple[str, ...]:
    return ()


def _no_check_id(plan: VerificationPlan, planned: PlannedCommand) -> str | None:
    return None


@dataclass(frozen=True)
class ProfileSpec:
    """Everything the core needs to know about one verification profile."""

    name: str
    ecosystem: Ecosystem
    summary: str
    image: str
    plan: PlanFunction
    aliases: tuple[str, ...] = ()
    # Lockfile-level evidence that makes this the unambiguous root profile.  ``None``
    # means the profile is never selected implicitly.
    auto_detect: Callable[[Path], bool] | None = None
    default_artifacts: ArtifactFunction = _no_artifacts
    # Container-only environment that keeps tool caches inside the per-run workspace,
    # because every Docker phase starts a fresh container.
    docker_env: Mapping[str, str] = field(default_factory=dict)
    docker_memory: str | None = None
    docker_limitations: tuple[str, ...] = ()
    check_id: CheckIdFunction = _no_check_id
    # Plain-language nondeterminism sources this ecosystem is known for.  They are
    # hints that explain a drift, never a claim that a source was observed.
    nondeterminism_hints: tuple[str, ...] = ()
    # Marker files that identify a project root, used for "choose a nested root" hints.
    root_markers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "docker_env", MappingProxyType(dict(self.docker_env)))


_REGISTRY: dict[str, ProfileSpec] = {}
_ALIASES: dict[str, str] = {}


def register(spec: ProfileSpec) -> ProfileSpec:
    """Register a profile; names and aliases must be unique."""

    for name in (spec.name, *spec.aliases):
        if name in _ALIASES:
            raise ValueError(f"profile name already registered: {name}")
    _REGISTRY[spec.name] = spec
    for name in (spec.name, *spec.aliases):
        _ALIASES[name] = spec.name
    return spec


def resolve_name(name: str | None) -> str | None:
    """Return the canonical profile name for a name or alias, else ``None``."""

    if name is None:
        return None
    return _ALIASES.get(name.lower())


def get_profile(name: str | None) -> ProfileSpec | None:
    canonical = resolve_name(name)
    return _REGISTRY.get(canonical) if canonical is not None else None


def all_profiles() -> tuple[ProfileSpec, ...]:
    return tuple(_REGISTRY.values())


__all__ = [
    "PlanOptions",
    "ProfileSpec",
    "all_profiles",
    "get_profile",
    "register",
    "resolve_name",
]
