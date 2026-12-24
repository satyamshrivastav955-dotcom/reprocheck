"""The clean room must hold what somebody else receives, and nothing else."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from worksthere import source
from worksthere.application.contracts import freeze_plan
from worksthere.discovery import discover_repository
from worksthere.fingerprint import fingerprint_repository
from worksthere.source import files_left_out, resolve_link, select_source
from worksthere.terminal.render import render_plan
from worksthere.verification.executor import execute_plan
from worksthere.verification.planner import ProfileError
from worksthere.verification.workspace import WorkspaceError, materialize_workspace

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = (tmp_path / "project").resolve()
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    return root


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())


def commit(root: Path, *paths: str) -> None:
    git(root, "add", "-f", "--", *paths)
    git(root, "commit", "-qm", "x")


def copied(root: Path) -> dict[str, bytes]:
    with materialize_workspace(root) as workspace:
        assert fingerprint_repository(workspace) == fingerprint_repository(root)
        return {
            path.relative_to(workspace).as_posix(): path.read_bytes()
            for path in workspace.rglob("*")
            if path.is_file()
        }


def test_only_committed_files_reach_the_clean_room(repo: Path) -> None:
    write(
        repo,
        {
            "app.py": "import helper\n",
            "helper.py": "x = 1\n",
            "notes.txt": "draft\n",
            ".gitignore": "helper.py\n",
            "dist/bundle.js": "committed output\n",
        },
    )
    commit(repo, "app.py", ".gitignore", "dist/bundle.js")
    assert set(copied(repo)) == {"app.py", ".gitignore", "dist/bundle.js"}
    assert files_left_out(repo) == ("helper.py", "notes.txt")


def test_a_forgotten_file_makes_the_run_fail(repo: Path) -> None:
    """The promise of the tool: works here, broken for everyone else."""

    write(
        repo,
        {
            "pyproject.toml": "[project]\nname='p'\nversion='1'\n",
            "test_app.py": "import unittest, helper\n",
            "helper.py": "x = 1\n",
            "worksthere.toml": "[generic]\n[[generic.commands]]\n"
            'argv = ["python", "-c", "import helper"]\n',
        },
    )
    commit(repo, "pyproject.toml", "test_app.py", "worksthere.toml")

    def run() -> str:
        with freeze_plan(repo, "generic") as frozen:
            result = execute_plan(
                frozen.plan,
                approved=True,
                allow_host_exec=True,
                backend="host",
                workspace_source=frozen.workspace,
            )
            return result.status.value

    assert run() == "fail"
    commit(repo, "helper.py")
    assert run() == "pass"


def test_env_never_enters_the_workspace(repo: Path) -> None:
    files = {"app.py": "1\n", ".env": "TOKEN=x\n", "api/.env": "TOKEN=y\n", ".env.example": "T=\n"}
    write(repo, files)
    commit(repo, *files)
    assert set(copied(repo)) == {"app.py", ".env.example"}
    assert select_source(repo).private == (".env", "api/.env")
    assert any(".env" in note for note in select_source(repo).notes())


def test_env_never_enters_the_workspace_without_git(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    write(
        root,
        {
            "app.py": "1\n",
            ".env": "TOKEN=x\n",
            ".env.local": "TOKEN=x\n",
            ".env.example": "TOKEN=\n",
            "id_rsa": "key\n",
            "venv/lib.py": "junk\n",
            "node_modules/a/i.js": "junk\n",
        },
    )
    assert set(copied(root)) == {"app.py", ".env.example"}
    assert select_source(root).mode == "folder"
    # The scanner still sees a secret file so that it can warn about it.
    assert ".env" in {item.path for item in discover_repository(root).files}


def test_working_tree_edits_are_used_and_deleted_files_reported(repo: Path) -> None:
    write(repo, {"a.txt": "old\n", "gone.txt": "x\n"})
    commit(repo, "a.txt", "gone.txt")
    write(repo, {"a.txt": "new\n"})
    (repo / "gone.txt").unlink()
    assert copied(repo) == {"a.txt": b"new\n"}
    assert select_source(repo).deleted == ("gone.txt",)


def test_checkout_line_endings_do_not_leak_into_the_clean_room(repo: Path) -> None:
    write(repo, {"run.sh": "a\nb\n", "win.bat": "a\r\n", ".gitattributes": "*.bat text eol=crlf\n"})
    commit(repo, "run.sh", "win.bat", ".gitattributes")
    write(repo, {"run.sh": "a\r\nb\r\n"})
    # With autocrlf off, git would really commit those CRLF bytes, so keep them.
    assert copied(repo)["run.sh"] == b"a\r\nb\r\n"
    git(repo, "config", "core.autocrlf", "true")
    files = copied(repo)
    assert files["run.sh"] == b"a\nb\n"
    assert files["win.bat"] == b"a\r\n"


def test_line_ending_conversion_survives_chunk_boundaries(tmp_path: Path) -> None:
    path = tmp_path / "f"
    path.write_bytes(b"a\r\n\r\nb\rc\r")
    for size in range(1, 6):
        with path.open("rb") as stream:
            assert b"".join(source.lf_chunks(stream, True, size)) == b"a\n\nb\rc\r"


def test_subfolder_of_a_repository_uses_its_own_tracked_files(repo: Path) -> None:
    write(repo, {"pkg/a.py": "1\n", "pkg/local.py": "2\n", "other.py": "3\n"})
    commit(repo, "pkg/a.py", "other.py")
    assert set(copied(repo / "pkg")) == {"a.py"}
    assert files_left_out(repo / "pkg") == ("local.py",)


def test_nothing_tracked_falls_back_to_the_folder_and_says_so(repo: Path) -> None:
    write(repo, {"a.py": "1\n"})
    selection = select_source(repo)
    assert selection.mode == "folder"
    assert "tracked by git yet" in (selection.reason or "")
    assert "cannot be detected" in selection.notes()[0]


def test_missing_git_falls_back_and_says_so(repo: Path, monkeypatch) -> None:
    write(repo, {"a.py": "1\n", "b.py": "2\n"})
    commit(repo, "a.py")
    monkeypatch.setattr(source, "find_tool", lambda name: None)
    selection = select_source(repo)
    assert (selection.mode, selection.reason) == ("folder", "git is not installed")


def test_programs_in_the_current_directory_are_never_used(tmp_path: Path, monkeypatch) -> None:
    planted = tmp_path / ("git.exe" if os.name == "nt" else "git")
    planted.write_text("planted")
    planted.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join([".", ""]))
    assert source.find_tool("git") is None


def test_repository_config_cannot_start_a_program(repo: Path) -> None:
    write(repo, {"a.py": "1\n"})
    commit(repo, "a.py")
    marker = repo.parent / "ran"
    hook = repo.parent / "hook.sh"
    hook.write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n", newline="\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", hook.as_posix())
    assert select_source(repo).mode == "git"
    files_left_out(repo)
    assert not marker.exists()


def test_plan_names_the_files_nobody_else_has(repo: Path) -> None:
    write(
        repo, {"go.mod": "module x\n", "main.go": "package main\n", "secret.go": "package main\n"}
    )
    commit(repo, "go.mod", "main.go")
    with freeze_plan(repo) as frozen:
        assert frozen.source_mode == "git"
        text = render_plan(frozen.plan, backend="host", left_out=frozen.left_out, width=100)
    assert "secret.go (not in git, so nobody else has it)" in text


def test_uncommitted_manifest_is_named_in_the_error(repo: Path) -> None:
    write(repo, {"main.go": "package main\n", "go.mod": "module x\n", "notes.txt": "x\n"})
    commit(repo, "main.go")
    with pytest.raises(ProfileError, match="not in git, so not considered: go.mod$"):
        with freeze_plan(repo):
            pass


@pytest.mark.parametrize(
    ("links", "path", "expected"),
    [
        ({"a": "b/c"}, "a", "b/c"),
        ({"d/a": "../b"}, "d/a", "b"),
        ({"a": "b", "b": "c"}, "a", "c"),
        ({"dir": "real"}, "dir/x", "real/x"),
        ({"up": "."}, "up", "."),
        ({"a": "../x"}, "a", None),
        ({"a": "/etc/passwd"}, "a", None),
        ({"a": "C:/x"}, "a", None),
        ({"a": "b", "b": "a"}, "a", None),
        ({"dir": "real/deep", "x": "dir/../../../y"}, "x", None),
    ],
)
def test_links_are_followed_without_touching_the_disk(links, path, expected) -> None:
    assert resolve_link(path, links) == expected


def _link(path: Path, target: str, *, directory: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")


def test_links_inside_the_project_are_kept(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    write(root, {"docs/guide.md": "guide\n", "lib/a.py": "1\n"})
    _link(root / "README.md", "docs/guide.md")
    _link(root / "alias", "lib", directory=True)
    _link(root / "broken", "nowhere")
    with materialize_workspace(root) as workspace:
        assert (workspace / "README.md").read_text() == "guide\n"
        assert (workspace / "alias" / "a.py").read_text() == "1\n"
        assert not (workspace / "broken").exists()
        assert fingerprint_repository(workspace) == fingerprint_repository(root)
        # The two-run comparison copies the snapshot again.
        with materialize_workspace(workspace) as again:
            assert (again / "alias" / "a.py").read_text() == "1\n"
            assert fingerprint_repository(again) == fingerprint_repository(root)


def test_a_link_to_a_private_file_copies_nothing(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    write(root, {".env": "TOKEN=x\n", "a.py": "1\n"})
    _link(root / "config", ".env")
    with materialize_workspace(root) as workspace:
        assert not (workspace / "config").exists()


def test_a_link_out_of_the_project_is_refused(tmp_path: Path) -> None:
    root = (tmp_path / "p").resolve()
    write(root, {"a.py": "1\n"})
    (tmp_path / "secret").write_text("s")
    _link(root / "leak", "../secret")
    with pytest.raises(WorkspaceError, match="outside the project.*leak"):
        materialize_workspace(root)


def test_a_link_stored_as_text_by_git_for_windows_still_works(repo: Path) -> None:
    write(repo, {"docs/guide.md": "guide\n", "README.md": "docs/guide.md"})
    commit(repo, "docs/guide.md")
    blob = subprocess.run(
        ["git", "hash-object", "-w", "README.md"], cwd=repo, check=True, capture_output=True
    ).stdout.decode()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob.strip()},README.md")
    assert select_source(repo).links == {"README.md": "docs/guide.md"}
    with materialize_workspace(repo) as workspace:
        assert (workspace / "README.md").read_text() == "guide\n"
