"""Where reports may be written, and which links on the way are refused."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from worksthere.application.storage import atomic_write, redirected, validate_output_paths
from worksthere.comparisons import capture_text_artifacts
from worksthere.verification.artifacts import collect_artifacts

SYSTEM = [Path("/", name) for name in ("tmp", "var", "bin", "lib") if Path("/", name).is_symlink()]


def link(path: Path, target: Path) -> Path:
    try:
        path.symlink_to(target, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"links are unavailable: {error}")
    return path


def test_a_report_is_not_written_through_a_link(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    report = link(tmp_path / "link", real) / "report.json"

    assert redirected(report)
    assert not redirected(real / "report.json")
    with pytest.raises(ValueError, match="symlink"):
        atomic_write(report, "{}")
    with pytest.raises(ValueError, match="symlinks"):
        validate_output_paths(real, str(report))
    assert not list(real.iterdir())


@pytest.mark.skipif(sys.platform == "win32" or not SYSTEM, reason="no links of the system here")
def test_links_of_the_system_are_followed() -> None:
    # On macOS every temporary folder is behind the link /var.
    assert not [path for path in SYSTEM if redirected(path / "folder" / "report.json")]


def test_a_workspace_may_be_behind_a_link(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "out.txt").write_text("built", encoding="utf-8")
    folder = link(tmp_path / "link", real)

    texts = capture_text_artifacts(folder, collect_artifacts(folder, ("out.txt",)))

    assert texts == {"out.txt": "built"}
