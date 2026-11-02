"""Generated-output directories are skipped at the root only; source named build/ is kept."""

from reprocheck.discovery import discover_repository
from reprocheck.fingerprint import fingerprint_repository
from reprocheck.verification.workspace import materialize_workspace


def _tree(root):
    (root / "src" / "pkg" / "build").mkdir(parents=True)
    (root / "src" / "pkg" / "build" / "__init__.py").write_text("X = 1\n")
    (root / "src" / "pkg" / "dist").mkdir()
    (root / "src" / "pkg" / "dist" / "tool.py").write_text("Y = 2\n")
    (root / "build").mkdir()
    (root / "build" / "artifact.bin").write_text("generated")
    (root / "dist").mkdir()
    (root / "dist" / "pkg.whl").write_text("generated")
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "node_modules" / "x" / "i.js").write_text("ignored")
    (root / "pyproject.toml").write_text("[project]\nname='p'\nversion='1'\n")


def test_nested_build_and_dist_packages_are_discovered_but_root_outputs_are_not(tmp_path):
    _tree(tmp_path)
    paths = {item.path for item in discover_repository(tmp_path).files}
    assert "src/pkg/build/__init__.py" in paths
    assert "src/pkg/dist/tool.py" in paths
    assert not any(path.startswith(("build/", "dist/", "node_modules/")) for path in paths)


def test_snapshot_keeps_nested_build_sources_and_fingerprint_covers_them(tmp_path):
    _tree(tmp_path)
    before = fingerprint_repository(tmp_path)
    with materialize_workspace(tmp_path) as snapshot:
        assert (snapshot / "src" / "pkg" / "build" / "__init__.py").read_text() == "X = 1\n"
        assert not (snapshot / "build").exists()
    (tmp_path / "src" / "pkg" / "build" / "__init__.py").write_text("X = 2\n")
    assert fingerprint_repository(tmp_path) != before
