"""The clean room uses the language version the project asks for."""

import json
from pathlib import Path

import pytest

from worksthere.verification.executor import docker_image_for_plan
from worksthere.verification.planner import plan_verification
from worksthere.verification.runtimes import (
    go_runtime,
    gradle_runtime,
    maven_runtime,
    node_runtime,
    python_runtime,
    rust_runtime,
)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def requires(value: str) -> dict[str, str]:
    return {"pyproject.toml": f'[project]\nname="p"\nversion="1"\nrequires-python="{value}"\n'}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({".python-version": "3.11\n"}, "3.11"),
        ({".python-version": "# team pin\n3.10.4\n"}, "3.10"),
        ({".python-version": "cpython-3.13.1\n"}, "3.13"),
        ({"runtime.txt": "python-3.9.18\n"}, "3.9"),
        ({".tool-versions": "nodejs 20\npython 3.14.0\n"}, "3.14"),
        # The default is kept whenever the project allows it.
        (requires(">=3.9"), "3.12"),
        (requires(">=3.9,<3.12"), "3.11"),
        (requires(">=3.13"), "3.13"),
        (requires(">3.12.3"), "3.12"),
        (requires("<=3.10"), "3.10"),
        (requires("==3.11.*"), "3.11"),
        (requires("~=3.10.2"), "3.10"),
        (requires("~=3.9"), "3.12"),
        (requires(">=3.10,!=3.12.*"), "3.13"),
        ({"pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.13"\n'}, "3.13"),
        ({"setup.cfg": "[options]\npython_requires = <3.10\n"}, "3.9"),
    ],
)
def test_python(tmp_path: Path, files: dict[str, str], expected: str) -> None:
    runtime = python_runtime(write(tmp_path, files))
    assert runtime is not None and runtime.version == expected
    assert runtime.image.startswith(f"ghcr.io/astral-sh/uv:python{expected}-")


def test_python_without_a_usable_request(tmp_path: Path) -> None:
    assert python_runtime(tmp_path) is None
    assert python_runtime(write(tmp_path, {".python-version": "pypy3.10\n"})) is None
    assert python_runtime(write(tmp_path, requires("<3"))) is None


def test_unknown_versions_fall_back_and_say_so(tmp_path: Path) -> None:
    runtime = python_runtime(write(tmp_path, {".python-version": "3.99\n"}))
    assert runtime is not None and runtime.version == "3.15" and "3.99" in (runtime.note or "")
    assert runtime.image.endswith("trixie-slim")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({".nvmrc": "v20.11.0\n"}, "20"),
        ({".nvmrc": "lts/hydrogen\n"}, "18"),
        ({".node-version": "24\n"}, "24"),
        ({".nvmrc": "19\n"}, "20"),
        ({"package.json": {"volta": {"node": "18.2.0"}}}, "18"),
        ({"package.json": {"engines": {"node": ">=18"}}}, "22"),
        ({"package.json": {"engines": {"node": ">=22.13.0"}}}, "22"),
        ({"package.json": {"engines": {"node": "^20.1 || ^24"}}}, "24"),
        ({"package.json": {"engines": {"node": "18.x"}}}, "18"),
        ({"package.json": {"engines": {"node": ">=16 <21"}}}, "20"),
        ({"package.json": {"engines": {"node": "16 - 18"}}}, "18"),
        ({"package.json": {"engines": {"node": ">22"}}}, "24"),
        ({"package.json": {"engines": {"node": "*"}}}, "22"),
    ],
)
def test_node(tmp_path: Path, files: dict[str, object], expected: str) -> None:
    runtime = node_runtime(
        write(
            tmp_path,
            {
                name: text if isinstance(text, str) else json.dumps(text)
                for name, text in files.items()
            },
        )
    )
    assert runtime is not None and runtime.image == f"node:{expected}-slim"


@pytest.mark.parametrize("text", ["lts/*", "node", "latest"])
def test_node_floating_names_keep_the_default(tmp_path: Path, text: str) -> None:
    assert node_runtime(write(tmp_path, {".nvmrc": text + "\n"})) is None


