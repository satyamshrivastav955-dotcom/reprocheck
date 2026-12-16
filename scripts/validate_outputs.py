"""Validate ReproCheck exports against the published SARIF and CycloneDX JSON schemas.

Usage: uv run --with jsonschema python scripts/validate_outputs.py RECEIPT [REPOSITORY]

The schemas are downloaded once into ``--cache`` (default: the system temp directory)
because they are third-party documents with their own licences and are not vendored.
Exit status 1 means at least one export failed validation.
"""

from __future__ import annotations

import json
import sys
import tempfile
import urllib.request
from pathlib import Path

from jsonschema import Draft7Validator, Draft202012Validator
from referencing import Registry, Resource

SARIF = (
    "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/main/sarif-2.1/schema/"
    "sarif-schema-2.1.0.json"
)
CYCLONEDX_BASE = "https://raw.githubusercontent.com/CycloneDX/specification/master/schema/"
CYCLONEDX_FILES = (
    "bom-1.7.schema.json",
    "spdx.schema.json",
    "jsf-0.82.schema.json",
    "cryptography-defs.schema.json",
)


def fetch(url: str, target: Path) -> dict[str, object]:
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - fixed https URLs
            target.write_bytes(response.read())
    return json.loads(target.read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cache = Path(tempfile.gettempdir()) / "reprocheck-schemas"
    sarif_schema = fetch(SARIF, cache / "sarif-2.1.0.json")
    resources = []
    for name in CYCLONEDX_FILES:
        document = fetch(CYCLONEDX_BASE + name, cache / name)
        resources.append((f"http://cyclonedx.org/schema/{name}", Resource.from_contents(document)))
    registry: Registry = Registry().with_resources(resources)  # type: ignore[assignment]
    bom_schema = json.loads((cache / "bom-1.7.schema.json").read_text(encoding="utf-8"))

    from reprocheck.exports import export_receipt
    from reprocheck.receipts.io import load_receipt

    receipt = load_receipt(Path(argv[0]))
    repository = Path(argv[1]) if len(argv) > 1 else None
    failures = 0
    checks = (
        ("sarif", Draft202012Validator(sarif_schema)),
        ("cyclonedx", Draft7Validator(bom_schema, registry=registry)),
    )
    for name, validator in checks:
        document = export_receipt(receipt, name, repository)
        errors = sorted(validator.iter_errors(document), key=lambda e: list(e.path))
        if errors:
            failures += 1
            print(f"{name}: INVALID ({len(errors)} errors)")
            for error in errors[:10]:
                print("  ", "/".join(map(str, error.path)) or "<root>", "-", error.message[:200])
        else:
            print(f"{name}: valid")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
