"""Go, Rust, Java, Kotlin, C, C++ and .NET."""

from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Iterable
from typing import Final
from urllib.parse import unquote

from ... import versions
from ..plan import Part, Step
from ..tree import Folder
from .base import BASE_IMAGE, HOME, Language, forced, make_targets, start

# Programs that open a window or take over the terminal cannot show anything here.
_WINDOW: Final = re.compile(
    r"fyne\.io|gioui\.org|/ebiten|go-gl/|raylib|charmbracelet/bubbletea|rivo/tview|"
    r"\b(?:bevy|winit|eframe|egui|iced|gtk4?|tauri|macroquad|ggez|piston\w*|slint|minifb|sdl[23]|"
    r"ratatui|crossterm|termion|cursive)\b|"
    r"Avalonia|MonoGame|Silk\.NET|Terminal\.Gui|OpenTK|"
    r"javax\.swing|java\.awt|javafx|com\.badlogic|"
    r"[<\"](?:SDL\d?|GL|GLFW|X11|gtk|ncurses|curses|conio|windows|allegro5?|SFML|graphics)[./]",
    re.IGNORECASE,
)


# --- Go --------------------------------------------------------------------------------


def go(folder: Folder, hint: str = "") -> Part | None:
    request = versions.go_version(folder)
    match = re.match(r"1\.(\d+)", hint)
    # go.mod names the oldest Go that is enough, and the project's workflow may use a newer one.
    least = _minor(request.version) if request is not None else 0
    if wanted := forced(hint):
        version = wanted
    elif match and int(match[1]) in versions.GO_MINORS and int(match[1]) >= least:
        version = f"1.{match[1]}"
    elif request is not None:
        version = request.version
    else:
        version = f"1.{versions.DEFAULT_GO}"
    part = Part(
        folder=folder.path,
        language="go",
        runtime=f"Go {version}",
        manager="modules",
        # The images of older releases are no longer renewed.
        image=f"golang:{version}-{'trixie' if _minor(version) >= 24 else 'bookworm'}",
        env={"GOTOOLCHAIN": "auto", "GOFLAGS": "-buildvcs=false", "GOPATH": f"{HOME}/go"},
        path=[f"{HOME}/go/bin"],
        notes=[request.note] if request is not None and request.note else [],
        programs=("go",),
    )
    if not folder.first("go.mod", "go.work"):
        part.manager = ""
        programs = folder.top("*.go")
        if not programs:
            return None
        part.steps.append(Step("build", f"go vet {' '.join(programs[:20])}", programs[0]))
        if len(_go_programs(folder, programs)) == 1:
            part.steps.append(
                start(f"go run {' '.join(programs[:20])}", programs[0], advisory=True)
            )
        return part
    if not folder.has("vendor") and folder.first("go.sum"):
        part.steps.append(Step("install", "go mod download", "go.mod"))
    everything = "./..." if folder.first("go.mod") else "$(go list -f '{{.Dir}}/...' -m)"
    part.steps.append(Step("build", f"go build {everything}", "go.mod"))
    if folder.match("*_test.go"):
        part.steps.append(Step("test", f"go test {everything}", "test files"))
        return part
    programs = _go_programs(folder, folder.match("*.go"))
    if folder.first("go.mod") and len({posixpath.dirname(path) for path in programs}) == 1:
        where = posixpath.dirname(programs[0])
        command = f"go run ./{where}" if where else "go run ."
        part.steps.append(start(command, programs[0], advisory=True))
    return part


def _minor(version: str) -> int:
    return int(version.split(".")[1])


# Programs in these folders help the project's own developers.
_HELPERS: Final = re.compile(r"(?:^|/)(?:examples?|_?tools?|scripts?|internal)/")


