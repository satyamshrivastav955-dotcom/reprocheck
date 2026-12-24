"""The GitHub Action's helper scripts, against a local stub of the GitHub API."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "action" / "upsert_comment.py"
MARKER = "<!-- reprocheck:comment -->"


class Stub(BaseHTTPRequestHandler):
    comments: list[dict] = []
    requests: list[tuple[str, str]] = []
    status = 200

    def _send(self, payload, code=None):
        code = code or 200
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        Stub.requests.append(("GET", self.path))
        page = 1 if "page=1" in self.path else 2
        self._send(Stub.comments if page == 1 else [])

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(length))
        Stub.requests.append(("POST", self.path))
        if Stub.status != 200:
            return self._send({"message": "denied"}, Stub.status)
        Stub.comments.append({"id": 99, "body": body["body"]})
        self._send({"id": 99}, 201)

    def do_PATCH(self):
        length = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(length))
        Stub.requests.append(("PATCH", self.path))
        for comment in Stub.comments:
            if self.path.endswith(str(comment["id"])):
                comment["body"] = body["body"]
        self._send({})

    def log_message(self, *args):
        pass


@pytest.fixture
def api():
    Stub.comments, Stub.requests, Stub.status = [], [], 200
    server = HTTPServer(("127.0.0.1", 0), Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def run(api_url, body_file):
    env = {
        **os.environ,
        "GH_TOKEN": "test-token",
        "REPO": "owner/name",
        "PR": "7",
        "GITHUB_API_URL": api_url,
    }
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(body_file)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_first_run_creates_then_later_runs_update_in_place(api, tmp_path):
    body = tmp_path / "body.md"
    body.write_text(f"{MARKER}\n### ReproCheck: REPRODUCIBLE\n", encoding="utf-8")
    first = run(api, body)
    assert first.returncode == 0 and "created" in first.stdout
    body.write_text(f"{MARKER}\n### ReproCheck: DRIFT DETECTED\n", encoding="utf-8")
    second = run(api, body)
    assert second.returncode == 0 and "updated comment 99" in second.stdout
    assert len(Stub.comments) == 1 and "DRIFT" in Stub.comments[0]["body"]
    assert [m for m, _ in Stub.requests].count("POST") == 1


def test_other_peoples_comments_are_left_alone(api, tmp_path):
    Stub.comments = [{"id": 5, "body": "looks good to me"}]
    body = tmp_path / "body.md"
    body.write_text("no marker here\n", encoding="utf-8")
    assert run(api, body).returncode == 0
    assert Stub.comments[0]["body"] == "looks good to me"
    assert len(Stub.comments) == 2 and MARKER in Stub.comments[1]["body"]


def test_a_read_only_token_fails_cleanly(api, tmp_path):
    Stub.status = 403
    body = tmp_path / "body.md"
    body.write_text(f"{MARKER}\nx\n", encoding="utf-8")
    result = run(api, body)
    assert result.returncode == 1
    assert "HTTP 403" in result.stderr and "Traceback" not in result.stderr


def test_missing_environment_is_a_usage_error(tmp_path):
    body = tmp_path / "body.md"
    body.write_text("x", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in {"GH_TOKEN", "REPO", "PR"}}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(body)], env=env, capture_output=True, text=True
    )
    assert result.returncode == 2


def test_action_manifest_is_well_formed():
    yaml = pytest.importorskip("yaml")
    document = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    assert document["runs"]["using"] == "composite"
    assert {"path", "profile", "artifacts", "vary", "fail-on"} <= set(document["inputs"])
    assert {"verdict", "receipt", "result", "sarif"} <= set(document["outputs"])
    for step in document["runs"]["steps"]:
        uses = step.get("uses", "")
        if uses:
            # Third-party actions are pinned to a full commit SHA, not a movable tag.
            assert "@" in uses and len(uses.split("@")[1].split()[0]) == 40, uses
        if step.get("shell"):
            assert "${{ inputs." not in step.get("run", ""), step.get("name")
