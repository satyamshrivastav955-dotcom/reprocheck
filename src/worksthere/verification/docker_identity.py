"""Read-only identity of an already installed container image; never pull implicitly.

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
    from .engine import container_engine, engine_environment, engine_image
    from .executor import sanitize_environment

    engine = container_engine()
    executable = shutil.which(engine) if engine else None
    if not executable or engine is None:
        return None
    # Inspect with the environment that execution uses, so that the identity comes
    # from the same daemon that will run the container (never an inherited DOCKER_HOST).
    environment = {**sanitize_environment(), **engine_environment(engine)}
    try:
        result = subprocess.run(
            [
                executable,
                "image",
                "inspect",
                "--format",
                '{"id":{{json .Id}},"os":{{json .Os}},"architecture":{{json .Architecture}}}',
                engine_image(engine, reference),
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
        if not isinstance(value, dict) or not isinstance(value.get("id"), str):
            return None
        # Podman leaves out the prefix that Docker prints.
        identity = "sha256:" + value["id"].removeprefix("sha256:")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", identity):
            return None
        if not all(
            isinstance(value.get(key), str) and value[key] for key in ("os", "architecture")
        ):
            return None
        return {"id": identity, "os": value["os"], "architecture": value["architecture"]}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