def _go_programs(folder: Folder, files: list[str]) -> list[str]:
    """Files with a ``main`` function that can be started here."""

    found = []
    for path in files:
        text = folder.text(path) or ""
        if _WINDOW.search(text):
            return []
        if re.search(r"^package main\b", text, re.M) and re.search(r"^func main\(\)", text, re.M):
            if path.startswith("cmd/") or not _HELPERS.search(path):
                found.append(path)
    return found


GO: Final = Language("go", "Go", ("go.mod", "go.work"), (".go",), go, loose=True)


# --- Rust ------------------------------------------------------------------------------


def rust(folder: Folder, hint: str = "") -> Part | None:
    request = versions.rust_version(folder)
    text = (folder.text("Cargo.toml") or "") + (folder.text("build.rs") or "")
    locked = folder.first("Cargo.lock")
    part = Part(
        folder=folder.path,
        language="rust",
        runtime=f"Rust {forced(hint) or (request.version if request else 'stable')}",
        manager="cargo",
        image="rust:1-trixie",
        env={"CARGO_TERM_COLOR": "never", "CARGO_INCREMENTAL": "0"},
        programs=("cargo",),
    )
    if wanted := forced(hint):
        # Stronger than the project's own rust-toolchain file.
        part.env["RUSTUP_TOOLCHAIN"] = wanted
    elif request is None and hint.startswith("nightly"):
        part.runtime = "Rust nightly"
        part.env["RUSTUP_TOOLCHAIN"] = "nightly"
    if re.search(r"prost|tonic|protobuf", text):
        part.packages.append("protobuf-compiler")
    part.steps.append(
        Step(
            "install",
            "cargo fetch --locked" if locked else "cargo fetch",
            locked or "Cargo.toml",
            fallback="cargo fetch" if locked else "",
            warning="Cargo.lock is out of date. Run: cargo update --workspace" if locked else "",
        )
    )
    workspace = " --workspace" if "workspace" in folder.toml("Cargo.toml") else ""
    # Some libraries refuse to be built until people choose one of their features.
    chosen = {
        command: f"cargo {command}{workspace} --all-features" for command in ("build", "test")
    }
    choices = "features" in folder.toml("Cargo.toml") or bool(workspace)
    part.steps.append(
        Step(
            "build",
            f"cargo build{workspace}",
            "Cargo.toml",
            fallback=chosen["build"] if choices else "",
            warning="It builds only with a feature that people choose. "
            f"This worked: {chosen['build']}"
            if choices
            else "",
        )
    )
    if _rust_tests(folder):
        part.steps.append(
            Step(
                "test",
                f"cargo test{workspace}",
                "Cargo.toml",
                fallback=chosen["test"] if choices else "",
            )
        )
    elif folder.first("src/main.rs") and not folder.match("src/bin/*") and "[[bin]]" not in text:
        if not _WINDOW.search(text):
            part.steps.append(start("cargo run", "src/main.rs", advisory=True))
    return part


def _rust_tests(folder: Folder) -> bool:
    return any(
        re.search(r"#\[(?:\w+::)*(?:test|rstest|quickcheck)\b|^\s*///?!?\s*```", text, re.MULTILINE)
        for path in folder.match("*.rs")[:3000]
        if (text := folder.text(path))
    )


RUST: Final = Language("rust", "Rust", ("Cargo.toml",), (".rs",), rust)


# --- Java and Kotlin -------------------------------------------------------------------

_ANDROID: Final = re.compile(
    r"com\.android\.(?:application|library|tools)|android\s*\{|libs\.plugins\.android", re.M
)


