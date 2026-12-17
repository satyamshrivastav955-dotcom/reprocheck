"""Outcome-blind selection of the drift-study sample.

Walks study/candidates.toml in order and, per group, takes the first ``quota`` candidates
whose repository tree passes the written rules.  Nothing is built here.  It writes:

* study/manifest.toml      the selected repositories, each pinned to a commit SHA;
* study/selection-log.md   every candidate with the rule that kept or dropped it.

Rules (all static properties of the tree at selection time):
  R1 the profile's lockfile/manifest exists at the repository root;
  R2 no symlinks in the tree (WorksThere refuses symlinked sources, so they cannot be
     snapshotted; the count of such candidates is reported);
  R3 at most 20000 tracked files and 80 MiB of tracked content;
  R4 a LICENSE/COPYING file exists at the root.

Usage: python study/probe.py [--workdir DIR]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

STUDY = Path(__file__).resolve().parent
MAX_FILES = 20000
MAX_BYTES = 80 * 1024 * 1024

LOCKFILES = {
    "rust": ("Cargo.toml", "Cargo.lock"),
    "go": ("go.mod",),
    "maven": ("pom.xml",),
    "gradle": ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"),
}
NODE_LOCKS = {
    "package-lock.json": "node-npm",
    "pnpm-lock.yaml": "node-pnpm",
    "yarn.lock": "node-yarn",
}
PROFILE_BY_GROUP = {"rust": "rust-cargo", "go": "go", "maven": "maven", "gradle": "gradle"}


def run(command: list[str], cwd: Path | None = None) -> str:
    completed = subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, check=False, timeout=600
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip()[-300:] or f"{command[0]} failed")
    return completed.stdout


def probe_tree(url: str, workdir: Path, name: str) -> tuple[str, list[tuple[str, str, int]]]:
    """Return (commit, [(mode, path, size)]) for the default branch, without file contents."""

    target = workdir / name
    if not target.exists():
        run(["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", url, str(target)])
    commit = run(["git", "rev-parse", "HEAD"], target).strip()
    listing = run(["git", "ls-tree", "-r", "-l", "-z", "HEAD"], target)
    entries: list[tuple[str, str, int]] = []
    for record in listing.split("\x00"):
        if not record:
            continue
        meta, path = record.split("\t", 1)
        mode, _kind, _sha, size = meta.split()
        entries.append((mode, path, int(size) if size != "-" else 0))
    return commit, entries


def evaluate(
    group: str, candidate: dict, entries: list[tuple[str, str, int]]
) -> tuple[str | None, str]:
    """Return (profile, reason). profile is None when a rule drops the candidate."""

    root_files = {path for _mode, path, _size in entries if "/" not in path}
    profile = candidate.get("profile")
    if group == "node":
        found = [NODE_LOCKS[name] for name in NODE_LOCKS if name in root_files]
        if "package.json" not in root_files or not found:
            return None, "R1: no package.json with an npm/pnpm/yarn lockfile at the root"
        if len(found) > 1:
            return None, "R1: more than one Node lockfile at the root (ambiguous)"
        profile = found[0]
    elif group == "python":
        if "pyproject.toml" not in root_files:
            return None, "R1: no pyproject.toml at the root"
    elif group == "make":
        if not root_files & {"Makefile", "makefile", "GNUmakefile"}:
            return None, "R1: no Makefile at the root"
    else:
        required = LOCKFILES[group]
        if group == "gradle":
            if not root_files & set(required):
                return None, "R1: no Gradle build file at the root"
        elif not all(name in root_files for name in required):
            return (
                None,
                f"R1: {', '.join(n for n in required if n not in root_files)} missing at the root",
            )
        profile = PROFILE_BY_GROUP[group]
    symlinks = [path for mode, path, _ in entries if mode == "120000"]
    if symlinks:
        return None, f"R2: {len(symlinks)} symlink(s), e.g. {symlinks[0]}"
    if len(entries) > MAX_FILES:
        return None, f"R3: {len(entries)} tracked files"
    total = sum(size for _m, _p, size in entries)
    if total > MAX_BYTES:
        return None, f"R3: {total // (1024 * 1024)} MiB tracked"
    if not any(
        name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "UNLICENSE"))
        for name in root_files
    ):
        return None, "R4: no LICENSE/COPYING file at the root"
    return profile, "kept"


def github_metadata(url: str) -> dict[str, object]:
    slug = url.removeprefix("https://github.com/")
    request = urllib.request.Request(
        f"https://api.github.com/repos/{slug}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "worksthere-study"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            data = json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError):
        return {}
    license_info = data.get("license") or {}
    return {
        "stars": data.get("stargazers_count"),
        "license": license_info.get("spdx_id"),
        "pushed_at": data.get("pushed_at"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", type=Path, default=Path(tempfile.gettempdir()) / "rc-probe")
    parser.add_argument("--no-metadata", action="store_true", help="skip GitHub API stars/licence")
    arguments = parser.parse_args()
    arguments.workdir.mkdir(parents=True, exist_ok=True)
    document = tomllib.loads((STUDY / "candidates.toml").read_text(encoding="utf-8"))
    quota: dict[str, int] = document["quota"]
    selected: dict[str, list[dict]] = {group: [] for group in quota}
    log: list[str] = ["| group | candidate | decision | detail |", "|---|---|---|---|"]
    for candidate in document["candidate"]:
        group = candidate["group"]
        name = candidate["name"]
        if len(selected[group]) >= quota[group]:
            log.append(f"| {group} | {name} | not needed | quota of {quota[group]} already met |")
            continue
        try:
            commit, entries = probe_tree(candidate["url"], arguments.workdir, name)
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            log.append(f"| {group} | {name} | dropped | clone failed: {error} |")
            continue
        profile, reason = evaluate(group, candidate, entries)
        if profile is None:
            log.append(f"| {group} | {name} | dropped | {reason} |")
            continue
        metadata = {} if arguments.no_metadata else github_metadata(candidate["url"])
        selected[group].append(
            {**candidate, "profile": profile, "commit": commit, "files": len(entries), **metadata}
        )
        log.append(f"| {group} | {name} | selected | {commit[:12]}, {len(entries)} files |")
        print(f"selected {group}/{name} {commit[:12]}", flush=True)

    lines = [
        "# Drift-study sample. Generated by study/probe.py; edit candidates.toml, not this file.",
        "",
    ]
    for items in selected.values():
        for item in items:
            lines += ["[[repository]]"]
            for key in (
                "group",
                "name",
                "url",
                "commit",
                "profile",
                "files",
                "stars",
                "license",
                "pushed_at",
            ):
                value = item.get(key)
                if value is None:
                    continue
                lines.append(f"{key} = {json.dumps(value)}")
            if item.get("artifacts"):
                lines.append(f"artifacts = {json.dumps(item['artifacts'])}")
            lines.append("")
    (STUDY / "manifest.toml").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    counts = ", ".join(f"{group}: {len(items)}/{quota[group]}" for group, items in selected.items())
    (STUDY / "selection-log.md").write_text(
        "# Selection log\n\n"
        "Every candidate, in listed order, with the rule that kept or dropped it.\n\n"
        + "\n".join(log)
        + f"\n\nSelected per group: {counts}.\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"selected per group: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
