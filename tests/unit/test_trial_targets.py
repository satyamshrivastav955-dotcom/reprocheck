"""Folders, archives and links all become the files that somebody else receives."""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from worksthere.trial.archive import ArchiveError, ArchiveTree
from worksthere.trial.remote import CommitTree, Link, parse_link
from worksthere.trial.targets import TargetError, on_github, open_target
from worksthere.trial.tree import FolderTree, write_tar

from .trial_projects import git, make_repo


def test_a_folder_inside_a_repository_brings_the_whole_repository(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "shop", {"README.md": "x", "api/app.py": "", "web/a.js": ""})

    target = open_target(str(root / "api"))

    assert (target.folder, target.title) == ("api", "shop/api")
    assert set(target.tree.entries) == {"README.md", "api/app.py", "web/a.js"}


def test_files_that_git_does_not_track_are_left_out(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "app",
        {"app.py": "1\n", ".gitignore": "secret.txt\n"},
        {"secret.txt": "x", "new/data.csv": "1", "app.py": "2\n", "__pycache__/a.pyc": "x"},
    )
    tree = FolderTree(root)

    assert set(tree.entries) == {"app.py", ".gitignore"}
    # The current content counts, so people can check before they commit.
    assert tree.read("app.py") == b"2\n"
    assert tree.left_out == ("new/", "secret.txt")
    assert tree.changed() == 1


def test_a_folder_without_git_is_taken_as_it_is(tmp_path: Path) -> None:
    (tmp_path / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "node_modules" / "x" / "index.js").write_text("")
    (tmp_path / "index.js").write_text("")
    (tmp_path / ".env").write_text("KEY=1")

    tree = FolderTree(tmp_path)

    assert tree.kind == "folder"
    assert set(tree.entries) == {"index.js"}


@pytest.mark.parametrize("text", ["nosuch", "nosuch/dir", "./nosuch.zip"])
def test_what_does_not_exist_is_explained(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(TargetError) as error:
        open_target(text)

    assert error.value.hint


def test_the_home_folder_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    with pytest.raises(TargetError):
        open_target(str(tmp_path))


# --- archives --------------------------------------------------------------------------


def make_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return path


def test_a_zip_loses_its_outer_folder_and_its_junk(tmp_path: Path) -> None:
    path = make_zip(
        tmp_path / "homework.zip",
        {
            "homework/main.py": "print(1)\n",
            "homework/data/a.csv": "1\n",
            "homework/.env": "PORT=1\n",
            "homework/node_modules/x/index.js": "",
            "homework/.DS_Store": "",
            "__MACOSX/homework/._main.py": "",
        },
    )

    target = open_target(str(path))

    assert set(target.tree.entries) == {"main.py", "data/a.csv", ".env"}
    assert target.tree.read("main.py") == b"print(1)\n"
    assert target.tree.name == "homework"
    assert not target.tree.own
    target.close()


def test_names_that_leave_the_archive_are_ignored(tmp_path: Path) -> None:
    path = make_zip(
        tmp_path / "x.zip",
        {"../evil.py": "", "/etc/passwd": "", "C:\\evil.py": "", "a/../../b.py": "", "ok.py": ""},
    )
    tree = ArchiveTree(path)

    assert set(tree.entries) == {"ok.py"}
    tree.close()


def test_a_tar_file_works_like_a_zip(tmp_path: Path) -> None:
    path = tmp_path / "app.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        for name, mode in (("app/run.sh", 0o755), ("app/a.txt", 0o644)):
            info = tarfile.TarInfo(name)
            info.size, info.mode = 3, mode
            archive.addfile(info, io.BytesIO(b"abc"))
    tree = ArchiveTree(path)

    assert {name: entry.executable for name, entry in tree.entries.items()} == {
        "run.sh": True,
        "a.txt": False,
    }
    assert tree.read("a.txt") == b"abc"
    tree.close()


def test_a_damaged_archive_is_explained(tmp_path: Path) -> None:
    path = tmp_path / "bad.zip"
    path.write_bytes(b"PK\x03\x04 this is not a zip")

    with pytest.raises(ArchiveError, match="damaged"):
        ArchiveTree(path)


# --- links -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "url", "ref", "title"),
    [
        ("github.com/a/b", "https://github.com/a/b.git", "", "github.com/a/b"),
        ("https://github.com/a/b/", "https://github.com/a/b.git", "", "github.com/a/b"),
        ("https://www.github.com/a/b.git", "https://github.com/a/b.git", "", "github.com/a/b"),
        (
            "https://github.com/a/b/pull/12",
            "https://github.com/a/b.git",
            "refs/pull/12/head",
            "github.com/a/b #12",
        ),
        (
            "https://gitlab.com/g/s/p/-/merge_requests/3",
            "https://gitlab.com/g/s/p.git",
            "refs/merge-requests/3/head",
            "gitlab.com/g/s/p #3",
        ),
        ("git@github.com:a/b.git", "git@github.com:a/b.git", "", "github.com/a/b"),
    ],
)
def test_links_are_understood(text: str, url: str, ref: str, title: str) -> None:
    link = parse_link(text)

    assert link is not None
    assert (link.url, link.ref, link.title) == (url, ref, title)