def java(folder: Folder, hint: str = "") -> Part | None:
    if folder.first("pom.xml"):
        return _maven(folder, hint)
    if folder.first("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        return _gradle(folder, hint)
    if folder.first("build.sbt"):
        return _sbt(folder, hint)
    return _plain_java(folder)


def _java_version(request: versions.Request | None, hint: str) -> str:
    wanted = forced(hint)
    if wanted:
        return wanted
    # These name the Java that the code is for.  Its own workflow may build it with a newer one.
    least = {"pom.xml", "build.gradle", "build.gradle.kts"}
    if request is not None and request.source not in least | {"the Gradle wrapper version"}:
        return request.version
    number = versions.java_number(hint)
    floor = int(request.version) if request is not None and request.source in least else 0
    if number in versions.JAVA_MAJORS and number is not None and number >= floor:
        return str(number)
    return request.version if request is not None else str(versions.DEFAULT_JAVA)


def _maven(folder: Folder, hint: str) -> Part:
    version = _java_version(versions.maven_version(folder), hint)
    wrapper = folder.first("mvnw") and folder.first(".mvn/wrapper/maven-wrapper.properties")
    maven = "./mvnw" if wrapper else "mvn"
    windows = "mvnw.cmd" if wrapper else "mvn"
    quiet = "-B -ntp"
    text = folder.text("pom.xml") or ""
    goal = "install" if "<modules>" in text else "package"
    part = Part(
        folder=folder.path,
        language="java",
        runtime=f"Java {version}",
        manager="Maven",
        image=f"maven:3.9-eclipse-temurin-{version}",
        # The image sets MAVEN_CONFIG for its own start script; the wrapper reads it too.
        env={"MAVEN_CONFIG": "", "MAVEN_OPTS": "-Djava.awt.headless=true"},
        programs=("java",) if wrapper else ("mvn",),
    )
    part.steps.append(
        Step(
            "build",
            f"{maven} {quiet} {goal} -DskipTests",
            "pom.xml",
            windows=f"{windows} {quiet} {goal} -DskipTests",
            shown=f"{maven} {goal} -DskipTests",
        )
    )
    if folder.match("src/test/*", "*/src/test/*"):
        part.steps.append(
            Step(
                "test",
                f"{maven} {quiet} test",
                "pom.xml",
                windows=f"{windows} {quiet} test",
                shown=f"{maven} test",
            )
        )
    return part


def _gradle(folder: Folder, hint: str) -> Part:
    version = _java_version(versions.gradle_version(folder), hint)
    wrapper = folder.first("gradlew")
    gradle = "./gradlew" if wrapper else "gradle"
    windows = "gradlew.bat" if wrapper else "gradle"
    scripts = [
        folder.text(name) or ""
        for name in folder.match("build.gradle", "build.gradle.kts", "libs.versions.toml")[:80]
    ]
    text = "\n".join(scripts)
    kotlin = "kotlin" in text
    part = Part(
        folder=folder.path,
        language="java",
        runtime=f"Java {version}",
        manager="Gradle",
        image=f"gradle:jdk{version}",
        env={"GRADLE_USER_HOME": f"{HOME}/.gradle", "GRADLE_OPTS": "-Djava.awt.headless=true"},
        programs=("java",) if wrapper else ("gradle",),
    )
    if _ANDROID.search(text):
        part.refusal = "It is an Android project, and the Android SDK is not available here."
        return part
    options = "--no-daemon --console=plain"
    part.steps.append(
        Step(
            "build",
            f"{gradle} {options} assemble",
            "gradlew" if wrapper else "build.gradle",
            windows=f"{windows} {options} assemble",
            shown=f"{gradle} assemble",
        )
    )
    if folder.match("src/*est/*", "*/src/*est/*"):
        task = "allTests" if re.search(r"multiplatform", text) and kotlin else "test"
        part.steps.append(
            Step(
                "test",
                f"{gradle} {options} {task}",
                "gradlew" if wrapper else "build.gradle",
                windows=f"{windows} {options} {task}",
                shown=f"{gradle} {task}",
            )
        )
    return part


def _sbt(folder: Folder, hint: str) -> Part:
    return Part(
        folder=folder.path,
        language="java",
        runtime="Scala",
        manager="sbt",
        image="sbtscala/scala-sbt:eclipse-temurin-21.0.8_9_1.11.7_3.3.7",
        env={"SBT_OPTS": "-Dsbt.color=false -Dsbt.supershell=false"},
        steps=[
            Step("build", "sbt compile", "build.sbt"),
            *([Step("test", "sbt test", "build.sbt")] if folder.match("src/test/*") else []),
        ],
        programs=("sbt",),
    )


def _plain_java(folder: Folder) -> Part | None:
    """Java files without a build tool, as in most first courses."""

    # Below a build file of its own, that file says what the code needs.
    built = {
        path.rpartition("/")[0] + "/"
        for path in folder.match("pom.xml", "build.gradle", "build.gradle.kts")
    }
    files = [
        path
        for path in folder.match("*.java")
        if "module-info" not in path and not path.startswith(tuple(built))
    ]
    if not files:
        return None
    part = Part(
        folder=folder.path,
        language="java",
        runtime=f"Java {versions.DEFAULT_JAVA}",
        manager="",
        image=f"eclipse-temurin:{versions.DEFAULT_JAVA}-jdk",
        programs=("javac",),
    )
    found = "$(find . -name '*.jar' | tr '\\n' ':')" if folder.match("*.jar") else ""
    jars = f' -cp "{found}"' if found else ""
    apart = _java_apart(folder, files)
    part.steps.append(
        Step(
            "build",
            apart
            # The quotes keep names with spaces together.
            or "find . -name '*.java' -printf '\"%p\"\\n' > /tmp/sources "
            f"&& javac -d /tmp/classes{jars} @/tmp/sources",
            files[0],
            windows=f"javac -d %TEMP%\\classes {' '.join(files[:200])}",
            shown=f"javac, {len(files)} file{'s' if len(files) != 1 else ''}",
        )
    )
    programs = _java_programs(folder, files)
    if len(programs) == 1 and not apart:
        path = f'"/tmp/classes:{found}"' if found else "/tmp/classes"
        shown = f"java {programs[0]}"
        command = f"java -cp {path} {programs[0]}"
        part.steps.append(start(command, files[0], shown, advisory=True))
    return part


def _java_apart(folder: Folder, files: list[str]) -> str:
    """How to compile exercises that all have a class named Main, for example."""

    seen: set[str] = set()
    repeated = False
    for path in files:
        text = folder.text(path) or ""
        package = re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.MULTILINE)
        for name in re.findall(
            r"^(?:(?:public|final|abstract|sealed)\s+)*(?:class|interface|enum|record)\s+(\w+)",
            text,
            re.MULTILINE,
        ):
            full = f"{package[1]}.{name}" if package else name
            repeated |= full in seen
            seen.add(full)
    if not repeated or len(files) > 300:
        return ""
    # With its folder as the source path, a file finds the others that it needs.
    return (
        "find . -name '*.java' > /tmp/sources; bad=0; while IFS= read -r file; do "
        'javac -d "$(mktemp -d)" -sourcepath "$(dirname "$file")" "$file" || bad=1; '
        "done < /tmp/sources; exit $bad"
    )


