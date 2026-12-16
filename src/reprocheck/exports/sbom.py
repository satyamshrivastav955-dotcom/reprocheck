"""Read locked dependency versions from a repository, statically.

Only lockfiles and pinned manifests are read; nothing is resolved or downloaded and no
repository code runs.  A package that a lockfile does not record is not in the output,
and ecosystems without a parser here (Gradle, for example) are named in ``unsupported``
so the SBOM never implies completeness it does not have.
"""

from __future__ import annotations

import base64
import json
import re
import tomllib
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

MAX_LOCKFILE_BYTES = 16 * 1024 * 1024
MAX_COMPONENTS = 20000


@dataclass(frozen=True)
class Package:
    purl: str
    name: str
    version: str
    ecosystem: str
    hashes: tuple[tuple[str, str], ...] = ()  # (CycloneDX algorithm, hex)
    source: str = ""


@dataclass
class Inventory:
    packages: dict[str, Package] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)

    def add(self, package: Package) -> None:
        if len(self.packages) < MAX_COMPONENTS:
            self.packages.setdefault(package.purl, package)


def _read(root: Path, relative: str) -> str | None:
    path = root / relative
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_LOCKFILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _hex_from_sri(value: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"(sha1|sha256|sha384|sha512)-([A-Za-z0-9+/=]+)", value.strip())
    if not match:
        return None
    algorithm = {"sha1": "SHA-1", "sha256": "SHA-256", "sha384": "SHA-384", "sha512": "SHA-512"}[
        match.group(1)
    ]
    try:
        return algorithm, base64.b64decode(match.group(2)).hex()
    except ValueError:
        return None


def _npm_purl(name: str, version: str) -> str:
    if name.startswith("@") and "/" in name:
        scope, rest = name.split("/", 1)
        return f"pkg:npm/{quote(scope, safe='')}/{quote(rest, safe='')}@{quote(version, safe='')}"
    return f"pkg:npm/{quote(name, safe='')}@{quote(version, safe='')}"


def _pypi_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _cargo(root: Path, inventory: Inventory) -> None:
    text = _read(root, "Cargo.lock")
    if text is None:
        return
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    inventory.sources.append("Cargo.lock")
    for entry in document.get("package", []):
        if not isinstance(entry, dict) or not entry.get("source"):
            continue  # workspace members are the project itself
        name, version = str(entry.get("name", "")), str(entry.get("version", ""))
        checksum = entry.get("checksum")
        hashes = (("SHA-256", checksum),) if isinstance(checksum, str) else ()
        inventory.add(
            Package(f"pkg:cargo/{quote(name)}@{quote(version)}", name, version, "rust", hashes)
        )


def _go(root: Path, inventory: Inventory) -> None:
    text = _read(root, "go.mod")
    if text is None:
        return
    inventory.sources.append("go.mod")
    in_block = False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if line.startswith("require ("):
            in_block = True
            continue
        if in_block and line == ")":
            in_block = False
            continue
        if line.startswith("require "):
            line = line[len("require ") :].strip()
        elif not in_block:
            continue
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"v\d[\w.+-]*", parts[1]):
            module, version = parts[0], parts[1]
            inventory.add(Package(f"pkg:golang/{module}@{version}", module, version, "go"))


def _npm(root: Path, inventory: Inventory) -> None:
    text = _read(root, "package-lock.json")
    if text is None:
        return
    try:
        document = json.loads(text)
    except ValueError:
        return
    packages = document.get("packages") if isinstance(document, dict) else None
    inventory.sources.append("package-lock.json")
    if not isinstance(packages, dict):
        return
    for key, entry in packages.items():
        if not key or not isinstance(entry, dict) or entry.get("link"):
            continue
        name = entry.get("name") or key.rsplit("node_modules/", 1)[-1]
        version = entry.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        sri = _hex_from_sri(str(entry.get("integrity", "")))
        inventory.add(
            Package(_npm_purl(name, version), name, version, "node", (sri,) if sri else ())
        )


