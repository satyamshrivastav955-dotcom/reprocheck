"""Run the bundled profile fixtures through real Docker experiments and tabulate results.

Usage: uv run python scripts/run_fixtures.py [fixture-name ...]

Each fixture directory name is ``<profile-ish>-<expected>`` where the expected outcome is
``clean`` (reproducible) or ``drift``/``path`` (drift is expected).  The script reports
the observed classification next to the expectation and exits 1 on any mismatch.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "profiles"

# fixture -> (extra CLI args, expected classification)
CASES: dict[str, tuple[list[str], str]] = {
    "rust-clean": ([], "reproducible"),
    "rust-drift": ([], "drift_detected"),
    "go-clean": ([], "reproducible"),
    "maven-clean": ([], "reproducible"),
    "maven-drift": ([], "drift_detected"),
    "make-clean": (["--profile", "make", "--artifact", "out/hello"], "reproducible"),
    "make-drift": (["--profile", "make", "--artifact", "out/hello"], "drift_detected"),
    "generic-drift": (["--profile", "generic"], "drift_detected"),
    "node-npm-clean": ([], "reproducible"),
    "node-npm-drift": ([], "drift_detected"),
    "node-pnpm-clean": ([], "reproducible"),
    "node-pnpm-drift": ([], "drift_detected"),
    "node-yarn-clean": ([], "reproducible"),
    "node-yarn-drift": ([], "drift_detected"),
}


def run_case(name: str, extra: list[str]) -> tuple[str, float, str]:
    started = time.monotonic()
    command = [
        sys.executable,
        "-m",
        "worksthere",
        "experiment",
        str(FIXTURES / name),
        "--backend",
        "docker",
        "--approve",
        "--skip-tests",
        "--format",
        "json",
        "--plain",
        "--no-interactive",
        *extra,
    ]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    elapsed = time.monotonic() - started
    try:
        report = json.loads(completed.stdout)
        classification = report["summary"]["experiment_status"]
        note = ""
    except (json.JSONDecodeError, KeyError):
        classification = f"error(exit {completed.returncode})"
        note = (completed.stderr or completed.stdout).strip().splitlines()[-1:] or [""]
        note = note[0][:160]
    return classification, elapsed, note


def main(argv: list[str]) -> int:
    selected = argv or list(CASES)
    mismatches = 0
    print(f"{'fixture':<18} {'expected':<16} {'observed':<18} seconds")
    for name in selected:
        extra, expected = CASES[name]
        observed, seconds, note = run_case(name, extra)
        flag = "" if observed == expected else "  <-- MISMATCH"
        mismatches += observed != expected
        print(f"{name:<18} {expected:<16} {observed:<18} {seconds:7.1f}{flag} {note}", flush=True)
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
