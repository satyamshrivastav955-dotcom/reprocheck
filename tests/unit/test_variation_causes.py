"""Environment variation, binary-string evidence and cause analysis."""

import os
from pathlib import Path

import pytest

from reprocheck.causes import analyze_causes, ml_markers_in
from reprocheck.comparisons import capture_binary_strings, compare_artifact_details
from reprocheck.models import Ecosystem
from reprocheck.verification.artifacts import collect_artifacts
from reprocheck.verification.executor import SubprocessExecutor, _container_environment
from reprocheck.verification.planner import PlannedCommand, PlanPhase
from reprocheck.verification.variation import (
    FACTORS,
    VariationError,
    baseline_for,
    parse_factors,
    relocate,
    set_tree_mtime,
    single_factor,
    variation_for,
)


def test_parse_factors():
    assert parse_factors("none") == ()
    assert parse_factors("") == ()
    assert parse_factors("ALL") == FACTORS
    assert parse_factors("path, tz,tz") == ("tz", "path")
    with pytest.raises(VariationError, match="unknown variation factor"):
        parse_factors("tz,moon")


def test_variation_changes_exactly_the_requested_factors():
    varied = variation_for(("tz", "path"))
    assert varied.env == {"TZ": "Pacific/Kiritimati"}
    assert varied.workspace_mount == "/workspace-varied/build"
    assert varied.hostname is None and varied.cpus is None and varied.mtime is None
    assert variation_for(()).describe() == {}


def test_baseline_pins_only_values_that_would_otherwise_move():
    assert baseline_for(("tz", "locale", "path")) is None
    pinned = baseline_for(("hostname", "mtime"))
    assert pinned is not None and pinned.hostname and pinned.mtime == 1_700_000_000


def test_single_factor_keeps_pinned_baseline_values():
    run = single_factor("tz", ("tz", "hostname", "mtime"))
    assert run.env == {"TZ": "Pacific/Kiritimati"}
    assert run.hostname == "reprocheck-baseline"
    assert run.mtime == 1_700_000_000
    mtime_run = single_factor("mtime", ("tz", "mtime"))
    assert mtime_run.mtime == 1_000_000_000


def test_relocate_moves_only_workspace_paths():
    assert relocate("/workspace", "/w/b") == "/w/b"
    assert relocate("/workspace/.cache", "/w/b") == "/w/b/.cache"
    assert relocate("/workspace/bin:/usr/bin", "/w/b") == "/w/b/bin:/usr/bin"
    assert relocate("/usr/local", "/w/b") == "/usr/local"
    assert relocate("/workspace/x", "/workspace") == "/workspace/x"


def test_profile_cache_env_follows_the_run_mount():
    env = _container_environment({}, profile="rust-cargo", mount="/workspace-varied/build")
    assert env["CARGO_HOME"] == "/workspace-varied/build/.reprocheck-cache/cargo"
    default = _container_environment({}, profile="rust-cargo")
    assert default["CARGO_HOME"] == "/workspace/.reprocheck-cache/cargo"


def test_docker_argv_applies_hostname_cpus_and_mount(tmp_path):
    from reprocheck.models import CommandSpec

    planned = PlannedCommand(
        command=CommandSpec(executable="true", args=(), cwd="sub"),
        phase=PlanPhase.VERIFICATION,
        network_required=False,
        purpose="x",
    )
    plain = SubprocessExecutor(backend="docker")._docker_argv(
        planned, workspace=tmp_path, environment={}, image="img"
    )
    assert "--hostname" not in plain and "/workspace/sub" in plain
    varied = SubprocessExecutor(backend="docker", variation=variation_for(FACTORS))
    argv = varied._docker_argv(
        planned, workspace=tmp_path, environment={}, image="img", mount=varied.mount
    )
    assert argv[argv.index("--hostname") + 1] == "reprocheck-varied"
    assert argv[argv.index("--cpus") + 1] == "2"
    assert "/workspace-varied/build/sub" in argv
    assert any(part.endswith("dst=/workspace-varied/build") for part in argv)


def test_variation_is_docker_only():
    with pytest.raises(ValueError, match="requires the docker backend"):
        SubprocessExecutor(backend="host", variation=variation_for(("tz",)))


def test_set_tree_mtime(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "f.txt").write_text("x")
    count = set_tree_mtime(tmp_path, 1_000_000_000)
    assert count == 2
    assert int((tmp_path / "a" / "f.txt").stat().st_mtime) == 1_000_000_000
    assert int(tmp_path.stat().st_mtime) == 1_000_000_000


def make_manifest(root: Path, files: dict[str, bytes], paths=("out",)):
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return collect_artifacts(root, paths)


