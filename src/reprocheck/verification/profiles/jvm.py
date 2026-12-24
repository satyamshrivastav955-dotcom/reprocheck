"""JVM profiles: Maven and Gradle.

Both resolve plugins and dependencies while they build, so the single build command
runs with the network enabled.  That is recorded as a limitation rather than hidden:
a network-enabled build cannot claim hermeticity.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from pathlib import Path

from ...models import Ecosystem
from ..planner import (
    AcquisitionPolicy,
    PlannedCommand,
    PlanPhase,
    ProfileError,
    VerificationPlan,
    _command,
)
from ._helpers import CACHE_DIR, RELATIVE_CACHE_DIR, has_file, read_text
from .base import PlanOptions, ProfileSpec, register

MAVEN_IMAGE = "maven:3.9-eclipse-temurin-21"
GRADLE_IMAGE = "gradle:jdk21"

_JVM_HINTS = (
    "jar and war entries carry timestamps unless project.build.outputTimestamp or "
    "SOURCE_DATE_EPOCH is configured",
    "manifest entries such as Build-Jdk and Built-By record the build machine",
    "plugins and dependencies are resolved at build time, and SNAPSHOT or range versions move",
    "archive entry order depends on the filesystem unless the build sorts entries",
)


def _jvm_check_id(plan: VerificationPlan, planned: PlannedCommand) -> str | None:
    return "RC-CMD-001" if planned.phase is PlanPhase.VERIFICATION else None


# --- Maven ----------------------------------------------------------------------------


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _pom_facts(root: Path) -> tuple[str, bool]:
    """Return (packaging, has_modules) from the root pom without resolving anything."""

    text = read_text(root, "pom.xml", limit=2 * 1024 * 1024)
    if text is None:
        raise ProfileError("maven requires a regular pom.xml")
    if "<!ENTITY" in text:
        raise ProfileError("pom.xml declares XML entities; refusing to parse it")
    try:
        project = ElementTree.fromstring(text)  # noqa: S314 - entities rejected above
    except ElementTree.ParseError as error:
        raise ProfileError(f"cannot parse pom.xml: {error}") from error
    packaging = "jar"
    modules = False
    for child in project:
        name = _local_name(child.tag)
        if name == "packaging" and child.text:
            packaging = child.text.strip()
        elif name == "modules":
            modules = True
    return packaging, modules


def _maven_artifacts(root: Path | None) -> tuple[str, ...]:
    if root is None:
        return ("target/*.jar",)
    try:
        packaging, modules = _pom_facts(root)
    except ProfileError:
        return ()
    suffix = {"war": "war", "ear": "ear", "jar": "jar", "bundle": "jar", "maven-plugin": "jar"}
    if modules or packaging == "pom":
        return ("**/target/*.jar",)
    extension = suffix.get(packaging)
    return (f"target/*.{extension}",) if extension else ()


def _maven_plan(root: Path, options: PlanOptions) -> VerificationPlan:
    packaging, modules = _pom_facts(root)
    args = [
        "-B",
        "-ntp",
        f"-Dmaven.repo.local={RELATIVE_CACHE_DIR}/m2",
        "package",
    ]
    if not options.include_tests:
        args.append("-DskipTests")
    limitations = [
        "Maven resolves plugins and dependencies while building, so the build command runs "
        "with the network enabled; the build is not hermetic.",
        "The repository's own mvnw wrapper and .mvn configuration are not executed; the "
        "image's Maven is used.",
    ]
    if modules or packaging == "pom":
        limitations.append(
            "Multi-module project: every module's target/*.jar is compared, so modules that "
            "build no jar simply contribute nothing."
        )
    command = _command(
        "mvn",
        tuple(args),
        phase=PlanPhase.VERIFICATION,
        network_required=True,
        purpose="Build and package the Maven project",
        timeout_seconds=options.timeout,
    )
    return VerificationPlan(
        repository=root,
        profile="maven",
        ecosystem=Ecosystem.JAVA,
        commands=(command,),
        acquisition=AcquisitionPolicy(network_required=False, reason="No separate acquisition."),
        limitations=tuple(limitations),
    )


register(
    ProfileSpec(
        name="maven",
        aliases=("mvn", "java-maven"),
        ecosystem=Ecosystem.JAVA,
        summary="mvn package with the plugin and dependency cache kept in the run workspace",
        image=MAVEN_IMAGE,
        plan=_maven_plan,
        auto_detect=lambda root: has_file(root, "pom.xml"),
        default_artifacts=_maven_artifacts,
        docker_memory="2g",
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into the "
            "container; maven keeps its local repository in the run workspace.",
        ),
        check_id=_jvm_check_id,
        nondeterminism_hints=_JVM_HINTS,
        root_markers=("pom.xml",),
    )
)


# --- Gradle ---------------------------------------------------------------------------

_GRADLE_BUILD_FILES = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")


def _gradle_detected(root: Path) -> bool:
    return any(has_file(root, name) for name in _GRADLE_BUILD_FILES)


def _gradle_plan(root: Path, options: PlanOptions) -> VerificationPlan:
    if not _gradle_detected(root):
        raise ProfileError("gradle requires build.gradle[.kts] or settings.gradle[.kts]")
    wrapper = has_file(root, "gradlew") and has_file(
        root, "gradle/wrapper/gradle-wrapper.properties"
    )
    flags = ("--no-daemon", "--console=plain", "--no-build-cache")
    task = "build" if options.include_tests else "assemble"
    limitations = [
        "Gradle resolves plugins and dependencies while building, so the build command runs "
        "with the network enabled; the build is not hermetic.",
    ]
    if wrapper:
        executable = "sh"
        args: tuple[str, ...] = ("./gradlew", *flags, task)
        limitations.append(
            "The repository's Gradle wrapper downloads its pinned Gradle distribution at build "
            "time."
        )
    else:
        executable = "gradle"
        args = (*flags, task)
        limitations.append(
            "No Gradle wrapper was found; the image's Gradle is used, so the Gradle version is "
            "chosen by the image, not by the repository."
        )
    command = _command(
        executable,
        args,
        phase=PlanPhase.VERIFICATION,
        network_required=True,
        purpose="Build the Gradle project",
        timeout_seconds=options.timeout,
    )
    return VerificationPlan(
        repository=root,
        profile="gradle",
        ecosystem=Ecosystem.JAVA,
        commands=(command,),
        acquisition=AcquisitionPolicy(network_required=False, reason="No separate acquisition."),
        limitations=tuple(limitations),
    )


register(
    ProfileSpec(
        name="gradle",
        aliases=("java-gradle",),
        ecosystem=Ecosystem.JAVA,
        summary="Gradle build (wrapper when present) with its caches kept in the run workspace",
        image=GRADLE_IMAGE,
        plan=_gradle_plan,
        auto_detect=_gradle_detected,
        default_artifacts=lambda root: ("**/build/libs/*.jar",),
        docker_env={
            "GRADLE_USER_HOME": CACHE_DIR + "/gradle",
            "GRADLE_OPTS": "-Dorg.gradle.daemon=false",
        },
        docker_memory="3g",
        docker_limitations=(
            "Host platform environment variables, including PATH, were not forwarded into the "
            "container; gradle keeps GRADLE_USER_HOME in the run workspace.",
        ),
        check_id=_jvm_check_id,
        nondeterminism_hints=_JVM_HINTS,
        root_markers=_GRADLE_BUILD_FILES,
    )
)
