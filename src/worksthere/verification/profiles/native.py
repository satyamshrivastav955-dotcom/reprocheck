"""Compiled-language profiles: Rust (cargo) and Go.

Both split the work the way a reproducible build should: fetch with the network on,
then compile offline from the fetched, locked inputs.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from ...discovery import discover_repository
from ...models import Ecosystem
from ..planner import (
    AcquisitionPolicy,
    PlannedCommand,
    PlanPhase,
    ProfileError,
    VerificationPlan,
    _command,
)
from ._helpers import CACHE_DIR, has_file, read_text, read_toml
from .base import PlanOptions, ProfileSpec, register

RUST_IMAGE = "rust:1.99-slim-bookworm"
GO_IMAGE = "golang:1.27-bookworm"
GO_OUTPUT_DIR = ".worksthere-out"


def _check_id_for(tool: str, verbs: frozenset[str]):  # type: ignore[no-untyped-def]
    def check_id(plan: VerificationPlan, planned: PlannedCommand) -> str | None:
        argv = planned.argv
        if planned.phase is PlanPhase.VERIFICATION and argv[:1] == (tool,) and argv[1] in verbs:
            return "RC-CMD-001"
        return None

    return check_id


# --- Rust -----------------------------------------------------------------------------


def _cargo_targets(root: Path, manifest: dict[str, object]) -> tuple[str, ...]:
    package = manifest.get("package")
    if not isinstance(package, dict):
        return ()
    name = package.get("name")
    if not isinstance(name, str):
        return ()
    files = {item.path for item in discover_repository(root).files}
    binaries: list[str] = []
    declared = manifest.get("bin")
    if isinstance(declared, list):
        for entry in declared:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                binaries.append(entry["name"])
    if "src/main.rs" in files and name not in binaries:
        binaries.append(name)
    for path in sorted(files):
        pure = PurePosixPath(path)
        if len(pure.parts) == 3 and pure.parts[:2] == ("src", "bin") and pure.suffix == ".rs":
            if pure.stem not in binaries:
                binaries.append(pure.stem)
        elif len(pure.parts) == 4 and pure.parts[:2] == ("src", "bin") and pure.name == "main.rs":
            if pure.parts[2] not in binaries:
                binaries.append(pure.parts[2])
    if binaries:
        return tuple(f"target/release/{binary}" for binary in binaries[:8])
    lib = manifest.get("lib")
    crate_types: list[object] = []
    lib_name = name.replace("-", "_")
    if isinstance(lib, dict):
        if isinstance(lib.get("name"), str):
            lib_name = lib["name"]
        types = lib.get("crate-type")
        crate_types = list(types) if isinstance(types, list) else []
    if "src/lib.rs" in files or isinstance(lib, dict):
        suffix = ".so" if "cdylib" in crate_types or "dylib" in crate_types else ".rlib"
        return (f"target/release/lib{lib_name}{suffix}",)
    return ()


def _rust_artifacts(root: Path | None) -> tuple[str, ...]:
    if root is None:
        return ()
    try:
        manifest = read_toml(root, "Cargo.toml")
    except ProfileError:
        return ()
    return _cargo_targets(root, manifest) if manifest else ()


def _rust_plan(root: Path, options: PlanOptions) -> VerificationPlan:
    manifest = read_toml(root, "Cargo.toml")
    if manifest is None:
        raise ProfileError("rust-cargo requires a regular Cargo.toml")
    if not has_file(root, "Cargo.lock"):
        raise ProfileError(
            "rust-cargo requires Cargo.lock; an unlocked resolve is not an approved profile command"
        )
    limitations: list[str] = []
    pinned_toolchain = has_file(root, "rust-toolchain.toml") or has_file(root, "rust-toolchain")
    # rustup installs a pinned toolchain on first use, which needs the network.
    build_network = pinned_toolchain
    if pinned_toolchain:
        limitations.append(
            "A rust-toolchain file pins the compiler; rustup installs it at build time, so the "
            "build and test commands run with the network enabled."
        )
    if not isinstance(manifest.get("package"), dict):
        limitations.append(
            "Cargo.toml has no [package] (a virtual workspace); no default artifact is known, "
            "so select outputs with --artifact."
        )
    commands = [
        _command(
            "cargo",
            ("fetch", "--locked"),
            phase=PlanPhase.ACQUISITION,
            network_required=True,
            purpose="Fetch the locked crate sources",
            timeout_seconds=options.timeout,
        )
    ]
    if options.include_build:
        commands.append(
            _command(
                "cargo",
                ("build", "--release", "--locked", "--offline"),
                phase=PlanPhase.VERIFICATION,
                network_required=build_network,
                purpose="Build the release profile from the fetched sources",
                timeout_seconds=options.timeout,
            )
        )
    if options.include_tests:
        commands.append(
            _command(
                "cargo",
                ("test", "--locked", "--offline"),
                phase=PlanPhase.VERIFICATION,
                network_required=build_network,
                purpose="Run the Rust test suite",
                timeout_seconds=options.timeout,
            )
        )
    return VerificationPlan(
        repository=root,
        profile="rust-cargo",
        ecosystem=Ecosystem.RUST,
        commands=tuple(commands),
        acquisition=AcquisitionPolicy(),
        limitations=tuple(limitations),
    )


register(
    ProfileSpec(
        name="rust-cargo",
        aliases=("rust", "cargo"),
        ecosystem=Ecosystem.RUST,
        summary="cargo fetch --locked, then an offline locked release build and tests",
        image=RUST_IMAGE,
        plan=_rust_plan,
        auto_detect=lambda root: has_file(root, "Cargo.toml") and has_file(root, "Cargo.lock"),
        default_artifacts=_rust_artifacts,
        docker_env={"CARGO_HOME": CACHE_DIR + "/cargo", "CARGO_TERM_COLOR": "never"},
        docker_memory="2g",
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into the "
            "container; rust-cargo keeps CARGO_HOME in the run workspace.",
        ),
        check_id=_check_id_for("cargo", frozenset({"build", "test"})),
        nondeterminism_hints=(
            "binaries embed absolute source paths unless --remap-path-prefix is used",
            "build.rs scripts and proc-macros can read the clock, environment or network",
            "RUSTFLAGS with target-cpu=native ties output to the build machine",
        ),
        root_markers=("Cargo.toml",),
    )
)


# --- Go -------------------------------------------------------------------------------


def _go_plan(root: Path, options: PlanOptions) -> VerificationPlan:
    module = read_text(root, "go.mod")
    if module is None:
        raise ProfileError("go requires a regular go.mod")
    limitations: list[str] = []
    if not has_file(root, "go.sum") and "require" in module:
        limitations.append(
            "go.sum is absent although go.mod has requirements; module checksums are unverified."
        )
    commands = [
        _command(
            "go",
            ("mod", "download"),
            phase=PlanPhase.ACQUISITION,
            network_required=True,
            purpose="Download the modules named by go.mod",
            timeout_seconds=options.timeout,
        )
    ]
    if options.include_build:
        commands.append(
            _command(
                "go",
                ("build", "-o", GO_OUTPUT_DIR + "/", "./..."),
                phase=PlanPhase.VERIFICATION,
                network_required=False,
                purpose="Build every package; executables are written to " + GO_OUTPUT_DIR,
                timeout_seconds=options.timeout,
            )
        )
        limitations.append(
            "No build flags are injected: without -trimpath, binaries embed the build "
            "directory, which is the same in both runs unless path variation is enabled."
        )
    if options.include_tests:
        commands.append(
            _command(
                "go",
                ("test", "./..."),
                phase=PlanPhase.VERIFICATION,
                network_required=False,
                purpose="Run the Go test suite",
                timeout_seconds=options.timeout,
            )
        )
    return VerificationPlan(
        repository=root,
        profile="go",
        ecosystem=Ecosystem.GO,
        commands=tuple(commands),
        acquisition=AcquisitionPolicy(),
        limitations=tuple(limitations),
    )


register(
    ProfileSpec(
        name="go",
        aliases=("golang", "go-mod"),
        ecosystem=Ecosystem.GO,
        summary="go mod download, then an offline build of every package and the tests",
        image=GO_IMAGE,
        plan=_go_plan,
        auto_detect=lambda root: has_file(root, "go.mod"),
        default_artifacts=lambda root: (GO_OUTPUT_DIR,),
        docker_env={
            "GOPATH": CACHE_DIR + "/go",
            "GOCACHE": CACHE_DIR + "/gocache",
            "GOFLAGS": "-modcacherw",
        },
        docker_memory="2g",
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into the "
            "container; go keeps GOPATH and GOCACHE in the run workspace.",
        ),
        check_id=_check_id_for("go", frozenset({"build", "test"})),
        nondeterminism_hints=(
            "binaries embed the build directory unless -trimpath is used",
            "cgo links against the build machine's C library and toolchain",
            "-buildvcs stamps the VCS revision and dirty flag when a repository is present",
        ),
        root_markers=("go.mod",),
    )
)