def test_binary_strings_show_what_changed_between_runs(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    one = make_manifest(
        a, {"out/bin": b"\x7fELF\x00\x00built at 2026-11-03 12:00:00\x00\x01tail--"}
    )
    two = make_manifest(
        b, {"out/bin": b"\x7fELF\x00\x00built at 2026-11-03 12:00:07\x00\x01tail--"}
    )
    strings_a = capture_binary_strings(a, one)
    strings_b = capture_binary_strings(b, two)
    diffs = compare_artifact_details(one, two, {}, {}, None, None, strings_a, strings_b)
    entry = diffs[0]
    assert entry["string_diff"]["only_in_run_a"] == ["built at 2026-11-03 12:00:00"]
    assert entry["string_diff"]["only_in_run_b"] == ["built at 2026-11-03 12:00:07"]
    causes = analyze_causes(diffs, ecosystem=Ecosystem.RUST)
    assert causes[0]["id"] == "timestamp" and causes[0]["confidence"] == "likely"


def test_text_files_are_left_to_the_text_diff(tmp_path):
    manifest = make_manifest(tmp_path, {"out/a.txt": b"hello world, plain text"})
    assert capture_binary_strings(tmp_path, manifest) == {}


def test_attribution_makes_causes_observed():
    attribution = {
        "control": {"equal": True},
        "factors": {"tz": {"equal": True}, "path": {"equal": False}},
    }
    causes = analyze_causes(
        [{"path": "bin", "kind": "changed"}],
        ecosystem=Ecosystem.GO,
        attribution=attribution,
        variation_factors=("tz", "path"),
    )
    assert [c["id"] for c in causes] == ["path"]
    assert causes[0]["confidence"] == "observed"
    assert "-trimpath" in str(causes[0]["advice"])


def test_a_failed_control_means_inherent_nondeterminism():
    causes = analyze_causes(
        [{"path": "x", "kind": "changed"}],
        attribution={"control": {"equal": False}, "factors": {}},
        variation_factors=("tz",),
    )
    assert causes[0]["id"] == "inherent-nondeterminism"
    assert causes[0]["confidence"] == "observed"


def test_variation_without_attribution_is_only_likely():
    causes = analyze_causes([{"path": "x", "kind": "changed"}], variation_factors=("tz", "path"))
    assert causes[0]["id"] == "environment-dependence"
    assert causes[0]["confidence"] == "likely"


def test_no_single_factor_is_reported_as_an_interaction():
    causes = analyze_causes(
        [{"path": "x", "kind": "changed"}],
        attribution={"control": {"equal": True}, "factors": {"tz": {"equal": True}}},
        variation_factors=("tz",),
    )
    assert causes[0]["id"] == "factor-interaction"


def test_text_evidence_finds_random_values_and_paths():
    differences = [
        {
            "path": "out/info.json",
            "kind": "changed",
            "text_diff": "--- Run A\n+++ Run B\n@@\n-id=1f0e9c2ab34d5e67f8091a2b3c4d5e6f\n"
            "+id=aa0e9c2ab34d5e67f8091a2b3c4d5e6f\n-dir=/workspace/app\n+dir=/workspace-varied/build/app",
        }
    ]
    ids = {c["id"] for c in analyze_causes(differences)}
    assert {"random-value", "embedded-path"} <= ids


def test_archive_timestamp_rule_is_a_timestamp_cause():
    differences = [
        {
            "path": "dist/app.jar",
            "kind": "changed",
            "archive_diff": {"inferred": [{"rule": "timestamp-only", "text": "x"}]},
        }
    ]
    causes = analyze_causes(differences, ecosystem=Ecosystem.JAVA)
    assert causes[0]["id"] == "timestamp"
    assert "outputTimestamp" in str(causes[0]["advice"])


def test_network_and_ml_are_only_possible_causes():
    causes = analyze_causes(
        [{"path": "x", "kind": "changed"}],
        verification_network=True,
        ml_markers=("torch",),
    )
    by_id = {c["id"]: c for c in causes}
    assert by_id["network-at-build"]["confidence"] == "possible"
    assert by_id["ml-nondeterminism"]["confidence"] == "possible"
    assert "unexplained" not in by_id


def test_unexplained_drift_says_so():
    causes = analyze_causes([{"path": "x", "kind": "changed"}], hints=("hint one",))
    assert causes[0]["id"] == "unexplained"
    assert causes[0]["evidence"] == ["hint one"]


def test_no_differences_no_causes():
    assert analyze_causes([]) == []


def test_ml_marker_detection_is_word_bounded():
    assert ml_markers_in(["torch==2.4\nnumpy"]) == ("torch",)
    assert ml_markers_in(["pytorch-lightning, jax-md"]) == ()
    assert ml_markers_in(["scorch", "tensorflow>=2"]) == ("tensorflow",)


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX permission semantics")
def test_baseline_description_matches_pins():
    from reprocheck.verification.variation import baseline_description

    assert baseline_description(("hostname", "mtime"))["mtime"] == "1700000000"