def _java_programs(folder: Folder, files: list[str]) -> list[str]:
    """Classes with a ``main`` method that can be started without arguments."""

    found = []
    for path in files:
        text = folder.text(path) or ""
        if _WINDOW.search(text):
            return []
        if re.search(r"\bstatic\s+(?:final\s+)?void\s+main\s*\(", text):
            package = re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.MULTILINE)
            name = posixpath.basename(path).removesuffix(".java")
            found.append(f"{package[1]}.{name}" if package else name)
    return found


JAVA: Final = Language(
    "java",
    "Java",
    ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
    + ("build.sbt",),
    (".java", ".kt", ".kts", ".scala", ".groovy"),
    java,
    loose=True,
)


# --- .NET ------------------------------------------------------------------------------


def frameworks(folder: Folder) -> list[str]:
    found: list[str] = []
    for path in folder.match("*.csproj", "*.fsproj", "*.vbproj", "Directory.Build.props"):
        for match in re.finditer(
            r"<TargetFrameworks?[^>]*>([^<]+)</TargetFramework", folder.text(path) or ""
        ):
            found += [name.strip() for name in match[1].split(";") if name.strip()]
    return found


def dotnet(folder: Folder, hint: str = "") -> Part | None:
    solutions = folder.top("*.sln", "*.slnx")
    projects = folder.match("*.csproj", "*.fsproj", "*.vbproj")
    if not solutions and not projects:
        return None
    if not projects and folder.match("*.vcxproj"):
        return _visual_studio(folder)
    targets = frameworks(folder)
    request = versions.dotnet_version(folder, targets)
    number = versions.dotnet_version(_Hint(hint)) if hint else None
    chosen = request or number
    version = forced(hint) or (chosen.version if chosen else str(versions.DEFAULT_DOTNET))
    part = Part(
        folder=folder.path,
        language="dotnet",
        runtime=f".NET {version}",
        manager="NuGet",
        image=f"mcr.microsoft.com/dotnet/sdk:{version}.0",
        env={
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_NOLOGO": "1",
            "DOTNET_ROLL_FORWARD": "Major",
            "DOTNET_CLI_HOME": HOME,
            "NUGET_XMLDOC_MODE": "skip",
        },
        notes=[request.note] if request is not None and request.note else [],
        programs=("dotnet",),
    )
    text = "\n".join(folder.text(path) or "" for path in projects)
    classic = targets and all(re.fullmatch(r"net\d{2,3}|v4\.\d.*", name) for name in targets)
    windows = targets and all("-windows" in name for name in targets if name.startswith("net"))
    if classic or windows or re.search(r"<Use(?:WPF|WindowsForms)>\s*true", text, re.IGNORECASE):
        part.refusal = "It is built for Windows only, and the clean room runs Linux."
        return part
    source = solutions[0] if solutions else _main_project(folder, projects)
    alone = len(solutions or projects) == 1 and "/" not in source
    what = "" if alone else f" {source}"
    part.steps += [
        Step("install", f"dotnet restore{what}", source),
        Step("build", f"dotnet build{what} --no-restore", source),
    ]
    if re.search(r"Microsoft\.NET\.Test\.Sdk|xunit|nunit|MSTest|TUnit", text):
        part.steps.append(Step("test", f"dotnet test{what} --no-build", "test projects"))
        return part
    programs = [path for path in projects if _PROGRAM.search(folder.text(path) or "")]
    if len(programs) == 1 and not _WINDOW.search(text):
        named = f" --project {programs[0]}" if "/" in programs[0] or len(projects) > 1 else ""
        part.steps.append(start(f"dotnet run --no-build{named}", programs[0], advisory=True))
    return part


