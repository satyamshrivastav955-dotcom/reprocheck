"""Files in Git LFS, with a server that exists only in these tests."""

from __future__ import annotations

import hashlib
import io
import json
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from worksthere.trial import largefiles
from worksthere.trial.remote import CommitTree, Link

from .trial_projects import make_repo

MODEL = b"\x00\x01" * 700
NAME = hashlib.sha256(MODEL).hexdigest()
POINTER = f"version https://git-lfs.github.com/spec/v1\noid sha256:{NAME}\nsize {len(MODEL)}\n"


def _server(content: bytes, href: str = "https://files.example.com/x") -> Callable[..., Any]:
    def answer(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        if request.full_url.endswith("/info/lfs/objects/batch"):
            assert isinstance(request.data, bytes)
            asked = json.loads(request.data)
            assert asked["operation"] == "download"
            files = [
                {**item, "actions": {"download": {"href": href, "header": {"X-Key": "1"}}}}
                for item in asked["objects"]
            ]
            return io.BytesIO(json.dumps({"objects": files}).encode())
        assert request.full_url == href
        assert request.get_header("X-key") == "1"
        return io.BytesIO(content)

    return answer


def test_a_pointer_is_recognised() -> None:
    assert largefiles.pointer(POINTER.encode()) == (NAME, len(MODEL))
    assert largefiles.pointer(MODEL) is None
    assert largefiles.pointer(b"version https://git-lfs.github.com/spec/v1\n") is None


def test_the_content_is_downloaded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _server(MODEL))

    found = largefiles.download("https://example.com/a/b", {NAME: len(MODEL)}, tmp_path)

    assert found[NAME].read_bytes() == MODEL


@pytest.mark.parametrize(
    ("content", "href", "url"),
    [
        (MODEL[:-1] + b"x", "https://files.example.com/x", "https://example.com/a/b.git"),
        (MODEL + b"more", "https://files.example.com/x", "https://example.com/a/b.git"),
        (MODEL, "http://192.168.1.1/x", "https://example.com/a/b.git"),
        (MODEL, "file:///etc/passwd", "https://example.com/a/b.git"),
        (MODEL, "https://files.example.com/x", "ssh://example.com/a/b.git"),
    ],
    ids=["changed", "too long", "no https", "a file", "ssh"],
)
def test_what_is_not_right_is_left_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: bytes, href: str, url: str
) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _server(content, href))

    assert largefiles.download(url, {NAME: len(MODEL)}, tmp_path) == {}
    assert not list(tmp_path.iterdir())


def test_no_answer_is_no_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def refuse(*_: Any, **__: Any) -> None:
        raise OSError("no network")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)

    assert largefiles.download("https://example.com/a/b", {NAME: 5}, tmp_path) == {}


def test_the_largest_files_are_left_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", _server(MODEL))
    wanted = {NAME: len(MODEL), "f" * 64: largefiles.MOST}

    assert set(largefiles.download("https://example.com/a/b", wanted, tmp_path)) == {NAME}


def test_a_linked_project_gets_its_large_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_repo(
        tmp_path / "source",
        {".gitattributes": "*.bin filter=lfs diff=lfs merge=lfs -text\n", "a.bin": POINTER},
    )
    (tmp_path / "have").mkdir()
    (tmp_path / "have" / NAME).write_bytes(MODEL)
    monkeypatch.setattr(
        largefiles, "download", lambda url, wanted, folder: {NAME: tmp_path / "have" / NAME}
    )

    tree = CommitTree(Link(root.as_uri(), "source", "source"))
    try:
        assert tree.entries["a.bin"].size == len(MODEL)
        assert tree.read("a.bin") == MODEL
        size, stream = tree.stream("a.bin")
        with stream:
            assert (size, stream.read()) == (len(MODEL), MODEL)
    finally:
        tree.close()
