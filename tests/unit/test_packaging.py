"""The files that a release writes for Homebrew and Scoop."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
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
