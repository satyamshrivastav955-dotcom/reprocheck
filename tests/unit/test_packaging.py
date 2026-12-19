"""The files that a release writes for Homebrew and Scoop."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).parents[2]


@pytest.fixture
def manifests() -> ModuleType:
    spec = importlib.util.spec_from_file_location("manifests", ROOT / "packaging" / "manifests.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_program_is_named_with_its_checksum(manifests: ModuleType, tmp_path: Path) -> None:
    for name in manifests.PROGRAMS.values():
        (tmp_path / name).write_bytes(name.encode())
    manifests.main("1.2.3", tmp_path)

    sums = dict(
        reversed(line.split("  ")) for line in (tmp_path / "SHA256SUMS").read_text().splitlines()
    )
    windows = "worksthere-windows-x64.exe"
    assert sums[windows] == hashlib.sha256(windows.encode()).hexdigest()

    formula = (tmp_path / "worksthere.rb").read_text()
    assert 'version "1.2.3"' in formula
    pairs = re.findall(r"/v1\.2\.3/(\S+)\"\n +sha256 \"(\w+)\"", formula)
    assert len(pairs) == 4 and all(sums[name] == value for name, value in pairs)

    scoop = json.loads((tmp_path / "worksthere.json").read_text())
    assert scoop["architecture"]["64bit"]["hash"] == sums[windows]
    assert "$version" in scoop["autoupdate"]["architecture"]["64bit"]["url"]


def test_a_missing_program_stops_the_release(manifests: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        manifests.main("1.2.3", tmp_path)


def test_the_programs_are_the_ones_that_the_workflow_builds(manifests: ModuleType) -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    built = set(re.findall(r"name: (worksthere-[\w-]+) }", text))
    assert built == {name.removesuffix(".exe") for name in manifests.PROGRAMS.values()}


def test_the_picture_shows_the_end_of_the_recording(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("picture", ROOT / "packaging/demo/picture.py")
    assert spec is not None and spec.loader is not None
    picture = importlib.util.module_from_spec(spec)
    sys.modules["picture"] = picture
    spec.loader.exec_module(picture)
    events = [
        (0.1, "\x1b[1;32m$\x1b[0m "),
        (0.5, "worksthere\r\n"),
        (0.6, "  \x1b[36m*\x1b[0m test\n    quiet"),
        (30.0, "\r\x1b[2K\x1b[1A\x1b[2K\r"),
        (30.1, "  test 1 < 2\r\n"),
    ]
    lines = [json.dumps({"width": 40, "height": 5}), *(json.dumps([t, "o", x]) for t, x in events)]
    (tmp_path / "a.cast").write_text("\n".join(lines), encoding="utf-8")

    _, _, shown = picture.frames(tmp_path / "a.cast")
    drawing = picture.picture(tmp_path / "a.cast")

    assert ["".join(x for x, _ in row).rstrip() for row in shown[-1][1]][:2] == [
        "$ worksthere",
        "  test 1 < 2",
    ]
    # Nobody has to wait for half a minute.
    assert shown[-1][0] < 5
    assert "test 1 &lt; 2" in drawing
