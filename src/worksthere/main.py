"""The ``worksthere`` command: a quick look at the arguments, then the right module."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import Final

# Tools for comparing builds in depth.  They have their own help and documents.
ADVANCED: Final[frozenset[str]] = frozenset(
    {
        "diff",
        "experiment",
        "export",
        "plan",
        "profiles",
        "pull",
        "receipt",
        "run",
        "scan",
        "shell",
        "verify",
    }
)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if getattr(sys, "frozen", False):
        _hide_own_libraries()
    if arguments[:1] in (["--version"], ["-V"]):
        from ._version import __version__

        print(f"worksthere {__version__}")
        return 0
    if arguments and arguments[0] in ADVANCED:
        from .cli import main as advanced

        return advanced(arguments)
    if arguments[:1] == ["help"] or arguments[-1:] in (["--help"], ["-h"]):
        from .helptext import HELP

        print(HELP, end="")
        return 0
    if not {"--json", "--plain"}.intersection(arguments) and _terminal():
        # Loading the rest takes a moment on a slow disk; show at once that it started.
        sys.stderr.write("  Reading the project\r")
        sys.stderr.flush()
    from .trial.command import run

    return run(arguments)


def _hide_own_libraries() -> None:
    """The standalone program carries libraries that git and Docker must not load."""

    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
        return
    import os

    for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        before = os.environ.pop(f"{name}_ORIG", None)
        if before is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = before


def _terminal() -> bool:
    try:
        return sys.stdout.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


__all__ = ["ADVANCED", "main"]
