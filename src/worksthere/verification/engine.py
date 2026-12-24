"""Where commands run: a container engine, or this computer with an empty home.

Docker is used when present, else Podman.  With neither, a person can choose
``--local``: the project runs from a temporary folder with an empty home, a minimal
environment and none of the project's own tools on ``PATH``.  That catches missing
files and undeclared dependencies, but not differences between computers.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Final

from .workspace import retry_after_making_writable

ENGINES: Final[tuple[str, ...]] = ("docker", "podman")

LOCAL_LIMITATION: Final[str] = (
    "Ran on this computer from a temporary folder with an empty home. This cannot catch "
    "differences in operating system, installed tools or system libraries."
)

# Podman finds its images and its virtual machine through these.
_PODMAN_NAMES: Final[tuple[str, ...]] = (
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "APPDATA",
    "LOCALAPPDATA",
)
# These would point the engine at another computer, where our folder does not exist.
_REMOTE_NAMES: Final[frozenset[str]] = frozenset(
    {"DOCKER_HOST", "DOCKER_CONTEXT", "CONTAINER_HOST", "CONTAINER_CONNECTION"}
)
# Facts about the computer that build tools need; none identifies the person.
_SYSTEM_NAMES: Final[tuple[str, ...]] = (
    "COMSPEC",
    "JAVA_HOME",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "PROCESSOR_ARCHITECTURE",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "SYSTEMDRIVE",
    "WINDIR",
)


def refuse_planted_programs() -> None:
    """Stop Windows from preferring programs in the current directory.

    This tool is meant to be started inside folders nobody has checked yet, and a
    ``docker.exe`` lying in one would otherwise run instead of the real one.
    """

    if os.name == "nt":
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"


def container_engine() -> str | None:
    """The first installed container engine, or ``None``."""

    return next((name for name in ENGINES if shutil.which(name)), None)


def is_podman(executable: str) -> bool:
    return Path(executable).stem.lower() == "podman"


def engine_image(executable: str, reference: str) -> str:
    """Spell an image the way the engine needs it.

    Docker assumes Docker Hub.  Podman refuses to guess a registry when it cannot ask,
    and lists image IDs without the ``sha256:`` prefix.
    """

    if not is_podman(executable):
        return reference
    if reference.startswith("sha256:"):
        return reference.removeprefix("sha256:")
    first, slash, _ = reference.partition("/")
    if slash and ("." in first or ":" in first or first == "localhost"):
        return reference
    return "docker.io/" + (reference if slash else "library/" + reference)


def engine_environment(executable: str) -> dict[str, str]:
    """Extra variables for the engine's own process, never for the container.

    ``USERPROFILE`` is where Windows programs look for what ``HOME`` holds elsewhere,
    such as which local engine Docker is set to use.
    """

    names = ("USERPROFILE", *(_PODMAN_NAMES if is_podman(executable) else ()))
    return {name: os.environ[name] for name in names if name in os.environ}


@lru_cache(maxsize=8)
def container_user(executable: str) -> str | None:
    """The user a container must have to work in a folder of this computer.

    On Linux, Docker shows files with their real owner, and root without capabilities may
    not open the folder of somebody else.  Podman, Docker without root and Docker Desktop
    translate the owner themselves, so there root is right.
    """

    if sys.platform != "linux" or is_podman(executable) or os.getuid() == 0:
        return None
    try:
        done = subprocess.run(
            [executable, "info", "--format", "{{.OperatingSystem}} {{.SecurityOptions}}"],
            env={k: v for k, v in os.environ.items() if k.upper() not in _REMOTE_NAMES},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode or "Docker Desktop" in done.stdout or "rootless" in done.stdout:
        return None
    return f"{os.getuid()}:{os.getgid()}"


def pull_image(executable: str, reference: str) -> int:
    """Download an image with the same local engine that will run it."""

    environment = {k: v for k, v in os.environ.items() if k.upper() not in _REMOTE_NAMES}
    argv = [executable, "pull", engine_image(executable, reference)]
    return subprocess.run(argv, env=environment, check=False).returncode


def pull_command(executable: str, reference: str) -> str:
    return f"{Path(executable).stem} pull {engine_image(executable, reference)}"


# --- this computer ---------------------------------------------------------------------


def _toolchain_homes(home: Path) -> dict[str, Path]:
    """Installed language toolchains that are normally found through the home folder."""

    if os.name == "nt":
        roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return {
            "PYENV_ROOT": home / ".pyenv" / "pyenv-win",
            "RUSTUP_HOME": home / ".rustup",
            "UV_PYTHON_INSTALL_DIR": roaming / "uv" / "python",
            "VOLTA_HOME": local / "Volta",
        }
    share = home / ".local" / "share"
    return {
        "ASDF_DATA_DIR": home / ".asdf",
        "MISE_DATA_DIR": share / "mise",
        "PYENV_ROOT": home / ".pyenv",
        "RUSTUP_HOME": home / ".rustup",
        "UV_PYTHON_INSTALL_DIR": share / "uv" / "python",
        "VOLTA_HOME": home / ".volta",
    }


def clean_path(value: str, project: Path) -> str:
    """Drop the project's own tools and any active virtual environment from ``PATH``.

    An activated environment holds packages the project never declared, which is
    exactly what a clean run has to notice.
    """

    excluded = [project]
    for name in ("VIRTUAL_ENV", "CONDA_PREFIX"):
        active = os.environ.get(name)
        # The base conda environment is an ordinary Python installation.
        if active and not (name == "CONDA_PREFIX" and (Path(active) / "condabin").is_dir()):
            excluded.append(Path(active))
    kept = []
    for entry in value.split(os.pathsep):
        path = Path(entry.strip('"'))
        if not path.is_absolute():
            continue
        if any(path == root or root in path.parents for root in excluded):
            continue
        kept.append(entry)
    return os.pathsep.join(kept)


def installs_with_pip(commands: Iterable[tuple[str, ...]]) -> bool:
    """Whether any command would install into whichever Python happens to run it."""

    return any(
        argv[0] in {"pip", "pip3"}
        or (argv[0] in {"python", "python3"} and argv[1:3] == ("-m", "pip"))
        for argv in commands
    )


@dataclass
class LocalHome:
    """An empty home folder and the variables that point programs at it."""

    path: Path
    environment: dict[str, str]
    warnings: list[str] = field(default_factory=list)

    def use_virtualenv(self, launch: Mapping[str, str], timeout: float = 120.0) -> str | None:
        """Put a fresh virtual environment first on ``PATH``; return an error or ``None``.

        Plain pip installs into whichever Python runs it.  Without this, checking a
        project would change the person's own Python installation.
        """

        environment = {**launch, **self.environment}
        python = shutil.which("python3", path=environment["PATH"]) if os.name != "nt" else None
        python = python or shutil.which("python", path=environment["PATH"])
        if python is None:
            return "Python was not found on this computer."
        target = self.path / "venv"
        try:
            completed = subprocess.run(
                [python, "-m", "venv", str(target)],
                cwd=self.path,
                env=environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"A virtual environment could not be created: {type(error).__name__}."
        if completed.returncode != 0:
            return "A virtual environment could not be created with this computer's Python."
        programs = target / ("Scripts" if os.name == "nt" else "bin")
        self.environment["PATH"] = str(programs) + os.pathsep + environment["PATH"]
        self.environment["VIRTUAL_ENV"] = str(target)
        return None


@contextmanager
def local_home(project: Path, launch: Mapping[str, str]) -> Iterator[LocalHome]:
    """Create an empty home for one run and remove it afterwards."""

    root = Path(tempfile.mkdtemp(prefix="worksthere-home-")).resolve()
    environment = {name: os.environ[name] for name in _SYSTEM_NAMES if name in os.environ}
    for name, location in _toolchain_homes(Path.home()).items():
        if name in os.environ:
            environment[name] = os.environ[name]
        elif location.is_dir():
            environment[name] = str(location)
    environment["HOME"] = str(root)
    if os.name == "nt":
        roaming, local = root / "AppData" / "Roaming", root / "AppData" / "Local"
        for folder in (roaming, local):
            folder.mkdir(parents=True)
        environment.update(
            {"USERPROFILE": str(root), "APPDATA": str(roaming), "LOCALAPPDATA": str(local)}
        )
    environment["PATH"] = clean_path(launch.get("PATH", os.defpath), project)
    home = LocalHome(root, environment)
    try:
        yield home
    finally:
        try:
            shutil.rmtree(root, onexc=retry_after_making_writable)
        except OSError:
            home.warnings.append(
                f"The temporary folder {root.name} could not be removed completely."
            )


__all__ = [
    "ENGINES",
    "LOCAL_LIMITATION",
    "LocalHome",
    "clean_path",
    "container_engine",
    "container_user",
    "engine_environment",
    "engine_image",
    "installs_with_pip",
    "is_podman",
    "local_home",
    "pull_command",
    "pull_image",
    "refuse_planted_programs",
]
