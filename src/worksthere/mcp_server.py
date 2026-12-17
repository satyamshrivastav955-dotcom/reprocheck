"""An MCP server that lets a coding agent ask "does this work on somebody else's computer?".

An agent works in a folder full of files that nobody else has.  Before it says that a
project works, ``check_project`` copies only what git would give to other people into a
clean container, installs, builds and tests there, and names what is missing.

The person who starts the server decides what it may do; an agent cannot change that:

* folders outside ``--root`` (by default the current one) cannot be read;
* projects run in a container, and only with ``--allow-local`` also on this computer;
* somebody else's project, given as a link, is refused without ``--allow-links``.

``--compare-builds`` adds the tools for comparing two builds bit by bit.  They run
nothing without ``--allow-execution`` and only the plan whose digest was shown.

Install with ``pip install "worksthere[mcp]"`` and start with ``worksthere-mcp``.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from . import __version__

if TYPE_CHECKING:
    from mcp.server import MCPServer

INSTRUCTIONS = """\
WorksThere answers one question: does this project work on somebody else's computer?

Use it before you say that a project works, and after you added a file, an import, a
dependency, a variable or a system library. Your own test run uses files and packages that
other people do not have; this check uses only what git would give them.

1. check_project(path) installs, builds and tests the project in a clean container. It can
   take minutes. plan_check(path) shows what would run, and runs nothing.
2. Read the verdict:
   works    A clean copy installs, builds and passes its tests, as the headline says.
   broken   Other people cannot use it as it is. Each entry of causes has a message and a
            fix. With fixes_verified true, all steps passed after exactly these changes.
            Without causes, look at failed_tests and errors: the tests themselves fail.
   unknown  Nothing was learned about the project; blocked_by or errors say why. Tell the
            user that. Do not report it as working or as broken.
3. After you changed something, check again. read_log(path) has the complete output.
Changes that are not committed count, but new files count only after git add.
"""

COMPARE_INSTRUCTIONS = """
The tools about reproducibility compare two builds bit by bit. Use them only when the user
asks whether a build is reproducible.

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


# --- does it work somewhere else? ------------------------------------------------------


def _session(target: str, *options: str) -> Any:
    from .trial.command import open_session

    return open_session([target, "--json", "--yes", *options])


def _target(target: str, roots: Sequence[Path], links: bool) -> str:
    """The project to look at, when the person allows it."""

    from .trial.targets import is_link, repository_of

    if is_link(target):
        if not links:
            raise ToolFailure(
                "Somebody else's project is not allowed here. The user can start this server "
                "with --allow-links; you cannot."
            )
        return target
    try:
        path = _inside(Path(target), roots)
        if path.is_dir():
            # The check reads the whole repository that the folder belongs to.
            _inside(repository_of(path), roots)
    except OSError:
        raise ToolFailure(f"{target} does not exist") from None
    return str(path)


def plan_check_payload(target: str) -> dict[str, Any]:
    from .trial.command import Refusal

    try:
        return dict(_session(target).describe(target))
    except Refusal as refusal:
        raise ToolFailure(" ".join(filter(None, (str(refusal), refusal.hint)))) from None


def check_payload(
    target: str,
    run: Sequence[str] = (),
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    twice: bool = False,
    local: bool = False,
) -> dict[str, Any]:
    from .trial.command import Refusal
    from .trial.report import as_dict

    options = [part for command in run for part in ("--run", command)]
    options += [
        part for name, value in (env or {}).items() for part in ("--env", f"{name}={value}")
    ]
    options += ["--timeout", str(timeout)] if timeout else []
    options += ["--twice"] if twice else []
    options += ["--local"] if local else []
    try:
        report = _session(target, *options).check(target)
    except Refusal as refusal:
        raise ToolFailure(" ".join(filter(None, (str(refusal), refusal.hint)))) from None
    return as_dict([report])


