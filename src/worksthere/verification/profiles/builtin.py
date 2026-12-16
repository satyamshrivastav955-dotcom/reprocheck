"""Python and Node profiles.

Their planning logic predates the registry and still lives in ``planner``; these
specs adapt it to the profile contract without changing a planned command.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

from ...discovery import discover_repository
from ...models import Ecosystem
from ..planner import (
    NODE_NPM_PROFILE,
    PYTHON_BUILD_PROFILE,
    PYTHON_PIP_PROFILE,
    PYTHON_UV_PROFILE,
    PlannedCommand,
    PlanPhase,
    VerificationPlan,
    _node_plan,
    _python_build_plan,
    _python_plan,
)
from ._helpers import CACHE_DIR, has_file, read_text
from .base import PlanOptions, ProfileSpec, register

PYTHON_IMAGE = "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"
NODE_IMAGE = "node:22-slim"


def _python_uv(root: Path, options: PlanOptions) -> VerificationPlan:
    return _python_plan(
        root, PYTHON_UV_PROFILE, include_tests=options.include_tests, timeout=options.timeout
    )


def _python_pip(root: Path, options: PlanOptions) -> VerificationPlan:
    return _python_plan(
        root, PYTHON_PIP_PROFILE, include_tests=options.include_tests, timeout=options.timeout
    )


def _python_build(root: Path, options: PlanOptions) -> VerificationPlan:
    return _python_build_plan(root, timeout=options.timeout)


def _python_check_id(plan: VerificationPlan, planned: PlannedCommand) -> str | None:
    """Attribute only recognized test execution, never acquisition."""

    if planned.phase is not PlanPhase.VERIFICATION:
        return None
    argv = planned.argv
    if plan.profile == PYTHON_UV_PROFILE and argv[:2] == ("uv", "run"):
        argv = argv[2:]
        if argv[:1] == ("--no-sync",):
            argv = argv[1:]
        if argv[:1] == ("--python",):
            argv = argv[2:]
    elif plan.profile != PYTHON_PIP_PROFILE:
        return None
    if argv[:3] in {("python", "-m", "pytest"), ("python", "-m", "unittest")}:
        return "RC-CMD-001"
    return None


_PYTHON_HINTS = (
    "wheel and sdist entries carry file timestamps unless SOURCE_DATE_EPOCH is set",
    "byte-compiled files embed source mtimes unless hash-based pycs are requested",
    "set and dict iteration order depends on PYTHONHASHSEED for str keys",
    "build requirements are resolved at build time when they are not pinned",
)

register(
    ProfileSpec(
        name=PYTHON_UV_PROFILE,
        aliases=("python",),
        ecosystem=Ecosystem.PYTHON,
        summary="uv-locked Python project: uv sync --locked, then pytest",
        image=PYTHON_IMAGE,
        plan=_python_uv,
        auto_detect=lambda root: has_file(root, "uv.lock") and has_file(root, "pyproject.toml"),
        check_id=_python_check_id,
        nondeterminism_hints=_PYTHON_HINTS,
        root_markers=("pyproject.toml", "setup.py"),
    )
)

register(
    ProfileSpec(
        name=PYTHON_PIP_PROFILE,
        aliases=("python-pip",),
        ecosystem=Ecosystem.PYTHON,
        summary="editable pip install of declared test dependencies, then pytest/unittest",
        image=PYTHON_IMAGE,
        plan=_python_pip,
        docker_env={
            "PYTHONUSERBASE": "/workspace/.worksthere-python",
            "PIP_USER": "1",
            "PATH": "/workspace/.worksthere-python/bin:/usr/local/bin:/usr/local/sbin:"
            "/usr/sbin:/usr/bin:/sbin:/bin",
        },
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into "
            "the container; python-pip-editable uses a profile-controlled workspace Python "
            "user-base and PATH. Persistence depends on image Python user-site support.",
        ),
        check_id=_python_check_id,
        nondeterminism_hints=_PYTHON_HINTS,
    )
)

register(
    ProfileSpec(
        name=PYTHON_BUILD_PROFILE,
        ecosystem=Ecosystem.PYTHON,
        summary="uv build of the sdist and wheel into dist/",
        image=PYTHON_IMAGE,
        plan=_python_build,
        default_artifacts=lambda root: ("dist",),
        nondeterminism_hints=_PYTHON_HINTS,
    )
)


# --- Node -----------------------------------------------------------------------------


def _node_artifacts(root: Path | None) -> tuple[str, ...]:
    """Output directories named by package.json entry points, if not committed source."""

    fallback = ("dist",)
    if root is None:
        return fallback
    try:
        text = read_text(root, "package.json")
        data = json.loads(text) if text else {}
    except Exception:  # noqa: BLE001 - static metadata is best effort
        return fallback
    if not isinstance(data, dict):
        return fallback

    values: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, str):
            values.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    for key in ("main", "module", "types", "typings", "bin", "exports", "browser"):
        collect(data.get(key))
    committed = {PurePosixPath(item.path).parts[0] for item in discover_repository(root).files}
    candidates: list[str] = []
    for value in values:
        parts = PurePosixPath(value.replace("\\", "/")).parts
        parts = tuple(part for part in parts if part not in {".", ""})
        if len(parts) < 2 or parts[0] in {"..", "/"} or "*" in parts[0]:
            continue
        if parts[0] in committed or parts[0] == "node_modules" or parts[0] in candidates:
            continue
        candidates.append(parts[0])
    return tuple(candidates[:3]) or fallback


def _node_check_id(plan: VerificationPlan, planned: PlannedCommand) -> str | None:
    if planned.phase is not PlanPhase.VERIFICATION:
        return None
    argv = planned.argv
    if argv[:1] == ("corepack",):
        argv = argv[1:]
    if argv[:1] in {("npm",), ("pnpm",), ("yarn",)} and argv[1:] in {("test",), ("run", "build")}:
        return "RC-CMD-001"
    return None


_NODE_HINTS = (
    "bundlers may embed absolute paths, build timestamps or non-sorted module ids",
    "postinstall and prepare scripts can fetch or generate files at install time",
    "source maps can embed absolute paths of the build directory",
)
_COREPACK_ENV = {
    "COREPACK_HOME": CACHE_DIR + "/corepack",
    "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0",
    "npm_config_update_notifier": "false",
}


def _npm(root: Path, options: PlanOptions) -> VerificationPlan:
    return _node_plan(
        root,
        include_build=options.include_build,
        include_test=options.include_test,
        timeout=options.timeout,
        manager_name="npm",
    )


def _pnpm(root: Path, options: PlanOptions) -> VerificationPlan:
    return _node_plan(
        root,
        include_build=options.include_build,
        include_test=options.include_test,
        timeout=options.timeout,
        manager_name="pnpm",
    )


def _yarn(root: Path, options: PlanOptions) -> VerificationPlan:
    return _node_plan(
        root,
        include_build=options.include_build,
        include_test=options.include_test,
        timeout=options.timeout,
        manager_name="yarn",
    )


_NODE_MARKERS = ("package.json",)

register(
    ProfileSpec(
        name=NODE_NPM_PROFILE,
        aliases=("node", "npm"),
        ecosystem=Ecosystem.NODE,
        summary="npm ci with a package-lock.json, then the test and build scripts",
        image=NODE_IMAGE,
        plan=_npm,
        auto_detect=lambda root: (
            has_file(root, "package-lock.json") and has_file(root, "package.json")
        ),
        default_artifacts=_node_artifacts,
        check_id=_node_check_id,
        nondeterminism_hints=_NODE_HINTS,
        root_markers=_NODE_MARKERS,
    )
)

register(
    ProfileSpec(
        name="node-pnpm",
        aliases=("pnpm",),
        ecosystem=Ecosystem.NODE,
        summary="pnpm install --frozen-lockfile via corepack, then the test and build scripts",
        image=NODE_IMAGE,
        plan=_pnpm,
        auto_detect=lambda root: (
            has_file(root, "pnpm-lock.yaml") and has_file(root, "package.json")
        ),
        default_artifacts=_node_artifacts,
        docker_env={**_COREPACK_ENV, "npm_config_store_dir": CACHE_DIR + "/pnpm-store"},
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into the "
            "container; node-pnpm keeps the corepack and pnpm store caches in the run workspace.",
        ),
        check_id=_node_check_id,
        nondeterminism_hints=_NODE_HINTS,
        root_markers=_NODE_MARKERS,
    )
)

register(
    ProfileSpec(
        name="node-yarn",
        aliases=("yarn",),
        ecosystem=Ecosystem.NODE,
        summary="yarn install with a frozen lockfile via corepack, then test and build scripts",
        image=NODE_IMAGE,
        plan=_yarn,
        auto_detect=lambda root: has_file(root, "yarn.lock") and has_file(root, "package.json"),
        default_artifacts=_node_artifacts,
        docker_env={
            **_COREPACK_ENV,
            "YARN_GLOBAL_FOLDER": CACHE_DIR + "/yarn",
            "YARN_ENABLE_TELEMETRY": "0",
        },
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into the "
            "container; node-yarn keeps the corepack and yarn caches in the run workspace.",
        ),
        check_id=_node_check_id,
        nondeterminism_hints=_NODE_HINTS,
        root_markers=_NODE_MARKERS,
    )
)
