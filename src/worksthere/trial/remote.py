"""A project behind a link, read straight from git objects.

The files are never checked out: this computer only holds compressed git objects, so a
name such as ``aux.c`` or a hook script cannot do anything here.
"""

from __future__ import annotations

import itertools
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import IO, Any, Final

from ..source import find_tool
from . import largefiles
from .gitcopy import GitError, commit_day, public_address, run_git, tidy
from .tree import Entry, Tree, mentions_submodules, needs_history, reads_old_files

_MAX_SUBMODULES: Final[int] = 40


@dataclass(frozen=True)
class Link:
    """Where a project lives: address, branch or commit, and folder."""

    url: str
    name: str
    title: str
    # A branch, tag, commit or full ref; empty for the default branch.
    ref: str = ""
    # "branch/with/slashes/and/folder" from a web address, still to be told apart.
    rest: str = ""
    folder: str = "."


_HOSTS: Final[dict[str, str]] = {
    "github.com": "github.com",
    "www.github.com": "github.com",
    "gitlab.com": "gitlab.com",
    "www.gitlab.com": "gitlab.com",
    "bitbucket.org": "bitbucket.org",
    "codeberg.org": "codeberg.org",
}


def parse_link(text: str) -> Link | None:
    """Understand a repository address the way people paste it."""

    text = text.strip().strip("<>").rstrip("/")
    scp = re.fullmatch(r"(?:\w+@)([\w.-]+):(?!//)([\w./~-]+)", text)
    if scp:
        path = scp[2].removesuffix(".git")
        return Link(text, _name(path), f"{scp[1]}/{path}")
    bare = re.sub(r"^(?:https?|git|ssh)://(?:[^/@]*@)?", "", text)
    host, _, path = bare.partition("/")
    host = host.lower()
    path = path.split("#", 1)[0].split("?", 1)[0].strip("/")
    if host in _HOSTS:
        host = _HOSTS[host]
        parts = path.split("/")
        if len(parts) < 2 or not all(re.fullmatch(r"[\w.-]+", part) for part in parts[:2]):
            return None
        depth = 2
        if host == "gitlab.com":
            # GitLab allows groups inside groups; "/-/" ends the project's own path.
            depth = parts.index("-") if "-" in parts else len(parts)
        project = "/".join(parts[:depth]).removesuffix(".git")
        url = f"https://{host}/{project}.git"
        name, title = _name(project), f"{host}/{project}"
        extra = [part for part in parts[depth:] if part != "-"]
        if not extra:
            return Link(url, name, title)
        kind, *rest = extra
        if kind in {"pull", "merge_requests"} and rest and rest[0].isdigit():
            space = "pull" if kind == "pull" else "merge-requests"
            return Link(url, name, f"{title} #{rest[0]}", ref=f"refs/{space}/{rest[0]}/head")
        if kind in {"commit", "commits"} and rest:
            return Link(url, name, title, ref=rest[0])
        if kind in {"tree", "src", "blob"} and rest:
            if rest[0] == "branch":
                rest = rest[1:]
            return Link(url, name, title, rest="/".join(rest))
        if kind == "releases" and rest[:1] == ["tag"] and len(rest) == 2:
            return Link(url, name, title, ref=rest[1])
        return Link(url, name, title)
    if re.match(r"^(?:https?|git|ssh)://", text) and path:
        clean = public_address(text) or text
        return Link(clean, _name(path), f"{host}/{path.removesuffix('.git')}")
    return None


