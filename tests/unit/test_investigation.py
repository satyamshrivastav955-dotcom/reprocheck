"""Evidence and resource boundaries of the production workbench."""

import io
import json
import stat
import tarfile
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from unittest.mock import patch

import pytest

from reprocheck.archives import compare_archives, inspect_archive
from reprocheck.cli import main
from reprocheck.comparisons import explain_text
from reprocheck.integrations import deep_diff
from reprocheck.investigation import live_diff
from reprocheck.models import ResultState, VerificationClass, VerificationRun
from reprocheck.receipts import build_receipt, canonical_hash, load_receipt, validate_receipt
from reprocheck.receipts.invariants import validate_manifest
from reprocheck.verification.artifacts import ArtifactError, artifacts_match, collect_artifacts


def zip_bytes(value="old", name="output.json", *, mode=0):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        info = zipfile.ZipInfo(name)
        if mode:
            info.external_attr = mode << 16
        archive.writestr(info, value)
    return stream.getvalue()


def cli(*args):
    output, errors = io.StringIO(), io.StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        code = main(list(args))
    return code, output.getvalue(), errors.getvalue()


def rehash(receipt):
    return replace(
        receipt,
        integrity=replace(
            receipt.integrity,
            details={**receipt.integrity.details, "canonical_sha256": canonical_hash(receipt)},
        ),
    )