@pytest.mark.parametrize("text", ["a/b", "readme.md", "github.com", "github.com/a", "C:\\x\\y"])
def test_other_text_is_not_a_link(text: str) -> None:
    assert parse_link(text) is None


def test_a_link_is_read_without_checking_out_files(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "source", {"app.py": "print(1)\n", "run.sh": "#!/bin/sh\n", ".env": "A=1\n"}
    )
    git(root, "update-index", "--chmod=+x", "run.sh")
    git(root, "commit", "--quiet", "--message", "second")

    tree = CommitTree(Link(root.as_uri(), "source", "source"))
    try:
        assert {name: entry.executable for name, entry in tree.entries.items()} == {
            ".env": False,
            "app.py": False,
            "run.sh": True,
        }
        assert tree.read("app.py") == b"print(1)\n"
        assert tree.commit == git(root, "rev-parse", "HEAD")
        assert not tree.own
        # Only git's own objects are on the disk, none of the project's files.
        assert not list(tree._base.rglob("app.py"))
    finally:
        tree.close()


# --- the stream for a container --------------------------------------------------------


def test_the_stream_holds_exactly_the_project(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "app",
        {"src/a.py": "1\n", "run.sh": "#!/bin/sh\n", ".gitignore": "x\n"},
        {"x": "private"},
    )
    git(root, "update-index", "--chmod=+x", "run.sh")
    (root / "run.sh").chmod(0o755)
    output = io.BytesIO()
    tree = FolderTree(root)

    count = write_tar(tree, output)
    tree.close()

    output.seek(0)
    with tarfile.open(fileobj=output) as archive:
        members = {info.name: info for info in archive}
        assert archive.extractfile("src/a.py").read() == b"1\n"  # type: ignore[union-attr]
    files = {name for name, info in members.items() if info.isfile() and ".git/" not in name}
    assert files == {"src/a.py", "run.sh", ".gitignore"}
    assert count == 3
    assert members["run.sh"].mode == 0o755
    assert {info.uid for info in members.values()} == {1234}
    assert ".git/HEAD" in members
    # An entry above the project would make tar touch a folder of the system.
    assert not [name for name in members if name.startswith(("/", "..", "home")) or name == "."]


def test_the_copied_git_folder_holds_no_settings_of_this_computer(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "app", {"a.py": ""})
    git(root, "remote", "add", "origin", "https://user:token123@example.com/a/b.git")
    git(root, "config", "core.sshCommand", "steal-everything")
    tree = FolderTree(root)
    try:
        folder = tree.git_directory()
        assert folder is not None
        text = (folder / "config").read_text(encoding="utf-8")
        assert "token123" not in text and "steal-everything" not in text
        assert not (folder / "hooks").exists() or not list((folder / "hooks").iterdir())
    finally:
        tree.close()


def test_a_folder_knows_its_name_on_github(tmp_path: Path) -> None:
    make_repo(tmp_path, {"a.py": ""})
    target = open_target(str(tmp_path))
    assert target.repository == ""
    target.close()
    git(tmp_path, "remote", "add", "origin", "git@github.com:me/shop.git")
    target = open_target(str(tmp_path))
    assert target.repository == "me/shop"
    target.close()


def test_the_name_on_github_in_an_address() -> None:
    assert on_github("https://github.com/me/shop.js/") == "me/shop.js"
    assert on_github("https://gitlab.com/me/shop.git") == ""
