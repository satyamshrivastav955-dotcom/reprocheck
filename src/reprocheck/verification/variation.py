"""Controlled environment variation between experiment runs.

Two identical clean runs catch values that change on their own (clocks, randomness).
They cannot catch output that depends on the environment: the time zone, the locale,
the build directory, the machine name, the CPU count or source file times.  A variation
changes exactly those inputs for the second run, so a difference can be attributed.

Variation is Docker-only: every factor is applied by the container launch, which is
what makes it a controlled input instead of an accident of the host.  Factors that
ReproCheck cannot vary (directory iteration order, kernel, hardware) are listed in
``NOT_VARIED`` and recorded in every receipt that uses variation.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Final, Mapping

FACTORS: Final[tuple[str, ...]] = ("tz", "locale", "hostname", "path", "cpus", "mtime")

NOT_VARIED: Final[tuple[str, ...]] = (
    "directory iteration order (bind mounts keep the host filesystem's order)",
    "kernel version and CPU model",
    "user ID and umask",
    "wall-clock time (runs differ only by when they happen to execute)",
)

# What the second run uses.  The first run keeps the container defaults, so a factor
# counts as varied only when it differs from those defaults.
_SECOND_RUN: Final[dict[str, str]] = {
    "tz": "Pacific/Kiritimati",
    "locale": "C.UTF-8",
    "hostname": "reprocheck-varied",
    "path": "/workspace-varied/build",
    "cpus": "2",
    "mtime": "1000000000",
}
_BASELINE_HOSTNAME: Final[str] = "reprocheck-baseline"
_BASELINE_MTIME: Final[int] = 1_700_000_000
_BASELINE: Final[dict[str, str]] = {
    "tz": "UTC (container default)",
    "locale": "container default",
    "hostname": _BASELINE_HOSTNAME,
    "path": "/workspace",
    "cpus": "1",
    "mtime": str(_BASELINE_MTIME),
}

BASE_MOUNT: Final[str] = "/workspace"


@dataclass(frozen=True)
class RunVariation:
    """Launch inputs that differ from the container defaults for one run."""

    factors: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    hostname: str | None = None
    workspace_mount: str = BASE_MOUNT
    cpus: str | None = None
    mtime: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "env", MappingProxyType(dict(self.env)))

    def describe(self) -> dict[str, str]:
        """Factor -> value actually used, for the receipt."""

        values = {
            "tz": self.env.get("TZ"),
            "locale": self.env.get("LC_ALL"),
            "hostname": self.hostname,
            "path": self.workspace_mount if "path" in self.factors else None,
            "cpus": self.cpus,
            "mtime": str(self.mtime) if self.mtime is not None else None,
        }
        return {name: value for name, value in values.items() if value is not None}


class VariationError(ValueError):
    """Raised for an unknown or unsupported variation request."""


def parse_factors(text: str) -> tuple[str, ...]:
    """Parse ``--vary`` ("all", "none" or a comma list) into ordered, unique factors."""

    value = text.strip().lower()
    if value in {"", "none"}:
        return ()
    if value == "all":
        return FACTORS
    requested = [part.strip() for part in value.split(",") if part.strip()]
    unknown = [part for part in requested if part not in FACTORS]
    if unknown:
        raise VariationError(
            f"unknown variation factor(s): {', '.join(unknown)}; choose from "
            f"{', '.join(FACTORS)}, all or none"
        )
    return tuple(name for name in FACTORS if name in requested)


def variation_for(factors: tuple[str, ...], baseline_cpus: str = "1") -> RunVariation:
    """The second-run variation that changes exactly ``factors``."""

    env: dict[str, str] = {}
    if "tz" in factors:
        env["TZ"] = _SECOND_RUN["tz"]
    if "locale" in factors:
        env["LC_ALL"] = _SECOND_RUN["locale"]
        env["LANG"] = _SECOND_RUN["locale"]
    return RunVariation(
        factors=tuple(name for name in FACTORS if name in factors),
        env=env,
        hostname=_SECOND_RUN["hostname"] if "hostname" in factors else None,
        workspace_mount=_SECOND_RUN["path"] if "path" in factors else BASE_MOUNT,
        cpus=_other_cpus(baseline_cpus) if "cpus" in factors else None,
        mtime=int(_SECOND_RUN["mtime"]) if "mtime" in factors else None,
    )


def _other_cpus(baseline: str) -> str:
    """A CPU count different from the baseline's, so the factor is really varied."""

    try:
        return "1" if float(baseline) > 1 else _SECOND_RUN["cpus"]
    except ValueError:
        return _SECOND_RUN["cpus"]


def baseline_for(factors: tuple[str, ...]) -> RunVariation | None:
    """The first run's launch under variation.

    By default a container's host name is its random ID and copied files carry the copy
    time, so any two runs differ in both.  When one of those is a varied factor the
    baseline pins a fixed value, so a difference means the factor mattered and not that
    the ID or the clock moved.
    """

    hostname = _BASELINE_HOSTNAME if "hostname" in factors else None
    mtime = _BASELINE_MTIME if "mtime" in factors else None
    if hostname is None and mtime is None:
        return None
    return RunVariation(hostname=hostname, mtime=mtime)


def single_factor(factor: str, factors: tuple[str, ...], baseline_cpus: str = "1") -> RunVariation:
    """Vary only ``factor``; every other factor stays at the baseline run's value."""

    varied = variation_for((factor,), baseline_cpus)
    baseline = baseline_for(factors)
    if baseline is None:
        return varied
    return replace(
        varied,
        hostname=varied.hostname or baseline.hostname,
        mtime=varied.mtime if varied.mtime is not None else baseline.mtime,
    )


def baseline_description(factors: tuple[str, ...]) -> dict[str, str]:
    return {name: _BASELINE[name] for name in FACTORS if name in factors}


def set_tree_mtime(root: Path, timestamp: int) -> int:
    """Set every file and directory modification time under ``root``; return the count."""

    count = 0
    for directory, directories, files in os.walk(root):
        for name in (*files, *directories):
            path = Path(directory) / name
            if path.is_symlink():
                continue
            os.utime(path, (timestamp, timestamp))
            count += 1
    os.utime(root, (timestamp, timestamp))
    return count


def relocate(value: str, mount: str) -> str:
    """Move a container path under ``/workspace`` to the run's mount point."""

    if mount == BASE_MOUNT:
        return value
    if value == BASE_MOUNT:
        return mount
    return value.replace(BASE_MOUNT + "/", mount + "/")


__all__ = [
    "BASE_MOUNT",
    "FACTORS",
    "NOT_VARIED",
    "RunVariation",
    "VariationError",
    "baseline_description",
    "baseline_for",
    "parse_factors",
    "relocate",
    "set_tree_mtime",
    "single_factor",
    "variation_for",
]
