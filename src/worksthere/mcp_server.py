"""An MCP server that lets a coding agent ask "does this repository reproduce?".

The intended loop for an agent that is about to claim a project builds, or that its
change left the build intact:

1. ``plan_reproducibility_check``  read-only: what would run, in which image, and the
   ``contract_digest`` that binds that exact plan;
2. ``verify_reproducibility``      runs two independent clean Docker runs of that exact
   plan and returns a ``worksthere-result-v1`` verdict;
3. ``read_reproducibility_result`` re-reads or exports a saved receipt.

Execution is off unless the person who launched the server passed ``--allow-execution``;
an agent cannot grant itself that.  Even then the plan runs only in the Docker sandbox,
only for the digest it was shown, and only inside the allowed ``--root`` directories.
Only a ``reproducible`` verdict supports the claim; ``drift`` means do not make it.

Install with ``pip install "worksthere[mcp]"`` and start with ``worksthere-mcp``.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from . import __version__

INSTRUCTIONS = """\
WorksThere verifies that two independent clean runs of a project produce identical build
artifacts. Use it before you claim a project builds reproducibly, or that your change did
not make the build nondeterministic.

1. Call plan_reproducibility_check(path). It runs nothing. Read the commands, image and
   artifacts, and keep contract_digest.
2. Call verify_reproducibility(path, contract_digest). It runs the plan twice in Docker and
   can take minutes. If it reports execution_disabled, tell the user: a person must start
   the server with --allow-execution; you cannot enable it.
3. Trust only the verdict. "reproducible" supports the claim, under the recorded
   conditions listed in limitations. "drift" means artifacts differed: do not claim the
   build is reproducible; read causes (best evidence first) and their advice.
   "failed" and "inconclusive" mean no conclusion was reached.
