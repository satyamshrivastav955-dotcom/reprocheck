"""CycloneDX 1.7 bill of materials for a verified build.

Components are (a) the locked dependencies a lockfile records, read statically from the
repository, (b) the artifacts the experiment compared, with their SHA-256, and (c) the
builder image.  The serial number and timestamp derive from the receipt, so exporting
the same receipt twice yields byte-identical output.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Final

from ..models import JSONValue
from .sbom import inventory_for
from .view import ExperimentView, tool_info

SPEC_VERSION: Final[str] = "1.7"
SCHEMA_URL: Final[str] = "http://cyclonedx.org/schema/bom-1.7.schema.json"
_NAMESPACE: Final[uuid.UUID] = uuid.UUID("6f1c2a9e-3b6e-5c33-9b53-0b7c5f3d2a10")


def build_cyclonedx(view: ExperimentView, repository: Path | None = None) -> dict[str, JSONValue]:
    receipt = view.receipt
    tool = tool_info()
    root_ref = f"worksthere:project:{receipt.content.digest[:16]}"
    dependency_refs: list[JSONValue] = []
    components: list[JSONValue] = []
    properties: list[JSONValue] = [
        {"name": "worksthere:verdict", "value": view.verdict},
        {"name": "worksthere:classification", "value": view.classification},
        {"name": "worksthere:profile", "value": view.profile},
        {"name": "worksthere:source-digest", "value": receipt.content.digest},
    ]
    if view.receipt_hash:
        properties.append({"name": "worksthere:receipt-sha256", "value": view.receipt_hash})

    notes: list[str] = []
    if repository is not None:
        inventory = inventory_for(repository)
        for package in inventory.packages.values():
            component: dict[str, JSONValue] = {
                "type": "library",
                "bom-ref": package.purl,
                "name": package.name,
                "version": package.version,
                "purl": package.purl,
            }
            if package.hashes:
                component["hashes"] = [
                    {"alg": algorithm, "content": content} for algorithm, content in package.hashes
                ]
            components.append(component)
            dependency_refs.append(package.purl)
        notes.extend(f"read {source}" for source in inventory.sources)
        notes.extend(f"no parser: {entry}" for entry in inventory.unsupported)
        if not inventory.packages:
            notes.append("no lockfile packages were found")
    else:
        notes.append("no repository path was given, so locked dependencies are not listed")

    manifests = view.manifests
    for item in manifests[0].get("files", []) if manifests else []:
        reference = f"worksthere:artifact:{item['path']}"
        components.append(
            {
                "type": "file",
                "bom-ref": reference,
                "name": str(item["path"]),
                "hashes": [{"alg": "SHA-256", "content": str(item["sha256"])}],
                "properties": [
                    {
                        "name": "worksthere:reproducible",
                        "value": str(view.verdict == "reproducible").lower(),
                    }
                ],
            }
        )
    image = view.image
    if isinstance(image.get("reference"), str):
        builder: dict[str, JSONValue] = {
            "type": "container",
            "bom-ref": "worksthere:builder-image",
            "name": str(image["reference"]),
        }
        identifier = str(image.get("id", "")).removeprefix("sha256:")
        if len(identifier) == 64:
            builder["hashes"] = [{"alg": "SHA-256", "content": identifier}]
        components.append(builder)

    properties.append({"name": "worksthere:sbom-notes", "value": "; ".join(notes)})
    timestamp = view.finished_at or receipt.generated_at
    metadata: dict[str, JSONValue] = {
        "tools": {
            "components": [
                {"type": "application", "name": tool["name"], "version": tool["version"]}
            ]
        },
        "component": {
            "type": "application",
            "bom-ref": root_ref,
            "name": view.profile + "-project",
            "properties": [{"name": "worksthere:source-digest", "value": receipt.content.digest}],
        },
        "properties": properties,
    }
    if timestamp:
        metadata["timestamp"] = timestamp
    return {
        "$schema": SCHEMA_URL,
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "serialNumber": "urn:uuid:"
        + str(uuid.uuid5(_NAMESPACE, view.receipt_hash or receipt.receipt_id)),
        "version": 1,
        "metadata": metadata,
        "components": components,
        "dependencies": [{"ref": root_ref, "dependsOn": dependency_refs}],
    }


__all__ = ["SCHEMA_URL", "SPEC_VERSION", "build_cyclonedx"]
