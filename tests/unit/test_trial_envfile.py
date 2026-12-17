"""``.env`` files are read, and real secrets in them are recognised."""

from __future__ import annotations

from pathlib import Path

import pytest

from worksthere.trial.envfile import read_env, secret_names
from worksthere.trial.tree import FolderTree

from .trial_projects import make_repo


def test_values_are_read_without_quotes_and_comments() -> None:
    text = "# note\nexport A=1\nB = 'two words' \nC=\"x # y\"\nD=plain # note\nE=\nnot a line\n"

    assert read_env(text) == {"A": "1", "B": "two words", "C": "x # y", "D": "plain", "E": ""}


@pytest.mark.parametrize(
    "line",
    [
        "OPENAI_API_KEY=sk-proj-Ab12Cd34Ef56Gh78Ij90Kl",
        "STRIPE=sk_live_51Hx8yZKJabcdef",
        "GITHUB=ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "AWS_ID=AKIAIOSFODNN7EXAMPLE",
        "SECRET_KEY=q8Zr71LmPx0Vw2Yt",
        "DATABASE_URL=postgres://app:Xk29sPq1@db.example.com:5432/app",
    ],
)
def test_real_secrets_are_recognised(line: str) -> None:
    assert secret_names(line) == [line.partition("=")[0]]


@pytest.mark.parametrize(
    "line",
    [
        "SECRET_KEY=changeme",
        "SECRET_KEY=your-secret-key-here",
        "SECRET_KEY=dev_only_not_a_secret_1",
        "API_KEY=<your key>",
        "API_KEY=",
        "DB_PASSWORD=postgres",
        "DATABASE_URL=postgres://postgres:postgres@localhost:5432/app",
        "DATABASE_URL=postgres://app:Xk29sPq1@127.0.0.1:5432/app",
        "REACT_APP_TITLE=My Shop 2024",
        "PORT=3000",
        "TOKEN_LIMIT=4096",
    ],
)
def test_values_for_development_are_not_secrets(line: str) -> None:
    assert secret_names(line) == []


def test_an_uncommitted_env_is_never_part_of_the_project(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "app", {"app.py": "", ".gitignore": ".env\n"}, {".env": "PORT=3000\n"}
    )

    assert set(FolderTree(root).entries) == {"app.py", ".gitignore"}


def test_a_committed_env_is_what_other_people_get(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "app", {"app.py": "", ".env": "PORT=3000\n"})
    tree = FolderTree(root)

    assert ".env" in tree.entries
    assert tree.read(".env") == b"PORT=3000\n"
    assert tree.exposed == {}


def test_a_committed_env_with_a_secret_stays_out(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "app", {"app.py": "", ".env": "API_KEY=q8Zr71LmPx0Vw2Yt\n"})
    tree = FolderTree(root)

    assert ".env" not in tree.entries
    assert tree.exposed == {".env": ["API_KEY"]}
