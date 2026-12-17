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
    if arguments[:1] in (["--version"], ["-V"]):
        from ._version import __version__

        print(f"worksthere {__version__}")
        return 0
    if arguments[:1] in (["--help"], ["-h"], ["help"]):
        from .helptext import HELP

        print(HELP, end="")
        return 0
    if arguments and arguments[0] in ADVANCED:
        from .cli import main as advanced

        return advanced(arguments)
    if not {"--json", "--plain"}.intersection(arguments) and _terminal():
        # Loading the rest takes a moment on a slow disk; show at once that it started.
        sys.stderr.write("  Reading the project\r")
        sys.stderr.flush()
    from .trial.command import run

    return run(arguments)


def _terminal() -> bool:
    try:
        return sys.stdout.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


__all__ = ["ADVANCED", "main"]
