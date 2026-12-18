"""A clean ``.git`` folder: the project's history without this computer's settings.

Build tools ask git for the commit or the newest tag, and a fresh clone can answer.
The user's own ``.git`` is never copied, because its configuration can hold tokens,
private addresses and programs that git would run.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit, urlunsplit

from ..source import find_tool

# Above this, only recent history is copied; the newest tag is nearly always in it.
_BIG_HISTORY_KIB: Final[int] = 300 * 1024
_RECENT_COMMITS: Final[int] = 400


class GitError(RuntimeError):
    """Git is missing, or refused; the message is git's own."""


def run_git(
    *arguments: str,
    cwd: Path | None = None,
    timeout: float = 300.0,
    extra: Mapping[str, str] | None = None,
) -> bytes:
    """Run git without prompts and without variables inherited from a git hook."""

    executable = find_tool("git")
    if executable is None:
        raise GitError("git is not installed")
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_ASKPASS": "",
            "GIT_SSH_COMMAND": "ssh -oBatchMode=yes",
            "GIT_ALLOW_PROTOCOL": "file:https:http:ssh:git",
            "GIT_DEFAULT_REF_FORMAT": "files",
            "LC_ALL": "C",
            **(extra or {}),
        }
    )
    try:
        completed = subprocess.run(
            [executable, "-c", "core.fsmonitor=false", "-c", "core.askpass=", *arguments],
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise GitError(f"git did not finish within {timeout:.0f} seconds") from error
    except OSError as error:
        raise GitError(f"git could not be run: {type(error).__name__}") from error
    if completed.returncode != 0:
        lines = completed.stderr.decode("utf-8", errors="replace").strip().splitlines()
        fatal = [line for line in lines if line.startswith(("fatal:", "error:", "remote:"))]
        raise GitError("; ".join(fatal[:3] or lines[-1:]) or "git failed")
    return completed.stdout


def commit_day(root: Path, commit: str) -> date | None:
    """The day on which a commit was made."""

    try:
        found = run_git("-C", str(root), "log", "-1", "--format=%cs", commit, "--", timeout=60)
        return date.fromisoformat(found.decode("ascii", "replace").strip())
    except (GitError, ValueError):
        return None


def public_address(url: str) -> str | None:
    """A repository address without a user name, password or token."""

    url = url.strip()
    if re.fullmatch(r"git@[\w.-]+:[\w./~-]+", url):
        return url
    parts = urlsplit(url)
    if parts.scheme not in {"https", "http", "ssh", "git"} or not parts.hostname:
        return None
    user = "git@" if parts.scheme == "ssh" and parts.username == "git" else ""
    port = f":{parts.port}" if parts.port else ""
    return urlunsplit((parts.scheme, f"{user}{parts.hostname}{port}", parts.path, "", ""))


def _origin(root: Path) -> str | None:
    try:
        url = run_git("-C", str(root), "config", "--get", "remote.origin.url", timeout=20)
    except GitError:
        return None
    return public_address(url.decode("utf-8", errors="replace"))


def _is_big(root: Path) -> bool:
    try:
        counts = run_git("-C", str(root), "count-objects", "-v", timeout=20).decode()
    except GitError:
        return False
    sizes = re.findall(r"^size(?:-pack)?: (\d+)$", counts, re.MULTILINE)
    return sum(map(int, sizes)) > _BIG_HISTORY_KIB


def clean_copy(root: Path, target: Path, *, history: bool) -> Path | None:
    """Copy the current commit, or the history with its tags, into ``target``."""

    if not history:
        depth = ["--depth", "1"]
    elif _is_big(root):
        depth = ["--depth", str(_RECENT_COMMITS)]
    else:
        depth = ["--single-branch"]
    try:
        run_git(
            "clone",
            "--quiet",
            "--bare",
            "--template=",
            *depth,
            root.resolve().as_uri(),
            str(target),
            timeout=600,
        )
        tidy(target, _origin(root))
    except (GitError, OSError):
        return None
    return target


def tidy(store: Path, origin: str | None) -> None:
    """Turn a bare repository into the ``.git`` folder of an ordinary clone."""

    def setting(name: str) -> str:
        try:
            value = run_git("config", "--file", str(store / "config"), "--get", name, timeout=20)
        except GitError:
            return ""
        return value.decode().strip()

    sha256 = setting("extensions.objectformat") == "sha256"
    lines = [
        "[core]",
        f"\trepositoryformatversion = {int(sha256)}",
        "\tfilemode = true",
        "\tbare = false",
        "\tlogallrefupdates = true",
    ]
    if sha256:
        lines += ["[extensions]", "\tobjectformat = sha256"]
    if origin:
        lines += [
            '[remote "origin"]',
            f"\turl = {origin}",
            "\tfetch = +refs/heads/*:refs/remotes/origin/*",
        ]
    (store / "config").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    shutil.rmtree(store / "hooks", ignore_errors=True)
    (store / "FETCH_HEAD").unlink(missing_ok=True)
    try:
        run_git("--git-dir", str(store), "read-tree", "HEAD", timeout=120)
    except GitError:
        # A repository without any commit has nothing to list.
        pass


__all__ = ["GitError", "clean_copy", "commit_day", "public_address", "run_git", "tidy"]