_PROGRAM: Final = re.compile(r"<OutputType>\s*(?:Win)?Exe|Sdk\.(?:Web|Worker)\b", re.IGNORECASE)


def _main_project(folder: Folder, projects: list[str]) -> str:
    """Without a solution: the tests, which also build what they test, or a program."""

    for pattern in (r"Microsoft\.NET\.Test\.Sdk|TUnit", r"<OutputType>\s*(?:Win)?Exe|Sdk\.Web"):
        for path in projects:
            if re.search(pattern, folder.text(path) or "", re.IGNORECASE):
                return path
    return projects[0]


class _Hint:
    """A version from a workflow, in the shape of a project file."""

    def __init__(self, version: str) -> None:
        self.version = version

    def text(self, name: str) -> str | None:
        return f'{{"sdk": {{"version": "{self.version}"}}}}' if name == "global.json" else None


DOTNET: Final = Language(
    "dotnet",
    ".NET",
    ("*.sln", "*.slnx", "*.csproj", "*.fsproj", "global.json"),
    (".cs", ".fs", ".vb"),
    dotnet,
)


# --- C and C++ -------------------------------------------------------------------------


def _prefers_make(folder: Folder) -> bool:
    """Whether people build it with make, although there is a file for CMake too."""

    own = folder.first("GNUmakefile", "Makefile", "makefile")
    readme = folder.first("README.md", "README.rst", "README.txt", "README", "readme.md") or ""
    said = folder.text(readme) or ""
    if own is None or "cmake" in f"{folder.text(own)}{said}".lower():
        return False
    # Nobody but its author writes a GNUmakefile; a Makefile may be left from CMake.
    return own == "GNUmakefile" or bool(
        re.search(r"^[\s$>`]*make\b(?! sure)|`make\b|\bGNU make\b", said, re.M)
    )