def _yarn(root: Path, inventory: Inventory) -> None:
    text = _read(root, "yarn.lock")
    if text is None or "__metadata:" in text:
        if text is not None:
            inventory.unsupported.append("yarn.lock (Berry format)")
        return
    inventory.sources.append("yarn.lock")
    name: str | None = None
    version: str | None = None
    integrity: str | None = None

    def flush() -> None:
        if name and version:
            sri = _hex_from_sri(integrity or "")
            inventory.add(
                Package(_npm_purl(name, version), name, version, "node", (sri,) if sri else ())
            )

    for line in text.splitlines():
        if line and not line.startswith((" ", "#")):
            flush()
            header = line.split(",")[0].strip().rstrip(":").strip('"')
            at = header.rfind("@")
            name = header[:at] if at > 0 else None
            version = integrity = None
        elif line.strip().startswith("version "):
            version = line.split(None, 1)[1].strip().strip('"')
        elif line.strip().startswith("integrity "):
            integrity = line.split(None, 1)[1].strip()
    flush()


def _pnpm(root: Path, inventory: Inventory) -> None:
    text = _read(root, "pnpm-lock.yaml")
    if text is None:
        return
    inventory.sources.append("pnpm-lock.yaml")
    in_packages = False
    for line in text.splitlines():
        if re.match(r"^\S", line):
            in_packages = line.startswith("packages:")
            continue
        if not in_packages:
            continue
        match = re.match(r"^  ['\"]?/?(@?[^@\s'\"]+)@([^\s:'\"(]+)[^:]*['\"]?:\s*$", line)
        if match:
            name, version = match.group(1), match.group(2)
            inventory.add(Package(_npm_purl(name, version), name, version, "node"))


def _python_lock(root: Path, inventory: Inventory, filename: str) -> None:
    text = _read(root, filename)
    if text is None:
        return
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    inventory.sources.append(filename)
    for entry in document.get("package", []):
        if not isinstance(entry, dict):
            continue
        source = entry.get("source")
        if isinstance(source, dict) and (source.get("virtual") or source.get("editable")):
            continue  # the project itself
        name, version = entry.get("name"), entry.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        hashes: tuple[tuple[str, str], ...] = ()
        sdist = entry.get("sdist")
        if isinstance(sdist, dict) and str(sdist.get("hash", "")).startswith("sha256:"):
            hashes = (("SHA-256", str(sdist["hash"])[7:]),)
        normalized = _pypi_name(name)
        inventory.add(
            Package(
                f"pkg:pypi/{normalized}@{quote(version)}", normalized, version, "python", hashes
            )
        )


def _requirements(root: Path, inventory: Inventory) -> None:
    for path in sorted(root.glob("requirements*.txt")):
        text = _read(root, path.name)
        if text is None:
            continue
        found = False
        for line in text.splitlines():
            match = re.match(
                r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([\w.+!-]+)", line
            )
            if match:
                found = True
                name = _pypi_name(match.group(1))
                inventory.add(
                    Package(
                        f"pkg:pypi/{name}@{quote(match.group(2))}", name, match.group(2), "python"
                    )
                )
        if found:
            inventory.sources.append(path.name)


def _maven(root: Path, inventory: Inventory) -> None:
    text = _read(root, "pom.xml")
    if text is None or "<!ENTITY" in text:
        return
    try:
        project = ElementTree.fromstring(text)  # noqa: S314 - entities rejected above
    except ElementTree.ParseError:
        return
    inventory.sources.append("pom.xml (declared dependencies with literal versions only)")
    for element in project.iter():
        if element.tag.rsplit("}", 1)[-1] != "dependency":
            continue
        fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in element}
        group, artifact, version = (fields.get(k, "") for k in ("groupId", "artifactId", "version"))
        if group and artifact and version and "${" not in version:
            inventory.add(
                Package(
                    f"pkg:maven/{group}/{artifact}@{version}",
                    f"{group}:{artifact}",
                    version,
                    "java",
                )
            )


def inventory_for(root: Path) -> Inventory:
    """Collect every statically readable locked package under ``root``."""

    inventory = Inventory()
    for reader in (_cargo, _go, _npm, _yarn, _pnpm, _maven, _requirements):
        reader(root, inventory)
    _python_lock(root, inventory, "uv.lock")
    _python_lock(root, inventory, "poetry.lock")
    for marker in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        if (root / marker).is_file():
            inventory.unsupported.append("Gradle (dependencies are resolved at build time)")
            break
    return inventory


__all__ = ["Inventory", "Package", "inventory_for"]
