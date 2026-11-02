"""Descriptor ownership, workspace cleanup, mount quoting and the artifact guard."""

import io
import os
import stat
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import pytest

from reprocheck.cli import main
from reprocheck.discovery import adopt_descriptor
from reprocheck.verification.executor import _mount_field
from reprocheck.verification.workspace import MaterializedWorkspace
from tests.unit.test_experiment import _write_fixture


def test_adopt_descriptor_transfers_ownership_exactly_once(tmp_path):
    path = tmp_path / "f.txt"
    path.write_bytes(b"data")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    with adopt_descriptor(descriptor, "rb") as stream:
        assert stream.read() == b"data"
    with pytest.raises(OSError):
        os.fstat(descriptor)  # closed by the stream, and nobody closes it again


def test_adopt_descriptor_closes_the_descriptor_when_wrapping_fails(tmp_path):
    path = tmp_path / "f.txt"
    path.write_bytes(b"data")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    with pytest.raises(ValueError):
        adopt_descriptor(descriptor, "not-a-mode")
    with pytest.raises(OSError):
        os.fstat(descriptor)


def test_workspace_cleanup_removes_read_only_files(tmp_path):
    root = tmp_path / "workspace"
    nested = root / "a" / "b"
    nested.mkdir(parents=True)
    locked = nested / "locked.txt"
    locked.write_text("x")
    os.chmod(locked, stat.S_IREAD)
    os.chmod(nested, stat.S_IREAD | stat.S_IEXEC)
    with MaterializedWorkspace(path=root, source=tmp_path):
        pass
    assert not root.exists()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("src=/tmp/plain", "src=/tmp/plain"),
        ("src=/tmp/a,b", '"src=/tmp/a,b"'),
        ('src=/tmp/a"b', '"src=/tmp/a""b"'),
        ("src=/tmp/a,dst=/etc", '"src=/tmp/a,dst=/etc"'),
    ],
)
def test_mount_field_quotes_commas_and_quotes(value, expected):
    assert _mount_field(value) == expected


def test_approved_experiment_without_artifacts_is_rejected_before_any_run(tmp_path):
    root = tmp_path / "repository"
    root.mkdir()
    _write_fixture(root)
    out, err = io.StringIO(), io.StringIO()
    with (
        patch("reprocheck.cli.run_experiment") as run,
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = main(
            ["experiment", str(root), "--backend", "host", "--allow-host-exec", "--approve"]
        )
    assert code == 2
    assert "--artifact" in err.getvalue()
    run.assert_not_called()


def test_unapproved_experiment_without_artifacts_is_still_a_preview(tmp_path):
    root = tmp_path / "repository"
    root.mkdir()
    _write_fixture(root)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        assert main(["experiment", str(root), "--backend", "host", "--format", "json"]) == 1


def test_env_omission_message_does_not_name_variables():
    from reprocheck.verification.executor import SubprocessExecutor

    executor = SubprocessExecutor(backend="host")
    from reprocheck.models import CommandSpec

    with patch.dict(os.environ, {"MY_PRIVATE_THING_NAME": "v"}):
        _, limitations = executor._environment(CommandSpec(executable="x"))
    assert limitations
    assert all("MY_PRIVATE_THING_NAME" not in item for item in limitations)