def log_payload(target: str, lines: int) -> str:
    from .trial.store import load

    saved = load(target)
    if saved is None:
        raise ToolFailure("this project was not checked yet; call check_project first")
    return "\n".join(saved.log.splitlines()[-max(1, min(lines, 5000)) :])


def build_server(
    *,
    roots: Sequence[Path] = (),
    allow_local: bool = False,
    allow_links: bool = False,
    compare_builds: bool = False,
    allow_execution: bool = False,
) -> Any:
    """Create the MCP server; the operator decides what it may do, not the agent."""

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
        instructions=INSTRUCTIONS + (COMPARE_INSTRUCTIONS if compare_builds else ""),
        version=__version__,
    )

    @server.tool(
        annotations=ToolAnnotations(
            title="Check whether a project works on somebody else's computer",
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        )
    )
    async def check_project(
        path: str,
        run: list[str] | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        twice: bool = False,
        local: bool = False,
    ) -> dict[str, Any]:
        """Install, build and test a clean copy of a project; say what other people miss.

        path: the project's folder, or a zip file. The copy has only what git would give to
        other people; the project itself is not changed. run: commands to use instead of
        the project's own tests. env: variables the project needs, such as a test key.
        timeout: seconds for each step (1200). twice: also build a second time and compare.
        local: run on this computer in an empty folder, for computers without a container
        engine; only when the user allowed it. Takes from seconds to many minutes.
        """

        if local and not allow_local:
            raise ToolFailure(
                "Running on this computer is not allowed. The user can start this server with "
                "--allow-local; you cannot."
            )
        target = _target(path, allowed, allow_links)
        return await asyncio.to_thread(
            check_payload, target, run or [], env or {}, timeout, twice, local
        )

    @server.tool(annotations=ToolAnnotations(title="Show what a check would run", **READ_ONLY))
    def plan_check(path: str) -> dict[str, Any]:
        """Show the commands, the image and where each command comes from. Runs nothing."""

        return plan_check_payload(_target(path, allowed, allow_links))

    @server.tool(annotations=ToolAnnotations(title="Read the log of the last check", **READ_ONLY))
    def read_log(path: str, lines: int = 200) -> str:
        """The last lines of everything that the project's commands printed."""

        return log_payload(_target(path, allowed, allow_links), lines)

    if compare_builds:
        _add_comparison(server, allowed, allow_execution)
    return server


# --- are two builds the same? ----------------------------------------------------------


def _add_comparison(
    server: MCPServer[Any], allowed: tuple[Path, ...], allow_execution: bool
) -> None:
    from mcp.types import ToolAnnotations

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


def main(argv: Sequence[str] | None = None) -> int:
    from .verification.engine import refuse_planted_programs

    refuse_planted_programs()
    parser = argparse.ArgumentParser(
        prog="worksthere-mcp",
        description="Lets a coding agent check whether a project works on other computers.",
    )
    parser.add_argument(
        "--allow-local",
        action="store_true",
        help="let checks run on this computer too, not only in a container",
    )
    parser.add_argument(
        "--allow-links",
        action="store_true",
        help="let checks download and run somebody else's project, in a container",
    )
    parser.add_argument(
        "--compare-builds",
        action="store_true",
        help="add the tools that compare two builds bit by bit",
    )
    parser.add_argument(
        "--allow-execution",
        action="store_true",
        help="let --compare-builds run its builds instead of only planning them",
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
        roots=[Path(item) for item in arguments.root],
        allow_local=arguments.allow_local,
        allow_links=arguments.allow_links,
        compare_builds=arguments.compare_builds,
        allow_execution=arguments.allow_execution,
    )
    places = ["containers", *(["this computer"] if arguments.allow_local else [])]
    print(f"worksthere-mcp: checks run in {' and on '.join(places)}", file=sys.stderr)
    server.run()
    return 0


__all__ = ["INSTRUCTIONS", "ToolFailure", "build_server", "main"]
