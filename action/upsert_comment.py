"""Create or update the single WorksThere comment on a pull request.

Reads GH_TOKEN, REPO (owner/name) and PR (number) from the environment and the comment
body from argv[1].  The body starts with a marker so reruns edit the same comment instead
of adding a new one each push.  Exits non-zero (without raising a traceback) when the
token cannot write, which is normal for pull requests from forks.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

MARKER = "<!-- worksthere:comment -->"
API = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")


def call(method: str, url: str, token: str, body: dict[str, str] | None = None) -> object:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(  # noqa: S310 - GitHub-provided API host
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "worksthere-action",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        payload = response.read()
    return json.loads(payload) if payload else None


def main() -> int:
    token, repo, pull = (os.environ.get(name, "") for name in ("GH_TOKEN", "REPO", "PR"))
    if not (token and repo and pull and len(sys.argv) == 2):
        usage = "usage: GH_TOKEN=… REPO=owner/name PR=number upsert_comment.py BODY.md"
        print(usage, file=sys.stderr)
        return 2
    with open(sys.argv[1], encoding="utf-8") as stream:
        body = stream.read()
    if MARKER not in body:
        body = MARKER + "\n" + body
    base = f"{API}/repos/{repo}/issues"
    try:
        existing: object = []
        page = 1
        while page <= 10:
            comments = call("GET", f"{base}/{pull}/comments?per_page=100&page={page}", token)
            if not isinstance(comments, list) or not comments:
                break
            existing = comments
            found = next(
                (c for c in comments if isinstance(c, dict) and MARKER in str(c.get("body", ""))),
                None,
            )
            if found:
                call("PATCH", f"{base}/comments/{found['id']}", token, {"body": body})
                print(f"updated comment {found['id']}")
                return 0
            page += 1
        del existing
        call("POST", f"{base}/{pull}/comments", token, {"body": body})
        print("created comment")
        return 0
    except urllib.error.HTTPError as error:
        print(f"GitHub API refused the request: HTTP {error.code}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
