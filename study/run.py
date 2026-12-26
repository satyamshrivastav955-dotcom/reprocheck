"""Check one part of a list, the way a person would: with a link and nothing else.

    python study/run.py development --part 0 --of 20 --results results

Meant for the machines of GitHub Actions, because it runs the code of strangers.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
# For one project, with everything it downloads.
LIMIT = 45 * 60


def tool(home: Path, *arguments: str, limit: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "worksthere", *arguments],
        env={**os.environ, "WORKSTHERE_HOME": str(home), "NO_COLOR": "1"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=limit,
        check=False,
    )


def check(project: str, commit: str, results: Path) -> str:
    """Check one project and keep the result, the messages and the log."""

    name = project.replace("/", "__")
    home = results / "home" / name
    link = f"https://github.com/{project}/commit/{commit}"
    started = time.monotonic()
    try:
        done = tool(home, link, "--yes", "--json", limit=LIMIT)
        output, messages, code = done.stdout, done.stderr, done.returncode
    except subprocess.TimeoutExpired:
        output, messages, code = "", f"stopped after {LIMIT} seconds", -1
    seconds = round(time.monotonic() - started)
    (results / f"{name}.err").write_text(f"exit code {code}\n{messages}", encoding="utf-8")
    (results / f"{name}.log").write_text(tool(home, "log").stdout, encoding="utf-8")
    try:
        verdict = json.loads(output)["verdict"]
        (results / f"{name}.json").write_text(output, encoding="utf-8")
    except (ValueError, KeyError):
        verdict = "unknown" if "that this tool knows how to check" in messages else "crashed"
    return f"{verdict:8} {seconds:5} s  {project}"


def make_room() -> None:
    """The disks of these machines are small, and every project brings its own image."""

    # Only a check that was stopped leaves something running.
    left = subprocess.run(["docker", "ps", "--all", "--quiet"], capture_output=True, text=True)
    if left.stdout.split():
        subprocess.run(["docker", "rm", "--force", "--volumes", *left.stdout.split()], check=False)
    if shutil.disk_usage("/").free < 12 * 1024**3:
        subprocess.run(["docker", "system", "prune", "--all", "--force"], check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("list")
    parser.add_argument("--part", type=int, default=0)
    parser.add_argument("--of", type=int, default=1)
    parser.add_argument("--results", type=Path, default=Path("results"))
    options = parser.parse_args()
    if not os.environ.get("GITHUB_ACTIONS"):
        sys.exit("This runs the code of strangers. Use GitHub Actions.")
    options.results.mkdir(parents=True, exist_ok=True)
    with (HERE / f"{options.list}.tsv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    for row in rows[options.part :: options.of]:
        make_room()
        print(check(row["project"], row["commit"], options.results), flush=True)
    shutil.rmtree(options.results / "home", ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