@pytest.mark.parametrize(
    ("module", "image"),
    [
        ("module x\n\ngo 1.25.1\n", "golang:1.25-bookworm"),
        ("module x\n\ngo 1.24\n\ntoolchain go1.26.2\n", "golang:1.26-bookworm"),
        ("module x\n\ngo 1.13\n", None),
        ("module x\n", None),
    ],
)
def test_go(tmp_path: Path, module: str, image: str | None) -> None:
    runtime = go_runtime(write(tmp_path, {"go.mod": module}))
    assert (runtime.image if runtime else None) == image


def test_rust_reports_the_pinned_channel(tmp_path: Path) -> None:
    write(tmp_path, {"rust-toolchain.toml": '[toolchain]\nchannel = "1.85.0"\n'})
    runtime = rust_runtime(tmp_path)
    assert runtime is not None and runtime.describe() == "Rust 1.85.0, from rust-toolchain.toml"


def pom(level: str) -> str:
    return (
        '<project xmlns="http://maven.apache.org/POM/4.0.0"><properties>'
        f"<maven.compiler.release>{level}</maven.compiler.release></properties></project>"
    )


@pytest.mark.parametrize(
    ("files", "major"),
    [
        ({"pom.xml": pom("1.8")}, "21"),
        ({"pom.xml": pom("25")}, "25"),
        ({"pom.xml": pom("7")}, "11"),
        ({"pom.xml": pom("8"), ".java-version": "temurin-17.0.2\n"}, "17"),
        ({"pom.xml": pom("8"), ".java-version": "1.8\n"}, "8"),
        ({"pom.xml": pom("8"), ".sdkmanrc": "java=11.0.20-tem\n"}, "11"),
    ],
)
def test_maven(tmp_path: Path, files: dict[str, str], major: str) -> None:
    runtime = maven_runtime(write(tmp_path, files))
    assert runtime is not None and runtime.image == f"maven:3.9-eclipse-temurin-{major}"


@pytest.mark.parametrize(
    ("gradle", "toolchain", "major"),
    [
        ("9.2", None, "21"),
        ("8.4", None, "17"),
        ("7.6.1", None, "17"),
        ("6.9", None, "11"),
        ("4.10.3", None, "8"),
        ("9.2", "25", "25"),
        ("8.10", "17", "17"),
        ("8.4", "21", "17"),
    ],
)
def test_gradle_never_gets_a_jdk_it_cannot_run_on(
    tmp_path: Path, gradle: str, toolchain: str | None, major: str
) -> None:
    write(
        tmp_path,
        {
            "gradle/wrapper/gradle-wrapper.properties": "distributionUrl=https\\://services."
            f"gradle.org/distributions/gradle-{gradle}-bin.zip\n",
            "build.gradle.kts": f"kotlin {{ jvmToolchain({toolchain}) }}\n" if toolchain else "",
        },
    )
    runtime = gradle_runtime(tmp_path)
    assert runtime is not None and runtime.image == f"gradle:jdk{major}"
    assert bool(runtime.note) == (toolchain is not None and toolchain != major)


def test_the_plan_uses_the_requested_image_and_reports_why(tmp_path: Path) -> None:
    write(tmp_path, {"package.json": "{}", "package-lock.json": "{}", ".nvmrc": "20\n"})
    plan = plan_verification(tmp_path)
    assert docker_image_for_plan(plan) == "node:20-slim"
    assert plan.runtime == "Node 20, from .nvmrc"


def test_an_exact_python_patch_uses_the_image_instead_of_a_download(tmp_path: Path) -> None:
    write(tmp_path, {**requires(">=3.11"), "uv.lock": "", ".python-version": "3.11.4\n"})
    write(tmp_path, {"tests/test_x.py": "def test_x(): pass\n"})
    plan = plan_verification(tmp_path)
    assert [item.argv[:4] for item in plan.commands] == [
        ("uv", "sync", "--locked", "--python"),
        ("uv", "run", "--no-sync", "--python"),
    ]
    assert docker_image_for_plan(plan).endswith("python3.11-bookworm-slim")
    assert any("exact patch" in text for text in plan.limitations)
