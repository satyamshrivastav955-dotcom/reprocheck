"""Build the project again in another clean room and compare what comes out."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Final

from .plan import Part, Step
from .rooms import ContainerRoom

# Files that a build leaves behind on the way to its result.
_LEFTOVERS: Final = (
    "__pycache__ node_modules .git .venv venv .gradle .pytest_cache .mypy_cache .ruff_cache "
    "CMakeFiles Testing .fingerprint incremental deps tmp kotlin test-results reports "
    "surefire-reports test-classes coverage .nyc_output obj .next/cache *.egg-info"
).split()
_RESULTS: Final = (
    "dist build out target lib bin es esm cjs release .next/server public/build".split()
)
_PACKAGES: Final = (
    "*.whl *.tar.gz *.tgz *.jar *.war *.nupkg *.gem *.crate *.deb *.wasm *.exe".split()
)


def with_packaging(part: Part) -> Part:
    """Add the step that makes the files people download, when tests alone do not."""

    folder = part.steps[0].folder if part.steps else part.folder
    step = None
    if part.language == "python" and part.manager and not part.named("build"):
        step = Step("build", "uv build --quiet --out-dir dist", "--twice", folder=folder)
    elif part.language == "go":
        step = Step("build", "mkdir -p dist && go build -o dist/ ./...", "--twice", folder=folder)
    elif part.language == "java" and part.manager.startswith("Maven"):
        wrapper = any("mvnw" in item.command for item in part.steps)
        program = "./mvnw" if wrapper else "mvn"
        step = Step("build", f"{program} -B -q package -DskipTests", "--twice", folder=folder)
    if step is None:
        return part
    kept = [item for item in part.steps if item.name not in {"test", "start", "imports"}]
    rest = [item for item in part.steps if item.name in {"test", "start", "imports"}]
    # An advisory step: not every Python project is a package.
    return replace(part, steps=[*kept, replace(step, advisory=True), *rest])


def outputs(room: ContainerRoom, folder: str) -> dict[str, str]:
    """The files that the build made, each with its checksum."""

    skipped = " -o ".join(
        f"-path './*{name}'" if "/" in name else f"-name '{name}'" for name in _LEFTOVERS
    )
    kept = " -o ".join(
        [f"-path './{name}/*' -o -path './*/{name}/*'" for name in _RESULTS]
        + [f"-name '{name}'" for name in _PACKAGES]
    )
    # A C program has no ending that says what it is, but it is marked as a program.
    kept += " -o -perm -u+x ! -name '*.sh' ! -name 'config*' ! -name libtool"
    script = (
        f"find . \\( {skipped} \\) -prune -o -type f -cnewer {room.marker} \\( {kept} \\) "
        "-size -500M -print0 | sort -z | head -z -n 3000 | xargs -0 -r sha256sum --"
    )
    outcome = room.run(script, folder=folder, env={"LC_ALL": "C"}, limit=300)
    found = re.findall(r"^\\?([0-9a-f]{64}) [ *]\./(.+)$", outcome.output, re.MULTILINE)
    return {name: digest for digest, name in found}


def differences(first: dict[str, str], second: dict[str, str]) -> list[str]:
    """Names of files that differ, or that only one of the builds made."""

    names = sorted(first.keys() | second.keys())
    return [name for name in names if first.get(name) != second.get(name)]


__all__ = ["differences", "outputs", "with_packaging"]