def c(folder: Folder, hint: str = "") -> Part | None:
    part = Part(
        folder=folder.path,
        language="c",
        runtime="C++" if folder.match("*.cpp", "*.cc", "*.cxx", "*.hpp") else "C",
        manager="",
        image=BASE_IMAGE,
        env={"CTEST_OUTPUT_ON_FAILURE": "1", "CMAKE_COLOR_DIAGNOSTICS": "OFF"},
    )
    targets = make_targets(folder)
    test = next((name for name in ("test", "check", "tests") if name in targets), None)
    if folder.first("CMakeLists.txt") and not _prefers_make(folder):
        part.manager, part.programs = "CMake", ("cmake",)
        part.packages += ["cmake", "ninja-build"]
        part.steps += [
            Step("build", "cmake -S . -B build", "CMakeLists.txt"),
            Step("build", "cmake --build build --parallel", "CMakeLists.txt"),
        ]
        text = "\n".join(folder.text(path) or "" for path in folder.match("CMakeLists.txt")[:80])
        if re.search(r"\b(?:enable_testing|add_test|include\s*\(\s*CTest|\w+_discover_t)", text):
            part.steps.append(Step("test", "ctest --test-dir build", "CMakeLists.txt"))
    elif folder.first("meson.build"):
        part.manager, part.programs = "Meson", ("meson",)
        part.packages += ["meson", "ninja-build"]
        part.steps += [
            Step("build", "meson setup build", "meson.build"),
            Step("build", "meson compile -C build", "meson.build"),
            Step("test", "meson test -C build", "meson.build"),
        ]
    elif folder.first("configure", "configure.ac", "configure.in", "autogen.sh"):
        part.manager, part.programs = "Autotools", ("make",)
        part.packages += ["autoconf", "automake", "libtool", "pkg-config", "gettext", "autopoint"]
        if not folder.first("configure"):
            script = folder.first("autogen.sh")
            part.steps.append(
                Step(
                    "build",
                    f"NOCONFIGURE=1 ./{script}" if script else "autoreconf --install --force",
                    script or "configure.ac",
                )
            )
        part.steps += [
            Step("build", "./configure", "configure"),
            Step("build", 'make -j"$(nproc)"', "Makefile", shown="make"),
            Step("test", "make check", "Makefile"),
        ]
    elif folder.first("Makefile", "makefile", "GNUmakefile"):
        part.manager, part.programs = "Make", ("make",)
        part.steps.append(Step("build", "make", "Makefile"))
        if test:
            part.steps.append(Step("test", f"make {test}", "Makefile"))
    elif folder.first("SConstruct"):
        part.manager, part.programs = "SCons", ("scons",)
        part.packages.append("scons")
        part.steps.append(Step("build", 'scons -j"$(nproc)"', "SConstruct", shown="scons"))
    elif "ninja" in (folder.text("configure.py") or ""):
        part.manager, part.programs = "Ninja", ("ninja",)
        part.packages.append("ninja-build")
        part.steps += [
            Step("build", "python3 configure.py", "configure.py"),
            Step("build", "ninja", "configure.py"),
        ]
    elif script := folder.first("build.sh", "compile.sh", "make.sh"):
        part.manager, part.programs = "its own script", ("bash",)
        part.steps.append(Step("build", f"bash {script}", script))
    elif folder.top(*_OTHER_BUILD):
        # What the compiler needs to be told is written in a file this tool cannot read.
        return None
    else:
        return _plain_c(folder, part)
    return part


