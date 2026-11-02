"""Output capture keeps the end of long logs; Docker startup errors need real evidence."""

import io

import pytest

from reprocheck.verification.executor import _is_docker_startup_error, _OutputCollector


def _capture(data: bytes, maximum: int) -> str:
    collector = _OutputCollector(io.BytesIO(data), maximum)
    collector.start()
    collector.join()
    return collector.value()


def test_long_output_keeps_head_and_tail_within_the_bound():
    value = _capture(b"HEAD" + b"x" * 1000 + b"TAIL", 30)
    assert len(value) == 30
    assert value.startswith("HEAD") and value.endswith("TAIL")
    assert "<TRUNCATED>" in value


def test_test_runner_summary_at_the_end_survives_large_output():
    lines = b"".join(b"line %d\n" % index for index in range(20000))
    value = _capture(lines + b"=== 2 failed, 118 passed ===\n", 64 * 1024)
    assert len(value.encode()) <= 64 * 1024
    assert value.startswith("line 0\n")
    assert value.rstrip().endswith("=== 2 failed, 118 passed ===")
    assert "<TRUNCATED>" in value


@pytest.mark.parametrize(("data", "maximum"), [(b"short", 30), (b"a" * 30, 30), (b"", 5)])
def test_output_within_the_bound_is_kept_unchanged(data, maximum):
    assert _capture(data, maximum) == data.decode()


def test_zero_bound_never_raises():
    assert _capture(b"abc", 0) == ""


@pytest.mark.parametrize(
    ("stderr", "code", "expected"),
    [
        ("docker: Error response from daemon: OCI runtime create failed", 125, True),
        ("Cannot connect to the Docker daemon at unix:///var/run/docker.sock", 1, True),
        ("docker: Cannot connect to the Docker daemon", 1, True),
        ("The command 'docker' could not be found in this WSL 2 distro.", 127, True),
        # A successful command is never an infrastructure error, whatever it prints.
        ("docker: Error response from daemon", 0, False),
        # Output that merely mentions the words is not a client failure.
        ("test_x: saw 'Error response from daemon' in the log", 1, False),
        ("AssertionError: expected docker: error", 1, False),
        # An exit code the Docker client never uses is the project's own failure.
        ("docker: Error response from daemon", 2, False),
    ],
)
def test_docker_startup_error_needs_a_client_prefix_and_client_exit_code(stderr, code, expected):
    assert _is_docker_startup_error(stderr, code) is expected


def test_image_inspection_uses_the_same_sanitized_environment_as_execution(monkeypatch):
    import subprocess

    from reprocheck.verification import docker_identity

    seen = {}

    def fake_run(argv, **kwargs):
        seen["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(argv, 1, b"", b"")

    monkeypatch.setenv("DOCKER_HOST", "tcp://elsewhere:2375")
    monkeypatch.setenv("SOME_SECRET_TOKEN", "x")
    monkeypatch.setattr(docker_identity.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(docker_identity.subprocess, "run", fake_run)
    assert docker_identity.inspect_image("img:tag") is None
    assert seen["env"] is not None
    assert "DOCKER_HOST" not in seen["env"] and "SOME_SECRET_TOKEN" not in seen["env"]
    assert "PATH" in seen["env"]