def test_directory_membership_includes_empty_subdirectories(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    (output / "content").write_text("same")
    first = collect_artifacts(tmp_path, ("out",))
    (output / "empty").mkdir()
    second = collect_artifacts(tmp_path, ("out",))
    assert first.files == second.files
    assert not artifacts_match(first, second)
    assert "out/empty" in second.directories
    validate_manifest(second.to_dict())


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/file", "file:stream"])
def test_archive_rejects_unsafe_names(name):
    assert inspect_archive(zip_bytes(name=name), "output.zip")["complete"] is False


def test_archive_rejects_links_duplicates_and_malformed_content():
    assert not inspect_archive(zip_bytes(mode=stat.S_IFLNK), "a.zip")["complete"]
    assert not inspect_archive(b"invalid", "a.zip")["complete"]
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("a", "first")
        with pytest.warns(UserWarning, match="Duplicate"):
            archive.writestr("a", "second")
    assert not inspect_archive(data.getvalue(), "a.zip")["complete"]


def test_archive_byte_and_entry_limits():
    with patch("reprocheck.archives.MAX_ARCHIVE_BYTES", 3):
        assert not inspect_archive(zip_bytes("four"), "a.zip")["complete"]
    with patch("reprocheck.archives.MAX_ARCHIVE_ENTRIES", 0):
        assert not inspect_archive(zip_bytes(), "a.zip")["complete"]
    with patch("reprocheck.archives.MAX_ARCHIVE_SECONDS", -1):
        assert not inspect_archive(zip_bytes(), "a.zip")["complete"]


def test_tar_inspection_and_link_rejection():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("./output.txt")
        member.size = 3
        archive.addfile(member, io.BytesIO(b"yes"))
    observed = inspect_archive(stream.getvalue(), "a.tar.gz")
    assert observed["complete"] and observed["entries"]["output.txt"]["size_bytes"] == 3
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        member = tarfile.TarInfo("link")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../escape"
        archive.addfile(member)
    assert not inspect_archive(stream.getvalue(), "a.tar")["complete"]


def test_archive_explanation_identifies_changed_json_and_redacts_secrets():
    first = inspect_archive(zip_bytes('{"value":1,"password":"secret-one"}'), "a.zip")
    second = inspect_archive(zip_bytes('{"value":2,"password":"secret-two"}'), "a.zip")
    difference = compare_archives(first, second)
    change = difference["entry_changes"][0]
    assert change["content_changed"] is True
    assert "$.value" in change["changed_fields"]
    assert "secret-one" not in json.dumps(difference) and "secret-two" not in json.dumps(difference)


def test_archive_metadata_is_explanation_and_outer_bytes_still_differ():
    first = inspect_archive(zip_bytes("same"), "a.zip")
    second = inspect_archive(zip_bytes("same", mode=0o644), "a.zip")
    change = compare_archives(first, second)["entry_changes"][0]
    assert change["content_changed"] is False and change["metadata_changed"] is True


def test_json_scalar_types_arrays_and_line_endings_are_honest():
    assert "$.a[0]" in explain_text('{"a":[true]}', '{"a":[1]}', "a.json")["changed_fields"]
    assert "explanation_limit" in explain_text("same\r\n", "same\n", "a.txt")


def test_live_directory_diff_and_machine_formats(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "out.json").write_text('{"value":1}')
    (second / "out.json").write_text('{"value":2}')
    value = live_diff(first, second, ("out.json",))
    assert value["comparison"]["differences"][0]["changed_fields"] == ["$.value"]
    code, output, errors = cli(
        "diff", str(first), str(second), "--artifact", "out.json", "--format", "json"
    )
    assert code == 1 and json.loads(output)["classification"] == "drift_detected" and not errors
    assert cli("diff", str(first), str(second), "--artifact", "out.json", "--format", "markdown")[
        1
    ].startswith("# Artifact")
    assert cli("diff", str(first), str(second))[0] == 2


def test_v2_timestamp_tampering_and_legacy_compatibility(tmp_path):
    receipt = build_receipt(tmp_path)
    assert receipt.schema_version == "receipt-v2" and validate_receipt(receipt).valid
    assert not validate_receipt(replace(receipt, generated_at="2000-01-01T00:00:00Z")).valid
    legacy = rehash(replace(receipt, schema_version="receipt-v1"))
    assert validate_receipt(legacy).valid
    assert validate_receipt(replace(legacy, generated_at="2000-01-01T00:00:00Z")).valid


def test_semantics_reject_contradictory_run_even_when_hash_recomputed(tmp_path):
    receipt = build_receipt(
        tmp_path,
        verification_runs=(
            VerificationRun("empty", VerificationClass.TEST, state=ResultState.VERIFIED_PASS),
        ),
    )
    assert not validate_receipt(receipt).valid
    assert "passing run" in " ".join(validate_receipt(receipt).errors)


def test_manifest_rejects_digest_tampering_and_path_escape(tmp_path):
    (tmp_path / "artifact").write_text("yes")
    manifest = collect_artifacts(tmp_path, ("artifact",)).to_dict()
    manifest["digest"] = "0" * 64
    with pytest.raises(ValueError, match="aggregate"):
        validate_manifest(manifest)
    manifest["files"][0]["path"] = "../escape"
    with pytest.raises(ValueError, match="relative"):
        validate_manifest(manifest)


def test_complete_manifest_cannot_omit_a_selected_artifact(tmp_path):
    (tmp_path / "artifact").write_text("yes")
    manifest = collect_artifacts(tmp_path, ("artifact",)).to_dict()
    manifest["requested_paths"] = ["artifact", "missing"]
    with pytest.raises(ValueError, match="selected path"):
        validate_manifest(manifest)


def test_receipt_load_bounds_and_duplicate_keys(tmp_path):
    path = tmp_path / "receipt.json"
    path.write_text('{"schema_version":"receipt-v1","schema_version":"receipt-v2"}')
    with pytest.raises(ValueError, match="duplicate"):
        load_receipt(path)
    path.write_bytes(b" " * (16 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="16 MiB"):
        load_receipt(path)


@pytest.mark.parametrize("section", [None, "repository", "content", "integrity"])
def test_receipt_v2_rejects_unknown_fields_without_discarding_tampering(tmp_path, section):
    value = json.loads(build_receipt(tmp_path).to_json())
    (value if section is None else value[section])["uninterpreted"] = "tampered"
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown"):
        load_receipt(path)


def test_diffoscope_missing_and_unsafe_inputs(tmp_path):
    with patch("reprocheck.integrations.shutil.which", return_value=None):
        assert deep_diff(tmp_path / "a", tmp_path / "b")["status"] == "unavailable"
    with patch("reprocheck.integrations.shutil.which", return_value="diffoscope"):
        with pytest.raises(ValueError, match="regular file"):
            deep_diff(tmp_path, tmp_path)


def test_artifact_limits_and_windows_alternate_stream_rejection(tmp_path):
    (tmp_path / "a").write_text("four")
    with patch("reprocheck.verification.artifacts.MAX_ARTIFACT_BYTES", 3):
        with pytest.raises(ArtifactError, match="read limit"):
            collect_artifacts(tmp_path, ("a",))
    with pytest.raises(ArtifactError):
        collect_artifacts(tmp_path, ("a:stream",))


def test_doctor_and_help_execute_no_repository_code():
    assert json.loads(cli("doctor", "--format", "json")[1])["executables_available"]
    assert cli("diff", "--help")[0] == 0