Never edit a receipt or report a verdict you did not receive from a tool call.
"""

READ_ONLY = {"read_only_hint": True, "destructive_hint": False, "open_world_hint": False}


try:
    from mcp.server.mcpserver.exceptions import ToolError as _ToolError
except ImportError:  # pragma: no cover - the extra is not installed
    _ToolError = ValueError  # type: ignore[assignment,misc]


class ToolFailure(_ToolError):
    """A request the server refuses; the message is shown to the agent."""


def _roots(allowed: Sequence[Path]) -> tuple[Path, ...]:
    return tuple(path.expanduser().resolve() for path in allowed)


def _inside(path: Path, roots: Sequence[Path]) -> Path:
    resolved = path.expanduser().resolve(strict=True)
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise ToolFailure(
            "path is outside the directories this server may use: "
            + ", ".join(str(root) for root in roots)
        )
    return resolved


def list_profiles_payload() -> list[dict[str, Any]]:
    from .verification.profiles import all_profiles

    return [
        {
            "name": spec.name,
            "aliases": list(spec.aliases),
            "ecosystem": spec.ecosystem.value,
            "summary": spec.summary,
            "selected_automatically": spec.auto_detect is not None,
            "image": spec.image,
        }
        for spec in all_profiles()
    ]


def _configure(vary: str, skip_tests: bool, attribute: bool = False) -> tuple[str, ...]:
    from .application.contracts import set_include_tests, set_variation
    from .verification.variation import VariationError, parse_factors

    try:
        factors = parse_factors(vary)
    except VariationError as error:
        raise ToolFailure(str(error)) from error
    set_include_tests(not skip_tests)
    set_variation(factors, attribute)
    return factors


def plan_payload(
    path: Path,
    profile: str | None,
    artifacts: Sequence[str],
    vary: str,
    skip_tests: bool,
    attribute: bool,
) -> dict[str, Any]:
    from .application.contracts import execution_contract, freeze_plan
    from .verification.artifacts import normalize_artifact_paths
    from .verification.engine import pull_command
    from .verification.planner import ProfileError, select_artifacts

    _configure(vary, skip_tests, attribute)
    try:
        with freeze_plan(path, profile) as frozen:
            selected = normalize_artifact_paths(
                select_artifacts(frozen.plan.profile, tuple(artifacts), frozen.workspace)
            )
            contract = execution_contract(
                frozen, backend="docker", mode="experiment", artifacts=selected
            )
            plan = contract["plan"]
    except ProfileError as error:
        raise ToolFailure(f"no verification plan: {error}") from error
    image = contract.get("image_evidence")
    engine = contract.get("container_engine")
    reference = str(contract.get("image_reference"))
    return {
        "profile": frozen.plan.profile,
        "ecosystem": frozen.plan.ecosystem.value,
        "commands": plan["commands"] if isinstance(plan, dict) else [],
        "artifacts": list(selected),
        "image": contract.get("image_reference"),
        "image_installed": image is not None,
        "variation": contract.get("variation"),
        "limitations": list(frozen.plan.limitations),
        "contract_digest": contract["digest"],
        "ready": image is not None and bool(selected),
        "blockers": [
            text
            for text, active in (
                ("neither Docker nor Podman is installed; install one of them", engine is None),
                (
                    f"image {reference} is not installed; "
                    f"run: {pull_command(str(engine), reference)}",
                    engine is not None and image is None,
                ),
                ("no artifacts are selected; pass artifacts=[...]", not selected),
            )
            if active
        ],
        "nothing_executed": True,
    }


def verify_payload(
    path: Path,
    contract_digest: str,
    profile: str | None,
    artifacts: Sequence[str],
    vary: str,
    skip_tests: bool,
    attribute: bool,
) -> dict[str, Any]:
    from .cli import experiment_repository
    from .exports import build_result, view_receipt
    from .receipts.io import load_receipt
    from .receipts.validator import validate_receipt

    _configure(vary, skip_tests, attribute)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    receipt_path = path / ".worksthere" / "runs" / f"mcp-{stamp}.json"
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        experiment_repository(
            path,
            profile=profile,
            backend="docker",
            approved=True,
            allow_host_exec=False,
            artifact_paths=tuple(artifacts),
            receipt_path=str(receipt_path),
            show_plan=False,
            approval_digest=contract_digest,
        )
    except ValueError as error:
        raise ToolFailure(str(error)) from error
    if not receipt_path.exists():
        raise ToolFailure("the experiment finished without writing a receipt")
    receipt = load_receipt(receipt_path)
    validation = validate_receipt(receipt)
    result = build_result(view_receipt(receipt))
    result["receipt_path"] = str(receipt_path)
    result["receipt_integrity_valid"] = validation.valid
    return result


def read_payload(path: Path, output_format: str, repository: Path | None) -> dict[str, Any]:
    from .exports import ExportError, export_receipt
    from .receipts.io import ReceiptFormatError, load_receipt
    from .receipts.validator import validate_receipt

    try:
        receipt = load_receipt(path)
    except (ReceiptFormatError, OSError, ValueError) as error:
        raise ToolFailure(f"not a readable receipt: {error}") from error
    validation = validate_receipt(receipt)
    if not validation.valid:
        raise ToolFailure("receipt failed integrity validation: " + "; ".join(validation.errors))
    try:
        return export_receipt(receipt, output_format, repository)
    except ExportError as error:
        raise ToolFailure(str(error)) from error


def build_server(*, allow_execution: bool = False, roots: Sequence[Path] = ()) -> Any:
    """Create the MCP server; ``allow_execution`` is decided by the operator, not the agent."""

    try:
        from mcp.server import MCPServer
        from mcp.types import ToolAnnotations
    except ImportError as error:  # pragma: no cover - exercised only without the extra
        raise SystemExit(
            'The MCP server needs the optional dependency: pip install "worksthere[mcp]"'
        ) from error

    allowed = _roots(roots or [Path.cwd()])
    server = MCPServer(
        "worksthere",
        instructions=INSTRUCTIONS,
        version=__version__,
    )

    @server.tool(annotations=ToolAnnotations(title="List verification profiles", **READ_ONLY))
    def list_profiles() -> list[dict[str, Any]]:
        """List the ecosystems and build tools WorksThere can verify."""

        return list_profiles_payload()

    @server.tool(annotations=ToolAnnotations(title="Plan a reproducibility check", **READ_ONLY))
    def plan_reproducibility_check(
        path: str,
        profile: str | None = None,
        artifacts: list[str] | None = None,
        vary: str = "none",
        skip_tests: bool = False,
        attribute: bool = False,
    ) -> dict[str, Any]:
        """Show exactly what a reproducibility check would run, without running anything.

        Returns the commands, Docker image, artifacts to compare and a contract_digest that
        verify_reproducibility requires. vary: comma list of tz, locale, hostname, path,
        cpus, mtime, or all/none. skip_tests plans only the build.
        """

        return plan_payload(
            _inside(Path(path), allowed), profile, artifacts or [], vary, skip_tests, attribute
        )

    @server.tool(
        annotations=ToolAnnotations(
            title="Verify that two clean runs reproduce",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=True,
        )
    )
    async def verify_reproducibility(
        path: str,
        contract_digest: str,
        profile: str | None = None,
        artifacts: list[str] | None = None,
        vary: str = "none",
        skip_tests: bool = False,
        attribute: bool = False,
    ) -> dict[str, Any]:
        """Run the planned check twice in Docker and return a worksthere-result-v1 verdict.

        Pass the contract_digest from plan_reproducibility_check with the same other
        arguments. May take many minutes. Only verdict "reproducible" supports a claim.
        """

        if not allow_execution:
            return {
                "error": "execution_disabled",
                "message": (
                    "This server was started without --allow-execution. Ask the user to "
                    "restart it with that flag; an agent cannot enable execution."
                ),
            }
        resolved = _inside(Path(path), allowed)
        return await asyncio.to_thread(
            verify_payload,
            resolved,
            contract_digest,
            profile,
            artifacts or [],
            vary,
            skip_tests,
            attribute,
        )

    @server.tool(annotations=ToolAnnotations(title="Read a saved result", **READ_ONLY))
    def read_reproducibility_result(
        receipt_path: str, format: str = "result", repository: str | None = None
    ) -> dict[str, Any]:
        """Re-read a saved receipt as result, sarif, slsa or cyclonedx. Validates integrity."""

        return read_payload(
            _inside(Path(receipt_path), allowed),
            format,
            _inside(Path(repository), allowed) if repository else None,
        )

    return server


def main(argv: Sequence[str] | None = None) -> int:
    from .verification.engine import refuse_planted_programs

    refuse_planted_programs()
    parser = argparse.ArgumentParser(
        prog="worksthere-mcp",
        description="WorksThere MCP server (stdio). Plans are read-only; execution is opt-in.",
    )
    parser.add_argument(
        "--allow-execution",
        action="store_true",
        help="let verify_reproducibility run Docker experiments (default: plan-only)",
    )
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        metavar="DIR",
        help="directory tools may read (repeatable; default: the current directory)",
    )
    parser.add_argument("--version", action="version", version=f"worksthere-mcp {__version__}")
    arguments = parser.parse_args(argv)
    server = build_server(
        allow_execution=arguments.allow_execution,
        roots=[Path(item) for item in arguments.root],
    )
    print(
        "worksthere-mcp: execution "
        + ("ENABLED (docker only)" if arguments.allow_execution else "disabled (plan-only)"),
        file=sys.stderr,
    )
    server.run()
    return 0


__all__ = ["INSTRUCTIONS", "ToolFailure", "build_server", "main"]
