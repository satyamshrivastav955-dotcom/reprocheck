"""Turn the results of a run into one table: a line for every project.

    python -I study/table.py study/development.tsv results --write study/results/development-1.tsv

The results hold texts from projects of strangers. They are only read here, and control
characters are removed before anything is shown.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

COLUMNS = ("project", "language", "group", "verdict", "minutes", "reached", "reason", "headline")
# What a check can reach, the most convincing first.
REACHED = ("test", "notebook", "start", "build", "check", "imports", "install")


def plain(text: object, limit: int = 200) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())[:limit]


def reached(parts: list[dict[str, Any]]) -> str:
    steps = [step for part in parts for step in part["steps"] if step["status"] in {"ok", "fixed"}]
    names = {step["name"].split()[0] for step in steps}
    best = next((name for name in REACHED if name in names), "nothing")
    passed = sum(step["tests"]["passed"] for step in steps if step["tests"])
    return f"{passed} tests" if passed else best


def line(row: dict[str, str], folder: Path) -> dict[str, object]:
    found = {"project": row["project"], "language": row["language"], "group": row["group"]}
    path = next(folder.rglob(f"{row['project'].replace('/', '__')}.json"), None)
    if path is None:
        messages = next(folder.rglob(f"{row['project'].replace('/', '__')}.err"), None)
        text = messages.read_text(encoding="utf-8", errors="replace") if messages else "not run"
        verdict = "crashed" if messages else "missing"
        if "that this tool knows how to check" in text:
            verdict = "unknown"
        return {**found, "verdict": verdict, "headline": plain(text)}
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    project = data["projects"][0]
    parts = project["parts"]
    reasons = [cause["id"] for part in parts for cause in part["causes"]]
    reasons += [f"({part['blocked_by']['id']})" for part in parts if part["blocked_by"]]
    headlines = [part["headline"] for part in parts if part["verdict"] != "works"]
    headlines = headlines or [part["headline"] for part in parts] or [project["problem"]]
    return {
        **found,
        "verdict": data["verdict"],
        "minutes": f"{project['seconds'] / 60:.1f}",
        "reached": reached(parts),
        "reason": " ".join(dict.fromkeys(reasons)),
        "headline": plain(" | ".join(headlines)),
    }


def summary(lines: list[dict[str, object]]) -> str:
    """The numbers for the report, as a Markdown table."""

    groups = [*dict.fromkeys(str(item["group"]) for item in lines), "all"]
    out = ["| | " + " | ".join(groups) + " |", "| --- |" + " ---: |" * len(groups)]
    counts = {group: Counter[str]() for group in groups}
    for item in lines:
        for group in (str(item["group"]), "all"):
            counts[group][str(item["verdict"])] += 1
    for verdict in ("works", "broken", "unknown", "crashed", "missing"):
        numbers = [counts[group][verdict] for group in groups]
        if any(numbers):
            out.append(f"| {verdict} | " + " | ".join(map(str, numbers)) + " |")
    answered = [counts[group]["works"] + counts[group]["broken"] for group in groups]
    shares = [f"{100 * a / counts[g].total():.0f}%" for a, g in zip(answered, groups, strict=True)]
    return "\n".join([*out, "| **got an answer** | " + " | ".join(shares) + " |"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("list", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--write", type=Path)
    options = parser.parse_args()
    with options.list.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    lines = [line(row, options.results) for row in rows]
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    order = {"works": 0, "broken": 1, "unknown": 2}
    for item in sorted(lines, key=lambda found: order.get(str(found["verdict"]), 3)):
        print(
            f"{item['verdict']:8} {item.get('minutes', ''):>5} {item['language']:16.16} "
            f"{item.get('reached', ''):11.11} {item['project']}\n"
            f"{'':15}{item.get('reason', '')}  {item['headline']}"
        )
    print("\n" + summary(lines))
    if options.write:
        options.write.parent.mkdir(parents=True, exist_ok=True)
        with options.write.open("w", encoding="utf-8", newline="\n") as output:
            writer = csv.DictWriter(output, COLUMNS, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
