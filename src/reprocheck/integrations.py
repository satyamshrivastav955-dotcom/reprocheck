"""Optional, bounded diffoscope adapter over explicitly provided local files."""

from __future__ import annotations

import shutil
import stat
from pathlib import Path

from .models import JSONValue
from .verification.executor import _run_argv, sanitize_environment
from .verification.redaction import bounded_redact


def deep_diff(first: Path, second: Path) -> dict[str, JSONValue]:
    executable = shutil.which("diffoscope")
    if executable is None:
        return {
            "status": "unavailable",
            "reason": (
                "Install diffoscope separately; core text/archive comparison remains available."
            ),
        }
    paths = []
    for path in (first, second):
        path = path.absolute()
        if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
            raise ValueError("diffoscope inputs cannot use redirected paths")
        if not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("diffoscope input must be a regular file of at most 8 MiB")
        paths.append(str(path))
    outcome = _run_argv(
        (
            executable,
            "--text",
            "-",
            "--max-report-size",
            "65536",
            "--max-diff-block-lines",
            "200",
            *paths,
        ),
        cwd=first.absolute().parent,
        environment=sanitize_environment(),
        timeout_seconds=30,
        maximum_output_bytes=65536,
        cpu_seconds=30,
        address_space_bytes=None,
    )
    status = (
        "interrupted"
        if outcome.canceled
        else "timeout"
        if outcome.timed_out
        else "error"
        if outcome.error or outcome.exit_code not in {0, 1}
        else "matched"
        if outcome.exit_code == 0
        else "different"
    )
    return {
        "status": status,
        "exit_code": outcome.exit_code,
        "output": bounded_redact(outcome.stdout),
        "diagnostic": bounded_redact(outcome.stderr),
        "limitations": (
            "diffoscope and its helper programs process untrusted bytes on the "
            "host; this is not a sandbox or verification experiment."
        ),
    }
