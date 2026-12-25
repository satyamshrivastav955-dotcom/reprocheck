"""Choose public projects at random, before any of them is built.

Half of them are known (500 stars or more), half are small (at most 20 stars, as most
projects of students are).  How many come from which language is written below.  A random
time window decides which projects a search returns, and the seed decides the rest, so
nobody picks a project by hand.

Left out are only projects that the documentation says cannot be checked: apps for phones,
game engines, graphics card code and microcontrollers.  Their number is written down too.

    python study/choose.py development --seed 1
    python study/choose.py held-out --seed 2 --size 50
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
COLUMNS = ("project", "commit", "language", "stars", "group")
# For 50 projects of each group.
LANGUAGES = {
    "known": {
        "Python": 14, "TypeScript": 7, "JavaScript": 6, "Java": 5, "Go": 4, "Rust": 3, "C++": 2,
        "C": 2, "C#": 2, "PHP": 2, "Ruby": 1, "Kotlin": 1, "Jupyter Notebook": 1,
    },
    "small": {
        "Python": 14, "JavaScript": 8, "Jupyter Notebook": 6, "Java": 6, "TypeScript": 5,
        "C++": 3, "C": 2, "C#": 2, "PHP": 1, "Go": 1, "Rust": 1, "HTML": 1,
    },
}  # fmt: skip
# When projects of a group were created: the first and the last day.
CREATED = {
    "known": (date(2012, 1, 1), date(2025, 6, 30)),
    "small": (date(2024, 1, 1), date(2026, 9, 30)),
}
WINDOW = {"known": 60, "small": 1}
ASKED = {
    "known": "stars:>=500 pushed:>=2025-12-01",
    "small": "stars:0..20 size:>=10",
}
UNSUPPORTED = {
    "an Android app": r"(?:^|/)AndroidManifest\.xml$",
    "an iOS app": r"\.(?:xcodeproj|xcworkspace)/",
    "a Unity game": r"(?:^|/)ProjectSettings/ProjectVersion\.txt$",
    "an Unreal game": r"\.uproject$",
    "graphics card code": r"\.(?:cu|cuh)$",
    "for microcontrollers": r"\.ino$|(?:^|/)platformio\.ini$|(?:^|/)sdkconfig",
}


def ask(path: str, **values: object) -> Any:
    """One question to GitHub, through the command that the person is signed in with."""

    command = ["gh", "api", "--method", "GET", path]
    for name, value in values.items():
        command += ["-f", f"{name}={value}"]
    for attempt in range(6):
        done = subprocess.run(command, capture_output=True, check=False)
        if done.returncode == 0:
            return json.loads(done.stdout)
        if b"rate limit" not in done.stderr and b"HTTP 5" not in done.stderr:
            return None
        time.sleep(20 * (attempt + 1))
    return None


def draw(dice: random.Random, group: str, language: str) -> dict[str, Any] | None:
    """One random project of a language."""

    first, last = CREATED[group]
    start = first + timedelta(days=dice.randrange((last - first).days))
    end = start + timedelta(days=WINDOW[group])
    query = f'language:"{language}" {ASKED[group]} created:{start}..{end} fork:false archived:false'
    found = ask("search/repositories", q=query, per_page=100)
    # Thirty searches a minute are allowed.
    time.sleep(2.2)
    items = found.get("items", []) if isinstance(found, dict) else []
    items = [item for item in items if item["size"] < 300_000 and not item["is_template"]]
    return dice.choice(items) if items else None


def pin(item: dict[str, Any]) -> tuple[str, str] | None:
    """The newest commit, and why the project cannot be checked, if so."""

    name = item["full_name"]
    commit = ask(f"repos/{name}/commits/{item['default_branch']}")
    if not isinstance(commit, dict) or "sha" not in commit:
        return None
    tree = ask(f"repos/{name}/git/trees/{commit['sha']}", recursive=1)
    if not isinstance(tree, dict):
        return None
    paths = [entry["path"] for entry in tree.get("tree", [])]
    for reason, pattern in UNSUPPORTED.items():
        if any(re.search(pattern, path) for path in paths):
            return commit["sha"], reason
    return commit["sha"], ""


def known_names() -> set[str]:
    """Projects of the other lists, and those whose workflows were used while programming."""

    names = set()
    for path in [*HERE.glob("*.tsv"), *HERE.glob("seen.txt")]:
        for line in path.read_text(encoding="utf-8").splitlines():
            names.add(line.split("\t")[0].lower())
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("name")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--size", type=int, default=50, help="projects in each group")
    options = parser.parse_args()
    target = HERE / f"{options.name}.tsv"
    if target.exists():
        sys.exit(f"{target} exists. A list is never changed after it was drawn.")
    dice = random.Random(options.seed)
    seen = known_names()
    rows: list[tuple[object, ...]] = []
    left_out: dict[str, int] = {}
    for group, languages in LANGUAGES.items():
        # The share of every language, largest remainders first.
        shares = {name: number * options.size / 50 for name, number in languages.items()}
        numbers = {name: int(share) for name, share in shares.items()}
        rest = sorted(shares, key=lambda name: numbers[name] - shares[name])
        for name in rest[: options.size - sum(numbers.values())]:
            numbers[name] += 1
        for language, number in numbers.items():
            kept = 0
            while kept < number:
                item = draw(dice, group, language)
                if item is None or item["full_name"].lower() in seen:
                    continue
                pinned = pin(item)
                if pinned is None:
                    continue
                seen.add(item["full_name"].lower())
                commit, reason = pinned
                if reason:
                    left_out[reason] = left_out.get(reason, 0) + 1
                    continue
                kept += 1
                rows.append((item["full_name"], commit, language, item["stargazers_count"], group))
                print(f"{len(rows):3} {group:6} {language:17} {item['full_name']}", flush=True)
    with target.open("w", encoding="utf-8", newline="\n") as output:
        writer = csv.writer(output, delimiter="\t", lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print("left out:", ", ".join(f"{n} {reason}" for reason, n in left_out.items()) or "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
