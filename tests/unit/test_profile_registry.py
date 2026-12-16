"""The profile registry: auto-detection, planning for every ecosystem, and artifact defaults."""

import json
from pathlib import Path

import pytest

from reprocheck.verification import ProfileError, plan_verification
from reprocheck.verification.executor import (
    docker_image_for_plan,
    docker_memory_for_plan,
)
from reprocheck.verification.planner import PlanPhase, default_artifacts, select_artifacts
from reprocheck.verification.profiles import all_profiles, get_profile, resolve_name

FIXTURES = Path(__file__).resolve().parents[2] / "examples" / "profiles"


def write(root: Path, name: str, content: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def argv_phases(plan):
    return [(item.phase, item.argv, item.network_required) for item in plan.commands]


def test_every_profile_has_unique_names_and_an_image():
    names = [name for spec in all_profiles() for name in (spec.name, *spec.aliases)]
    assert len(names) == len(set(names))
    assert {spec.name for spec in all_profiles()} >= {
        "python-uv",
        "python-pip-editable",
        "python-build",
        "node-npm",
        "node-pnpm",
        "node-yarn",
        "rust-cargo",
        "go",
        "maven",
        "gradle",
        "generic",
        "make",
    }
    assert all(spec.image for spec in all_profiles())


def test_aliases_resolve_case_insensitively():
    assert resolve_name("RUST") == "rust-cargo"
    assert resolve_name("python") == "python-uv"
    assert resolve_name("nope") is None
    assert get_profile(None) is None


def test_rust_plan_is_locked_and_offline_after_fetch():
    plan = plan_verification(FIXTURES / "rust-clean")
    assert plan.profile == "rust-cargo"
    assert argv_phases(plan) == [
        (PlanPhase.ACQUISITION, ("cargo", "fetch", "--locked"), True),
        (PlanPhase.VERIFICATION, ("cargo", "build", "--release", "--locked", "--offline"), False),
        (PlanPhase.VERIFICATION, ("cargo", "test", "--locked", "--offline"), False),
    ]
    assert default_artifacts(None, FIXTURES / "rust-clean") == ("target/release/hello-clean",)


def test_rust_requires_a_lockfile(tmp_path):
    write(tmp_path, "Cargo.toml", '[package]\nname = "x"\nversion = "0.1.0"\n')
    with pytest.raises(ProfileError, match="Cargo.lock"):
        plan_verification(tmp_path, profile="rust")


def test_rust_library_artifact_and_toolchain_pin(tmp_path):
    write(tmp_path, "Cargo.toml", '[package]\nname = "my-lib"\nversion = "0.1.0"\n')
    write(tmp_path, "Cargo.lock", "version = 4\n")
    write(tmp_path, "src/lib.rs", "pub fn f() {}\n")
    write(tmp_path, "rust-toolchain.toml", '[toolchain]\nchannel = "1.80.0"\n')
    plan = plan_verification(tmp_path)
    assert default_artifacts("rust-cargo", tmp_path) == ("target/release/libmy_lib.rlib",)
    assert [item.network_required for item in plan.commands] == [True, True, True]
    assert any("rust-toolchain" in text for text in plan.limitations)


def test_rust_bins_from_src_bin(tmp_path):
    write(tmp_path, "Cargo.toml", '[package]\nname = "tool"\nversion = "0.1.0"\n')
    write(tmp_path, "Cargo.lock", "version = 4\n")
    write(tmp_path, "src/main.rs", "fn main() {}\n")
    write(tmp_path, "src/bin/extra.rs", "fn main() {}\n")
    assert default_artifacts("rust-cargo", tmp_path) == (
        "target/release/tool",
        "target/release/extra",
    )


def test_go_plan_downloads_then_builds_offline():
    plan = plan_verification(FIXTURES / "go-clean")
    assert plan.profile == "go"
    assert argv_phases(plan)[0] == (PlanPhase.ACQUISITION, ("go", "mod", "download"), True)
    assert argv_phases(plan)[1][1] == ("go", "build", "-o", ".reprocheck-out/", "./...")
    assert argv_phases(plan)[1][2] is False
    assert default_artifacts("go") == (".reprocheck-out",)


def test_maven_artifacts_follow_packaging(tmp_path):
    write(
        tmp_path,
        "pom.xml",
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><packaging>war</packaging></project>',
    )
    assert default_artifacts("maven", tmp_path) == ("target/*.war",)
    plan = plan_verification(tmp_path)
    assert plan.profile == "maven"
    assert plan.commands[0].network_required is True
    assert "-Dmaven.repo.local=.reprocheck-cache/m2" in plan.commands[0].argv
    assert docker_memory_for_plan(plan, "512m") == "2g"
    assert docker_memory_for_plan(plan, "1g") == "1g"


def test_maven_multi_module_globs_every_module(tmp_path):
    write(
        tmp_path,
        "pom.xml",
        "<project><packaging>pom</packaging><modules><module>a</module></modules></project>",
    )
    assert default_artifacts("maven", tmp_path) == ("**/target/*.jar",)


def test_maven_rejects_entities(tmp_path):
    write(tmp_path, "pom.xml", '<!DOCTYPE p [<!ENTITY x "y">]><project/>')
    with pytest.raises(ProfileError, match="entities"):
        plan_verification(tmp_path, profile="maven")


def test_gradle_uses_wrapper_when_present(tmp_path):
    write(tmp_path, "build.gradle", "plugins { id 'java' }\n")
    write(tmp_path, "gradlew", "#!/bin/sh\n")
    write(tmp_path, "gradle/wrapper/gradle-wrapper.properties", "distributionUrl=x\n")
    plan = plan_verification(tmp_path)
    assert plan.profile == "gradle"
    assert plan.commands[0].argv[:2] == ("sh", "./gradlew")
    assert "build" in plan.commands[0].argv
    assert default_artifacts("gradle", tmp_path) == ("**/build/libs/*.jar",)


def test_gradle_without_wrapper_uses_image_gradle(tmp_path):
    write(tmp_path, "settings.gradle.kts", 'rootProject.name = "x"\n')
    plan = plan_verification(tmp_path, include_tests=False)
    assert plan.commands[0].argv[0] == "gradle"
    assert plan.commands[0].argv[-1] == "assemble"
    assert any("No Gradle wrapper" in text for text in plan.limitations)


@pytest.mark.parametrize(
    ("manager", "profile", "install"),
    [
        ("pnpm", "node-pnpm", ("corepack", "pnpm", "install", "--frozen-lockfile")),
        ("yarn", "node-yarn", ("corepack", "yarn", "install", "--frozen-lockfile")),
        ("npm", "node-npm", ("npm", "ci")),
    ],
)
def test_node_managers_are_detected_from_their_lockfile(manager, profile, install):
    plan = plan_verification(FIXTURES / f"node-{manager}-clean")
    assert plan.profile == profile
    assert plan.commands[0].argv == install
    assert plan.commands[0].phase is PlanPhase.ACQUISITION
    assert default_artifacts(None, FIXTURES / f"node-{manager}-clean") == ("dist",)


def test_yarn_berry_uses_immutable_installs(tmp_path):
    write(tmp_path, "package.json", json.dumps({"name": "x", "packageManager": "yarn@4.5.0"}))
    write(tmp_path, "yarn.lock", "__metadata:\n  version: 8\n")
    plan = plan_verification(tmp_path)
    assert plan.commands[0].argv[-1] == "--immutable"
    assert not any("packageManager" in text for text in plan.limitations)


def test_node_artifacts_skip_committed_source_directories(tmp_path):
    write(
        tmp_path,
        "package.json",
        json.dumps({"name": "x", "main": "./lib/index.js", "module": "esm/index.js"}),
    )
    write(tmp_path, "lib/index.js", "// committed source\n")
    assert default_artifacts("node-npm", tmp_path) == ("esm",)


def test_ambiguous_lockfiles_are_an_error_not_a_guess(tmp_path):
    write(tmp_path, "package.json", "{}")
    write(tmp_path, "package-lock.json", "{}")
    write(tmp_path, "yarn.lock", "")
    with pytest.raises(ProfileError, match="ambiguous"):
        plan_verification(tmp_path)


def test_nested_projects_are_pointed_out(tmp_path):
    write(tmp_path, "service/go.mod", "module x\n")
    with pytest.raises(ProfileError, match="service"):
        plan_verification(tmp_path)


def test_unknown_profile_is_rejected(tmp_path):
    with pytest.raises(ProfileError, match="unknown verification profile"):
        plan_verification(tmp_path, profile="cobol")


def test_explicit_only_profiles_are_never_selected_implicitly(tmp_path):
    write(tmp_path, "Makefile", "all:\n\ttrue\n")
    write(tmp_path, "reprocheck.toml", "[generic]\n")
    with pytest.raises(ProfileError, match="no recognized safe profile"):
        plan_verification(tmp_path)


def test_make_profile_runs_the_default_target(tmp_path):
    write(tmp_path, "Makefile", "all:\n\ttrue\n")
    plan = plan_verification(tmp_path, profile="make")
    assert plan.commands[0].argv == ("make",)
    assert plan.commands[0].network_required is False
    assert docker_image_for_plan(plan).startswith("gcc:")
    assert select_artifacts("make", ()) == ()


GENERIC = """\
[generic]
image = "alpine:3.20"
memory = "256m"
artifacts = ["out/app"]

[[generic.commands]]
argv = ["sh", "-c", "echo hi > out/app"]
env = { A = "b" }

[[generic.commands]]
argv = ["true"]
phase = "acquisition"
"""


def test_generic_requires_acquisition_before_verification(tmp_path):
    write(tmp_path, "reprocheck.toml", GENERIC)
    with pytest.raises(ProfileError, match="acquisition commands must precede"):
        plan_verification(tmp_path, profile="generic")


def test_generic_plan_carries_image_memory_env_and_artifacts(tmp_path):
    write(
        tmp_path,
        "reprocheck.toml",
        GENERIC.replace('phase = "acquisition"', 'phase = "verification"'),
    )
    plan = plan_verification(tmp_path, profile="generic")
    assert docker_image_for_plan(plan) == "alpine:3.20"
    assert docker_memory_for_plan(plan, "512m") == "256m"
    assert dict(plan.commands[0].command.env) == {"A": "b"}
    assert select_artifacts("generic", (), tmp_path) == ("out/app",)
    assert any("not from a built-in profile" in text for text in plan.limitations)


@pytest.mark.parametrize(
    "body",
    [
        "[generic]\n",
        "[generic]\n[[generic.commands]]\nargv = []\n",
        '[generic]\n[[generic.commands]]\nargv = ["a"]\nphase = "deploy"\n',
        '[generic]\n[[generic.commands]]\nargv = ["a"]\nunknown = 1\n',
        '[generic]\n[[generic.commands]]\nargv = ["a"]\nenv = { "bad name" = "x" }\n',
        '[generic]\nimage = "-rm -rf"\n[[generic.commands]]\nargv = ["a"]\n',
        '[generic]\nmemory = "lots"\n[[generic.commands]]\nargv = ["a"]\n',
        '[generic]\n[[generic.commands]]\nargv = ["a"]\ntimeout_seconds = 0\n',
        '[generic]\n[[generic.commands]]\nargv = ["a"]\nphase = "acquisition"\n',
        "[other]\n",
    ],
)
def test_generic_rejects_malformed_declarations(tmp_path, body):
    write(tmp_path, "reprocheck.toml", body)
    with pytest.raises(ProfileError):
        plan_verification(tmp_path, profile="generic")


def test_generic_without_config_explains_the_format(tmp_path):
    with pytest.raises(ProfileError, match="reprocheck.toml"):
        plan_verification(tmp_path, profile="generic")
