"""Read-only identity of an already installed Docker image; never pull implicitly.

Image IDs bind locally available immutable content. Missing image/daemon evidence
remains explicit and cannot establish environment equivalence.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

from ..models import JSONValue


def inspect_image(reference: str) -> dict[str, JSONValue] | None:
    from .executor import sanitize_environment

    executable = shutil.which("docker")
    if not executable:
        return None
    # Inspect with the environment that execution uses, so that the identity comes
    # from the same daemon that will run the container (never an inherited DOCKER_HOST).
    environment = sanitize_environment()
    try:
        result = subprocess.run(
            [
                executable,
                "image",
                "inspect",
                "--format",
                '{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}}}',
                reference,
            ],
            capture_output=True,
            timeout=5,
            check=False,
            shell=False,
            env=environment,
        )
        if result.returncode != 0 or len(result.stdout) > 4096:
            return None
        value = json.loads(result.stdout)
        if not isinstance(value, dict) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", value.get("id", "")
        ):
            return None
        if not all(
            isinstance(value.get(key), str) and value[key] for key in ("os", "architecture")
        ):
            return None
        return {"id": value["id"], "os": value["os"], "architecture": value["architecture"]}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
