"""What did the person ask to check: a folder, an archive or a link?"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..source import find_tool
from .tree import FolderTree, Tree


class TargetError(ValueError):
    """Nothing can be checked; ``hint`` says what to do instead."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


@dataclass
class Target:
    """An opened project and the folder inside it that was asked for."""

    tree: Tree
    folder: str
    title: str
    # What to type to check the same thing again.
    argument: str
    # Its name on GitHub, "owner/name", when it has one.
    repository: str = ""

    def close(self) -> None:
        self.tree.close()


def is_link(text: str) -> bool:
    """Whether ``text`` is an address rather than something on this computer."""

    from .remote import parse_link

    return not Path(text).exists() and parse_link(text) is not None


def open_target(text: str) -> Target:
    """Open what was asked for, or explain why that is not possible."""

    path = Path(text).expanduser()
    if path.is_dir():
        return _folder(path, text)
    if path.is_file():
        from .archive import SUFFIXES, ArchiveError, ArchiveTree

        if not path.name.lower().endswith(SUFFIXES):
            raise TargetError(
                f"{path.name} is a single file.",
                "Give the folder that holds the project, a .zip file or a link.",
            )
        try:
            tree = ArchiveTree(path)
        except ArchiveError as error:
            raise TargetError(str(error)) from error
        return Target(tree, ".", path.name, text)
    from .remote import parse_link

    link = parse_link(text)
    if link is None:
        raise _not_found(text)
    if find_tool("git") is None:
        raise TargetError(
            "Checking a link needs git, which is not installed.", "https://git-scm.com/downloads"
        )
    from .gitcopy import GitError
    from .remote import CommitTree

    try:
        commit = CommitTree(link)
    except GitError as error:
        raise TargetError(f"{link.title} could not be downloaded.", _git_hint(str(error))) from None
    folder = commit.folder.strip("/") or "."
    if folder != "." and folder not in commit.folders:
        commit.close()
        raise TargetError(f"{link.title} has no folder named {folder}.")
    title = link.title if folder == "." else f"{link.title}/{folder}"
    return Target(commit, folder, title, text, on_github(link.url))


def _not_found(text: str) -> TargetError:
    parts = text.split("/")
    if len(parts) == 2 and all(parts) and not text.startswith((".", "~", "\\")):
        return TargetError(
            f"There is no folder named {text} here.", f"For GitHub, type github.com/{text}"
        )
    return TargetError(
        f"{text} was not found.",
        "Give a folder, a .zip file or a link such as github.com/user/repo.",
    )


def _git_hint(message: str) -> str:
    lowered = message.lower()
    if "couldn't find remote ref" in lowered or "not our ref" in lowered:
        return "That branch, tag or commit does not exist."
    if any(text in lowered for text in ("not found", "could not read username", "authentication")):
        return "The address is wrong, or the repository is private and needs you to sign in to git."
    if "could not resolve host" in lowered or "failed to connect" in lowered:
        return "There is no connection to the server."
    return f"git said: {message}"


def _folder(path: Path, text: str) -> Target:
    root = path.resolve()
    if root == Path.home().resolve() or root.parent == root:
        raise TargetError(
            "This is not a project folder.",
            "Go to a project first, or name one: worksthere path/to/project",
        )
    top = repository_of(root)
    folder = "." if top == root else root.relative_to(top).as_posix()
    try:
        tree = FolderTree(top)
    except ValueError as error:
        raise TargetError(f"{root.name} could not be read: {error}.") from error
    if not tree.entries:
        tree.close()
        raise TargetError("This folder is empty.", "Name a project: worksthere path/to/project")
    title = tree.name if folder == "." else f"{tree.name}/{folder}"
    return Target(tree, folder, title, text, on_github(origin(top)))


def on_github(address: str) -> str:
    """``owner/name`` when the address of a repository is one on GitHub."""

    match = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", address.strip())
    return match[1] if match else ""


def origin(root: Path) -> str:
    from .gitcopy import GitError, run_git

    try:
        return run_git("-C", str(root), "remote", "get-url", "origin").decode()
    except (GitError, UnicodeDecodeError, OSError):
        return ""


def repository_of(root: Path) -> Path:
    """The top of the repository that tracks ``root``, else ``root`` itself.

    Somebody else receives the whole repository, so a folder inside it may rely on
    files above it.
    """

    from .gitcopy import GitError, run_git

    top = next((parent for parent in (root, *root.parents) if (parent / ".git").exists()), None)
    if top is None or top == root:
        return root
    try:
        tracked = run_git("-C", str(root), "ls-files", "-z", "--", ".", timeout=60)
    except GitError:
        return root
    return top if tracked and os.path.samefile(top, top.resolve()) else root


__all__ = ["Target", "TargetError", "is_link", "open_target", "repository_of"]