_OTHER_BUILD: Final[tuple[str, ...]] = (
    "configure.py", "build.py", "premake*.lua", "xmake.lua", "wscript", "WORKSPACE*",
    "MODULE.bazel", "BUILD", "BUILD.bazel", "build.zig", "*.pro", "Jamroot*", "nob.c",
    "conanfile.*", "vcpkg.json", "*.cbp", "*.uvprojx", "*.ioc", "platformio.ini", "Makefile.*",
    "*.mk", "*.ino", "build.bat", "tup.config", "Tupfile", "BUILD.gn", "Android.bp",
)  # fmt: skip


# Headers and settings that only Windows programs with Visual Studio use.
_ONLY_WINDOWS: Final = re.compile(
    r"^\s*#\s*include\s*[<\"](?:windows|winsock2?|ws2tcpip|conio|tchar|direct|io|process|atl\w+|"
    r"afx\w*|d3d\w*|d2d1|dxgi\w*|comdef|shlobj\w*|commctrl|psapi|tlhelp32|SDKDDKVer|graphics)\.h",
    re.IGNORECASE | re.MULTILINE,
)


def _visual_studio(folder: Folder) -> Part:
    """Console programs of Visual Studio are often plain C++, which every compiler can build."""

    part = Part(
        folder=folder.path,
        language="dotnet",
        runtime="C++",
        manager="Visual Studio",
        image=BASE_IMAGE,
        programs=("g++",),
    )
    commands: list[str] = []
    count = 0
    outside = ""
    for project in folder.match("*.vcxproj"):
        text = folder.text(project) or ""
        kinds = set(re.findall(r"<ConfigurationType>\s*(\w+)", text))
        inside = posixpath.dirname(project)
        files = [
            posixpath.normpath(posixpath.join(inside, unquote(name).replace("\\", "/")))
            for name in re.findall(r"<ClCompile\s+Include=\"([^\"]+)\"", text)
        ]
        special = kinds - {"Application"} or re.search(
            r"<SubSystem>\s*Windows|<ProjectReference|<PackageReference|packages\.config", text
        )
        for name in files:
            # "../../Downloads/homework/main.cpp" exists on one computer only.
            if posixpath.normpath(posixpath.join(folder.path, name)).startswith("../"):
                outside = outside or f"{project} needs a file from outside the project: {name}"
        if special or any(name.startswith("../") or "$(" in name for name in files):
            commands = []
            break
        if files:
            commands.append(_compile("g++", f"/tmp/program{len(commands) + 1}", files))
            count += len(files)
    sources = folder.match("*.c", "*.cpp", "*.cc", "*.cxx", "*.h", "*.hpp")
    if not commands or any(_ONLY_WINDOWS.search(folder.text(path) or "") for path in sources):
        part.refusal = "It is a C++ project for Visual Studio, and the clean room runs Linux."
        if outside:
            part.refusal = outside + "."
        return part
    shown = f"g++, {count} file{'s' if count != 1 else ''}"
    source = folder.match("*.vcxproj")[0]
    part.steps.append(Step("build", " && ".join(commands), source, shown=shown))
    part.notes.append("It was built with g++ and not with Visual Studio.")
    return part


def _compile(compiler: str, output: str, files: list[str], folders: Iterable[str] = ()) -> str:
    """The command for one program, whose files may have a space in their names."""

    # The name of a file must not look like an option.
    names = " ".join(shlex.quote(f"./{name}" if name[0] == "-" else name) for name in files)
    include = "".join(f" -I {shlex.quote(name)}" for name in folders)
    return f"{compiler}{include} -o {output} {names} -lm -pthread"


