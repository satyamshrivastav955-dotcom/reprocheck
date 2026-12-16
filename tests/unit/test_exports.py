"""Exporters: result JSON, SARIF, SLSA provenance and CycloneDX from real Docker receipts."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from reprocheck.cli import main
from reprocheck.exports import ExportError, export_receipt
from reprocheck.receipts.io import load_receipt
from reprocheck.receipts.validator import validate_receipt

ROOT = Path(__file__).resolve().parents[2]
RECEIPTS = ROOT / "tests" / "fixtures" / "receipts"
RESULT_SCHEMA = json.loads((ROOT / "schemas" / "result-v1.json").read_text(encoding="utf-8"))


def receipt(name: str):
    return load_receipt(RECEIPTS / f"{name}.json")


@pytest.mark.parametrize("name", ["make-clean", "rust-drift", "generic-env-sensitive"])
def test_fixture_receipts_are_valid(name):
    assert validate_receipt(receipt(name)).valid


@pytest.mark.parametrize("name", ["make-clean", "rust-drift", "generic-env-sensitive"])
def test_result_matches_its_published_schema(name):
    document = export_receipt(receipt(name), "result")
    errors = list(Draft202012Validator(RESULT_SCHEMA).iter_errors(document))
    assert errors == []


def test_reproducible_result_is_safe_to_claim():
    document = export_receipt(receipt("make-clean"), "result")
    assert document["verdict"] == "reproducible"
    assert document["safe_to_claim_reproducible"] is True
    assert document["differences"] == []
    assert document["artifacts"]["equal"] is True
    assert document["image"]["reference"] == "gcc:14-bookworm"


def test_drift_result_names_causes_and_is_not_safe_to_claim():
    document = export_receipt(receipt("generic-env-sensitive"), "result")
    assert document["verdict"] == "drift"
    assert document["safe_to_claim_reproducible"] is False
    assert document["causes"]
    assert {cause["confidence"] for cause in document["causes"]} <= {
        "observed",
        "likely",
        "possible",
    }
    assert document["variation"]["factors"] == ["tz", "path"]
    assert any("Do not claim" in step for step in document["next_steps"])


def test_sarif_has_results_only_for_drift():
    clean = export_receipt(receipt("make-clean"), "sarif")
    assert clean["version"] == "2.1.0"
    assert clean["runs"][0]["results"] == []
    assert clean["runs"][0]["invocations"][0]["executionSuccessful"] is True

    drift = export_receipt(receipt("rust-drift"), "sarif")
    results = drift["runs"][0]["results"]
    assert [item["ruleId"] for item in results] == ["RC-DRIFT-001"]
    assert results[0]["level"] == "error"
    location = results[0]["locations"][0]
    assert location["physicalLocation"]["artifactLocation"]["uri"] == "Cargo.toml"
    assert location["logicalLocations"][0]["name"] == "target/release/hello-drift"
    assert results[0]["partialFingerprints"]["reprocheckFinding/v1"]


def test_sarif_fingerprints_are_stable_between_exports():
    first = export_receipt(receipt("rust-drift"), "sarif")
    second = export_receipt(receipt("rust-drift"), "sarif")
    assert first == second


def test_slsa_statement_for_a_reproducible_result():
    statement = export_receipt(receipt("make-clean"), "slsa")
    assert statement["_type"] == "https://in-toto.io/Statement/v1"
    assert statement["predicateType"] == "https://slsa.dev/provenance/v1"
    assert statement["subject"][0]["name"] == "out/hello"
    assert len(statement["subject"][0]["digest"]["sha256"]) == 64
    definition = statement["predicate"]["buildDefinition"]
    assert {item["name"] for item in definition["resolvedDependencies"]} == {
        "source-snapshot",
        "builder-image",
    }
    assert statement["predicate"]["runDetails"]["byproducts"][0]["name"] == "reprocheck-receipt"


@pytest.mark.parametrize("name", ["rust-drift", "generic-env-sensitive"])
def test_slsa_refuses_a_result_that_drifted(name):
    with pytest.raises(ExportError, match="only produced for a reproducible"):
        export_receipt(receipt(name), "slsa")


def test_cyclonedx_is_deterministic_and_lists_artifacts():
    first = export_receipt(receipt("make-clean"), "cyclonedx")
    second = export_receipt(receipt("make-clean"), "cyclonedx")
    assert first == second
    assert first["bomFormat"] == "CycloneDX"
    assert first["specVersion"] == "1.7"
    assert first["serialNumber"].startswith("urn:uuid:")
    kinds = {item["type"] for item in first["components"]}
    assert {"file", "container"} <= kinds


def test_cyclonedx_reads_lockfiles_when_given_a_repository():
    document = export_receipt(receipt("make-clean"), "cyclonedx", ROOT)
    purls = {item.get("purl", "") for item in document["components"]}
    assert any(purl.startswith("pkg:pypi/rich@") for purl in purls)
    depends = document["dependencies"][0]["dependsOn"]
    assert depends and set(depends) <= purls


def test_unknown_format_is_rejected():
    with pytest.raises(ExportError, match="unknown export format"):
        export_receipt(receipt("make-clean"), "xml")


def test_cli_export_writes_a_file_and_rejects_tampered_receipts(tmp_path, capsys):
    target = tmp_path / "out.sarif"
    source = RECEIPTS / "rust-drift.json"
    assert main(["export", str(source), "--format", "sarif", "--output", str(target)]) == 0
    assert json.loads(target.read_text(encoding="utf-8"))["version"] == "2.1.0"

    tampered = tmp_path / "bad.json"
    document = json.loads(source.read_text(encoding="utf-8"))
    document["integrity"]["details"]["experiment"]["classification"] = "reproducible"
    tampered.write_text(json.dumps(document), encoding="utf-8")
    assert main(["export", str(tampered), "--format", "result"]) == 2
    assert "integrity validation" in capsys.readouterr().err


def test_view_requires_an_experiment():
    from dataclasses import replace

    from reprocheck.exports import view_receipt

    original = receipt("make-clean")
    stripped_details = {k: v for k, v in original.integrity.details.items() if k != "experiment"}
    stripped = replace(original, integrity=replace(original.integrity, details=stripped_details))
    with pytest.raises(ExportError, match="no two-run experiment"):
        view_receipt(stripped)