def _name(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or "project"


def _split_rest(link: Link) -> tuple[str, str]:
    """Tell a branch name with slashes from the folder that follows it."""

    first, _, folder = link.rest.partition("/")
    if not folder:
        return first, "."
    listing = run_git("ls-remote", "--heads", "--tags", link.url, timeout=60).decode()
    names = {
        line.split("\t", 1)[1].split("/", 2)[2].removesuffix("^{}")
        for line in listing.splitlines()
        if line.count("\t") == 1 and line.split("\t", 1)[1].count("/") >= 2
    }
    parts = link.rest.split("/")
    for count in range(len(parts), 0, -1):
        if "/".join(parts[:count]) in names:
            return "/".join(parts[:count]), "/".join(parts[count:]) or "."
    return first, folder


class _Store:
    """One bare repository holding one commit, and a process that reads its files."""

    def __init__(self, location: Path, url: str, ref: str) -> None:
        self.location = location
        self.url = url
        run_git("init", "--quiet", "--bare", "--template=", str(location))
        run_git("remote", "add", "origin", url, cwd=location)
        try:
            self._fetch(["--depth", "1"], ref or "HEAD")
        except GitError:
            if not re.fullmatch(r"[0-9a-f]{40}", ref):
                raise
            # Some servers only give out commits that a branch points at.
            run_git("fetch", "--quiet", "--tags", "origin", cwd=location, timeout=900)
        commit = ref if re.fullmatch(r"[0-9a-f]{40}", ref) else "FETCH_HEAD"
        name = run_git("rev-parse", f"{commit}^{{commit}}", cwd=location).decode().strip()
        self.commit = name
        branch = ref if ref and not ref.startswith("refs/") and commit != ref else ""
        if branch and re.fullmatch(r"[\w./-]+", branch):
            run_git("update-ref", f"refs/heads/{branch}", name, cwd=location)
            run_git("symbolic-ref", "HEAD", f"refs/heads/{branch}", cwd=location)
        else:
            run_git("update-ref", "refs/heads/main", name, cwd=location)
            run_git("symbolic-ref", "HEAD", "refs/heads/main", cwd=location)
        self._reader: subprocess.Popen[bytes] | None = None

    def _fetch(self, options: list[str], *refs: str) -> None:
        run_git("fetch", "--quiet", *options, "origin", *refs, cwd=self.location, timeout=900)

    def deepen(self, *, whole: bool = False) -> None:
        """Fetch history and tags, without the old versions of files unless a tool reads them."""

        light = [] if whole else [["--unshallow", "--filter=blob:none"]]
        for options in (*light, ["--unshallow"]):
            try:
                self._fetch([*options, "--tags"], self.commit)
                return
            except GitError:
                continue

    def listing(self) -> list[tuple[str, str, str, int]]:
        """``(mode, object, path, size)`` of every file in the commit."""

        output = run_git("ls-tree", "-r", "-l", "-z", self.commit, cwd=self.location)
        found = []
        for record in output.split(b"\0"):
            if not record:
                continue
            fields, _, path = record.partition(b"\t")
            mode, _, name, size = fields.decode("ascii").split()
            found.append(
                (mode, name, path.decode("utf-8", "surrogateescape"), int(size.replace("-", "0")))
            )
        return found

    def content(self, name: str) -> bytes:
        if self._reader is None:
            executable = find_tool("git")
            assert executable is not None
            self._reader = subprocess.Popen(
                [executable, "cat-file", "--batch"],
                cwd=self.location,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        reader = self._reader
        assert reader.stdin is not None and reader.stdout is not None
        reader.stdin.write(name.encode("ascii") + b"\n")
        reader.stdin.flush()
        header = reader.stdout.readline().split()
        if len(header) != 3:
            raise OSError("a file is missing from the downloaded commit")
        data = reader.stdout.read(int(header[2]))
        reader.stdout.read(1)
        return data

    def stop(self) -> None:
        if self._reader is not None:
            assert self._reader.stdin is not None
            self._reader.stdin.close()
            self._reader.wait(timeout=20)
            self._reader = None

    def modules(self) -> list[tuple[str, str]]:
        """``(path, url)`` of every submodule the project names."""

        try:
            output = run_git(
                "config",
                "--blob",
                f"{self.commit}:.gitmodules",
                "--null",
                "--get-regexp",
                r"^submodule\..*\.(path|url)$",
                cwd=self.location,
            )
        except GitError:
            return []
        values: dict[str, dict[str, str]] = {}
        for record in output.decode("utf-8", "replace").split("\0"):
            key, _, value = record.partition("\n")
            section, _, name = key.rpartition(".")
            values.setdefault(section, {})[name] = value
        return [(v["path"], v["url"]) for v in values.values() if v.get("path") and v.get("url")]


def _module_address(url: str, parent: str) -> str | None:
    """The address of a submodule as somebody without an SSH key would fetch it."""

    if url.startswith(("./", "../")):
        base = parent.removesuffix("/").removesuffix(".git").split("/")
        for part in url.split("/"):
            if part == "..":
                base.pop()
            elif part != ".":
                base.append(part)
        url = "/".join(base)
    scp = re.fullmatch(r"(?:ssh://)?git@([\w.-]+)[:/]([\w./~-]+)", url)
    if scp:
        url = f"https://{scp[1]}/{scp[2]}"
    return url if url.startswith(("https://", "http://", "git://")) else None


class CommitTree(Tree):
    """The files of one downloaded commit."""

    kind = "link"
    own = False

    def __init__(self, link: Link) -> None:
        ref, self.folder = (link.ref, link.folder)
        if link.rest:
            ref, self.folder = _split_rest(link)
        self._holder: Any = tempfile.TemporaryDirectory(
            prefix="worksthere-link-", ignore_cleanup_errors=True
        )
        self._base = Path(self._holder.name)
        self._numbers = itertools.count()
        self._stores: list[_Store] = []
        self._objects: dict[str, tuple[_Store, str]] = {}
        self._large: dict[str, Path] = {}
        try:
            store = self._open(link.url, ref)
            super().__init__(link.name, self._entries(store, ""))
            self.commit = store.commit
            self.absent_submodules = tuple(path for path, _ in store.modules())
            if self.absent_submodules and mentions_submodules(self):
                self._add_submodules(store, "")
            self._add_large_files()
            if needs_history(self):
                store.deepen(whole=reads_old_files(self))
        except BaseException:
            self.close()
            raise
        self._git: Path | None = None

    def _open(self, url: str, ref: str) -> _Store:
        store = _Store(self._base / f"store{next(self._numbers)}", url, ref)
        self._stores.append(store)
        return store

    def _entries(self, store: _Store, prefix: str) -> list[Entry]:
        found = []
        for mode, name, path, size in store.listing():
            path = prefix + path
            if mode == "160000":
                continue
            self._objects[path] = (store, name)
            if mode == "120000":
                target = store.content(name).decode("utf-8", "surrogateescape")
                found.append(Entry(path, link=target))
            else:
                found.append(Entry(path, size, mode == "100755"))
        return found

    def _add_submodules(self, store: _Store, prefix: str) -> None:
        """Fetch submodules side by side; a project may have dozens of small ones."""

        from concurrent.futures import ThreadPoolExecutor

        wanted = {path: name for mode, name, path, _ in store.listing() if mode == "160000"}
        jobs: list[tuple[str, str, str]] = []
        for path, url in store.modules():
            address = _module_address(url, store.url)
            room = _MAX_SUBMODULES - len(self._stores) - len(jobs)
            if path in wanted and address is not None and room > 0:
                jobs.append((path, address, wanted[path]))
        if not jobs:
            return

        def fetch(job: tuple[str, str, str]) -> _Store | GitError:
            try:
                return self._open(job[1], job[2])
            except GitError as error:
                return error

        with ThreadPoolExecutor(8) as pool:
            fetched = list(pool.map(fetch, jobs))
        for (path, _, _), inner in zip(jobs, fetched, strict=True):
            if isinstance(inner, GitError):
                self.notes.append(f"The submodule {prefix + path} could not be fetched: {inner}")
                continue
            for entry in self._entries(inner, f"{prefix}{path}/"):
                self.entries[entry.path] = entry
            self.submodules += (prefix + path,)
            self._add_submodules(inner, f"{prefix}{path}/")
        self._folders = None
        self.absent_submodules = tuple(
            path for path in self.absent_submodules if path not in self.submodules
        )

    def _add_large_files(self) -> None:
        """Put the content of files in Git LFS where git has only their checksum."""

        rules = [path for path in self.entries if posixpath.basename(path) == ".gitattributes"]
        if not any("filter=lfs" in (self.text(path) or "") for path in rules):
            return
        wanted: dict[str, dict[str, int]] = {}
        names: dict[str, tuple[str, int]] = {}
        for path, entry in self.entries.items():
            if entry.link is None and 100 < entry.size < 1000:
                found = largefiles.pointer(self.read(path))
                if found is not None:
                    names[path] = found
                    wanted.setdefault(self._objects[path][0].url, {})[found[0]] = found[1]
        have: dict[str, Path] = {}
        for url, files in wanted.items():
            have |= largefiles.download(url, files, self._base / "large")
        for path, (name, size) in names.items():
            if name in have:
                self._large[path] = have[name]
                self.entries[path] = replace(self.entries[path], size=size)

    def read(self, path: str) -> bytes:
        if path in self._large:
            return self._large[path].read_bytes()
        store, name = self._objects[path]
        return store.content(name)

    def stream(self, path: str) -> tuple[int, IO[bytes]]:
        if path not in self._large:
            return super().stream(path)
        stream = self._large[path].open("rb")
        return os.fstat(stream.fileno()).st_size, stream

    def last_change(self) -> date | None:
        return commit_day(self._stores[0].location, self._stores[0].commit)

    def git_directory(self) -> Path | None:
        if self._git is None:
            store = self._stores[0]
            target = self._base / "git"
            shutil.copytree(store.location, target)
            tidy(target, public_address(store.url))
            self._git = target
        return self._git

    def close(self) -> None:
        for store in self._stores:
            store.stop()
        self._holder.cleanup()


__all__ = ["CommitTree", "Link", "parse_link"]