def _plain_c(folder: Folder, part: Part) -> Part | None:
    """C files without a build tool: one program, or one program per file."""

    files = [path for path in folder.match("*.c", "*.cpp", "*.cc", "*.cxx") if "/" not in path]
    if not files:
        return _nested_c(folder, part)
    mains = [p for p in files if _MAIN.search(folder.text(p) or "")]
    cpp = part.runtime == "C++"
    compiler = "g++" if cpp else "gcc"
    part.programs = (compiler,)
    if len(mains) == 1:
        command = _compile(compiler, "/tmp/program", files)
        part.steps.append(Step("build", command, mains[0], shown=f"{compiler} {' '.join(files)}"))
        texts = [folder.text(path) or "" for path in files]
        plain = re.search(r"\bmain\s*\(\s*(?:void)?\s*\)", folder.text(mains[0]) or "")
        if plain and not any(_WINDOW.search(text) for text in texts):
            part.steps.append(start("/tmp/program", mains[0], "the program", advisory=True))
        return part
    _each(part, compiler, [([name], name in mains) for name in files])
    return part


_MAIN: Final = re.compile(r"\bmain\s*\(")


def _each(
    part: Part,
    compiler: str,
    programs: list[tuple[list[str], bool]],
    folders: Iterable[str] = (),
) -> None:
    """One step that builds several programs, and files that belong to none."""

    commands = []
    include = "".join(f" -I {shlex.quote(name)}" for name in folders)
    for number, (files, whole) in enumerate(programs[:60], 1):
        if whole:
            commands.append(_compile(compiler, f"/tmp/program{number}", files, folders))
        else:
            names = " ".join(shlex.quote(name) for name in files)
            commands.append(f"{compiler}{include} -fsyntax-only {names}")
    count = sum(len(files) for files, _ in programs[:60])
    shown = f"{compiler}, {count} file{'s' if count != 1 else ''}"
    part.steps.append(Step("build", " && ".join(commands), programs[0][0][0], shown=shown))


def _nested_c(folder: Folder, part: Part) -> Part | None:
    """Files in folders: one program for all of them, or exercises in a folder each."""

    files = [
        path for path in folder.match("*.c", "*.cpp", "*.cc", "*.cxx") if not _NOT_OURS.search(path)
    ]
    if not files:
        return None
    compiler = "g++" if part.runtime == "C++" else "gcc"
    part.programs = (compiler,)
    mains = {path for path in files if _MAIN.search(folder.text(path) or "")}
    headers = sorted({posixpath.dirname(path) or "." for path in folder.match("*.h", "*.hpp")})
    if len(mains) == 1:
        command = _compile(compiler, "/tmp/program", files, headers)
        count = f"{len(files)} file{'s' if len(files) != 1 else ''}"
        part.steps.append(Step("build", command, next(iter(mains)), shown=f"{compiler}, {count}"))
        return part
    programs: list[tuple[list[str], bool]] = []
    for place in dict.fromkeys(posixpath.dirname(path) for path in files):
        here = [path for path in files if posixpath.dirname(path) == place]
        if len(mains & set(here)) == 1:
            programs.append((here, True))
        else:
            programs += [([path], path in mains) for path in here]
    _each(part, compiler, programs, headers)
    return part


_NOT_OURS: Final = re.compile(
    r"(?:^|/)(?:vendor|third_party|thirdparty|external|extern|deps|node_modules|build|\.\w[^/]*)/"
)


C: Final = Language(
    "c",
    "C and C++",
    ("CMakeLists.txt", "meson.build", "configure.ac", "configure", "autogen.sh"),
    (".c", ".cpp", ".cc", ".cxx", ".h", ".hpp"),
    c,
    loose=True,
)

__all__ = ["C", "DOTNET", "GO", "JAVA", "RUST"]
