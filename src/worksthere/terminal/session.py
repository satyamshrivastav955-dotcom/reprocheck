"""An optional terminal workspace over the same deterministic CLI services."""

from __future__ import annotations

import argparse
import json
import shlex
import signal
import sys
import threading
import time
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from ..application.contracts import execution_contract, freeze_plan
from ..application.events import WorkflowEvent
from ..application.scan import scan_repository
from ..application.storage import atomic_write, evidence_path, validate_output_paths
from ..discovery import resolve_repository_root
from ..models import Report, dumps_json
from ..reporting import render_json
from ..verification.artifacts import normalize_artifact_paths
from ..verification.planner import select_artifacts
from .render import render_findings, render_plan
from .style import color_enabled, safe_text, terminal_width, wrap

if TYPE_CHECKING:
    from rich.status import Status

HELP = """WorksThere Interactive Commands:

  Workflow & Verification
    /scan [PATH]        Inspect static reproducibility signals and configuration
    /plan [options]     Review commands, container image, network phases, and limits
    /run [options]      Review execution contract and execute with explicit approval

  Investigation & Evidence
    /findings           Expand actionable evidence, locations, and suggested fixes (Ctrl+O)
    /diff               Inspect artifact differences from the last experiment
    /receipt            Show the saved evidence receipt path
    /history            List recorded verification and experiment runs in this repository

  Workspace Navigation
    /open PATH          Switch active repository context
    /help               Show these commands
    /quit               Leave the workspace (Ctrl+D; /exit also accepted)

  Run Options:
    --profile PROFILE   Target profile (python-uv, node-npm, rust-cargo, go, maven, ...)
    --local             Run on this computer from an empty home, without a container
    --backend BACKEND   docker (default: a Docker or Podman container) or host
    --mode MODE         verify (single run) or experiment (dual-run comparison)
    --artifact PATH     Tracked artifact path to capture and compare (repeatable)
    --approve           Pre-approve plan execution without interactive prompt
    --allow-host-exec   Permit host execution (requires typed confirmation)
    --skip-tests        Plan acquisition and build only, not the project test suite

  Keyboard Shortcuts:
    Tab completes commands and paths. Up/Down recalls input. Ctrl+C cancels a run.
    Ctrl+O toggles detailed findings view. Ctrl+D exits the interactive workspace.
"""


def render_workspace_banner(
    root: Path,
    version: str,
    *,
    plain: bool = False,
    color: bool = False,
    width: int = 80,
) -> str:
    """Welcome for the optional prompt: the shared welcome plus local context."""

    from ..verification.engine import container_engine
    from ..welcome import render_welcome

    engine = container_engine()
    backend = f"{engine} found" if engine else "no Docker or Podman; add --local to /run"
    return render_welcome(
        version,
        color=color and not plain,
        width=width,
        plain=plain,
        allow_wordmark=False,
        extra=(
            "",
            f"  Project:  {safe_text(root.name)}",
            f"  Backend:  {backend}",
            "  Prompt:   /scan /plan /run /help; Ctrl+D exits",
        ),
    )


def split_input(value: str) -> list[str]:
    """Accept quoted paths and retain native Windows backslashes."""
    lexer = shlex.shlex(value, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.escape = ""
    return list(lexer)


def _ask_approval(*, host: bool) -> bool:
    message = (
        "Type 'run on host' to accept local execution and run this plan: "
        if host
        else "Run this exact plan? [y/N] "
    )
    answer = input(message).strip().lower()
    return answer == "run on host" if host else answer in {"y", "yes"}


def guided_run(
    repository: Path,
    *,
    profile: str | None = None,
    backend: str = "docker",
    mode: str = "verify",
    artifacts: tuple[str, ...] = (),
    approved: bool = False,
    allow_host_exec: bool = False,
    receipt_path: str | None = None,
    approval_digest: str | None = None,
    interactive: bool = False,
    plain: bool = False,
    color: str = "auto",
) -> Report | None:
    """Review one captured plan; execution revalidates that exact contract."""
    from ..cli import _validate_approval, experiment_repository, verify_repository

    if mode == "experiment":
        artifacts = select_artifacts(profile, tuple(artifacts), repository)
    selected = normalize_artifact_paths(artifacts)
    if mode not in {"verify", "experiment"} or backend not in {"host", "docker"}:
        raise ValueError("Unsupported workflow mode or backend.")
    if mode == "verify" and selected:
        raise ValueError("Use --mode experiment to compare selected artifacts.")
    with freeze_plan(repository, profile) as frozen:
        contract = execution_contract(frozen, backend=backend, mode=mode, artifacts=selected)
        validate_output_paths(repository, receipt_path, artifacts=selected)
        _validate_approval(contract, approval_digest)
        approved = approved or approval_digest is not None
        sys.stderr.write(
            render_plan(
                frozen.plan,
                contract=contract,
                backend=backend,
                mode=mode,
                artifacts=selected,
                width=terminal_width(sys.stderr),
                color=not plain and color_enabled(sys.stderr, color),
                target=str(repository),
                subject=frozen.repository.name,
                left_out=frozen.left_out,
                chosen_profile=profile,
            )
        )
        if mode == "experiment" and not selected:
            raise ValueError("Select outputs with --artifact PATH before running an experiment.")
        if not frozen.plan.commands:
            raise ValueError("No executable verification plan is available for this repository.")
        if not approved or (backend == "host" and not allow_host_exec):
            if not interactive:
                print(
                    "  Execution requires --approve; host also requires --allow-host-exec.",
                    file=sys.stderr,
                )
                return None
            if not _ask_approval(host=backend == "host"):
                print("  Plan kept for review. No target commands executed.", file=sys.stderr)
                return None
            approved = True
            allow_host_exec = backend == "host"

        frozen.validate()
        identifier = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
        output_path = (
            Path(receipt_path)
            if receipt_path
            else evidence_path(frozen.repository, "runs", identifier, "receipt.json")
        )
        cancellation = threading.Event()
        started = time.monotonic()
        status: Status | None = None
        if interactive and not plain and color_enabled(sys.stderr, color):
            try:
                from rich.console import Console

                status = Console(file=sys.stderr).status("Preparing run", spinner="dots")
            except ImportError:
                pass

        def progress(event: WorkflowEvent) -> None:
            label = safe_text(
                f"{event.run_id} / {event.message} / {time.monotonic() - started:.1f}s"
            )
            if status is not None:
                status.update(label)
            if event.kind in {"command_started", "command_finished", "run_finished", "comparison"}:
                text = "\n".join(wrap(label, terminal_width(sys.stderr), "  "))
                if status is not None:
                    status.console.print(text, markup=False, highlight=False)
                else:
                    print(text, file=sys.stderr)

        previous_handler: Any = None
        handle_signals = threading.current_thread() is threading.main_thread()
        if handle_signals:
            previous_handler = signal.getsignal(signal.SIGINT)

            def cancel(signum: int, frame: object) -> None:
                cancellation.set()

            signal.signal(signal.SIGINT, cancel)
        try:
            with status if status is not None else nullcontext():
                options: dict[str, Any] = {
                    "profile": profile,
                    "backend": backend,
                    "approved": approved,
                    "allow_host_exec": allow_host_exec,
                    "receipt_path": str(output_path),
                    "frozen": frozen,
                    "event_sink": progress,
                    "cancellation": cancellation,
                    "show_plan": False,
                    "reviewed_contract": contract,
                }
                if mode == "experiment":
                    report = experiment_repository(
                        frozen.repository, artifact_paths=selected, **options
                    )
                else:
                    report = verify_repository(frozen.repository, **options)
        finally:
            if handle_signals:
                signal.signal(signal.SIGINT, previous_handler)
        if cancellation.is_set():
            report = replace(report, summary={**report.summary, "workflow_canceled": True})
        # One bounded, portable receipt plus a complete local report per run.
        local_report = evidence_path(frozen.repository, "runs", identifier, "report.json")
        atomic_write(local_report, render_json(report))
        if cancellation.is_set():
            print(
                "  Canceled. Partial evidence saved; verification is not established.",
                file=sys.stderr,
            )
        return report


def _saved_history(repository: Path) -> str:
    directory = evidence_path(repository, "runs")
    if not directory.exists():
        return "  No saved runs yet. Start with /run.\n"
    rows: list[str] = []
    # Read only our bounded reports, never follow a redirected history entry.
    for entry in sorted(directory.iterdir(), key=lambda path: path.name, reverse=True)[:20]:
        if not entry.is_dir() or entry.is_symlink() or entry.is_junction():
            continue
        path = evidence_path(repository, "runs", entry.name, "report.json")
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                continue
            summary = json.loads(path.read_text(encoding="utf-8"))["summary"]
            outcome = summary.get("experiment_status") or summary.get("verification_status")
            rows.append(f"  {entry.name}  {safe_text(outcome)}")
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return "\n".join(rows) + "\n" if rows else "  No readable saved runs.\n"


def _arguments(command: str, tokens: list[str], repository: Path) -> argparse.Namespace:
    from ..cli import _argument_parser

    if not tokens or tokens[0].startswith("-"):
        tokens = [str(repository), *tokens]
    else:
        path = Path(tokens[0]).expanduser()
        if not path.is_absolute():
            tokens = [str(repository / path), *tokens[1:]]
    from ..application.contracts import set_include_tests

    parsed = _argument_parser().parse_args([command, *tokens])
    set_include_tests(not getattr(parsed, "skip_tests", False))
    from ..application.contracts import set_resources, set_variation
    from ..verification.variation import parse_factors

    set_resources(getattr(parsed, "docker_cpus", None), getattr(parsed, "docker_memory", None))
    from ..application.contracts import set_timeout

    set_timeout(getattr(parsed, "timeout", None))

    set_variation(
        parse_factors(getattr(parsed, "vary", "none")), getattr(parsed, "attribute", False)
    )
    return parsed


def launch_session(repository: Path, *, plain: bool = False, color: str = "auto") -> int:
    """A persistent prompt with progressive disclosure and shared services."""
    from ..cli import _ensure_utf8_stdout

    _ensure_utf8_stdout()
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.application import run_in_terminal
        from prompt_toolkit.completion import (
            Completer,
            Completion,
            PathCompleter,
        )
        from prompt_toolkit.document import Document
        from prompt_toolkit.formatted_text import FormattedText
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.shortcuts import print_formatted_text
        from prompt_toolkit.styles import Style

        from .history import SafeFileHistory
    except ImportError:
        print(
            'Interactive workspace needs the terminal extra: pip install "worksthere[terminal]" '
            "or uv sync --extra terminal.",
            file=sys.stderr,
        )
        return 2

    from ..cli import VERSION, _ParserExit, _render, _UsageError, _write_or_print

    try:
        root = resolve_repository_root(repository)
        history_file = evidence_path(root, "input-history")
    except (OSError, ValueError) as error:
        print(f"worksthere: {safe_text(error)}", file=sys.stderr)
        return 2
    enabled = not plain and color_enabled(sys.stdout, color)
    banner = render_workspace_banner(
        root, VERSION, plain=plain, color=enabled, width=terminal_width(sys.stdout)
    )
    print(banner, end="")
    latest: Report | None = None
    bindings = KeyBindings()

    def details() -> None:
        print(
            render_findings(latest, width=terminal_width(), color=enabled)
            if latest
            else "  Run /scan first.",
            end="\n",
        )

    @bindings.add("c-o")
    def expand(event: Any) -> None:
        run_in_terminal(details)

    commands = [
        "/scan",
        "/plan",
        "/run",
        "/findings",
        "/diff",
        "/receipt",
        "/history",
        "/open",
        "/help",
        "/quit",
        "/exit",
    ]

    class WorkspaceCompleter(Completer):
        def get_completions(self, document: Document, complete_event: Any) -> Any:
            value = document.text_before_cursor
            if " " not in value:
                for command in commands:
                    if command.startswith(value):
                        yield Completion(command, start_position=-len(value))
                return
            word = document.get_word_before_cursor(WORD=True)
            if word.startswith("--"):
                for flag in (
                    "--profile",
                    "--local",
                    "--backend",
                    "--mode",
                    "--artifact",
                    "--approve",
                    "--allow-host-exec",
                    "--skip-tests",
                ):
                    if flag.startswith(word):
                        yield Completion(flag, start_position=-len(word))
                return
            paths = PathCompleter(expanduser=True, get_paths=lambda: [str(root)])
            yield from paths.get_completions(Document(word), complete_event)

    def create_session(history_path: Path) -> PromptSession[str]:
        return PromptSession(
            completer=WorkspaceCompleter(),
            history=SafeFileHistory(str(history_path)),
            key_bindings=bindings,
            complete_while_typing=False,
            style=Style.from_dict(
                {
                    "brand": "bold ansicyan" if enabled else "",
                    "bracket": "ansibrightblack" if enabled else "",
                    "target": "bold ansigreen" if enabled else "",
                    "prompt": "bold ansicyan" if enabled else "",
                    "bottom-toolbar": "ansibrightblack" if enabled else "",
                }
            ),
            bottom_toolbar=lambda: (
                safe_text(
                    (
                        " ● ready  │  local evidence · exact-byte comparison  "
                        "│  Tab complete · Ctrl+O details · Ctrl+D exit "
                    )
                    if (getattr(sys.stdout, "encoding", "utf-8") or "utf-8")
                    .lower()
                    .startswith("utf")
                    else (
                        " * ready | local evidence · exact-byte comparison "
                        "| Tab complete · Ctrl+O details · Ctrl+D exit "
                    )
                )
                if not plain
                else None
            ),
        )

    session = create_session(history_file)
    while True:
        try:
            is_utf = (getattr(sys.stdout, "encoding", "utf-8") or "utf-8").lower().startswith("utf")
            psym = "›" if is_utf else ">"
            prompt_label = FormattedText(
                [
                    ("class:brand", "worksthere"),
                    ("class:bracket", " ["),
                    ("class:target", root.name),
                    ("class:bracket", "]"),
                    ("class:prompt", f" {psym} "),
                ]
                if enabled and not plain
                else [("class:prompt", f"worksthere [{root.name}] > ")]
            )
            value = session.prompt(prompt_label).strip()
            if not value:
                continue
            tokens = split_input(value)
            if not tokens or not tokens[0]:
                continue
            command, *options = tokens
            command = command.removeprefix("/")
            if command in {"exit", "quit"}:
                return 0
            if command == "help":
                print(HELP)
            elif command == "open":
                if len(options) != 1:
                    raise ValueError("Use /open PATH; quote paths containing spaces.")
                path = Path(options[0]).expanduser()
                root = resolve_repository_root(path if path.is_absolute() else root / path)
                session = create_session(evidence_path(root, "input-history"))
                latest = None
                print("  Workspace: " + safe_text(root))
            elif command == "scan":
                arguments = _arguments("scan", options, root)
                validate_output_paths(Path(arguments.path), arguments.output)
                latest = scan_repository(Path(arguments.path))
                _write_or_print(
                    _render(
                        latest,
                        arguments.format,
                        verbose=getattr(arguments, "verbose", False),
                        plain=plain or getattr(arguments, "plain", False),
                        color=getattr(arguments, "color", color),
                    ),
                    arguments.output,
                )
            elif command in {"plan", "run"}:
                arguments = _arguments(command, options, root)
                validate_output_paths(
                    Path(arguments.path),
                    arguments.output,
                    getattr(arguments, "receipt", None),
                    artifacts=normalize_artifact_paths(
                        select_artifacts(
                            arguments.profile, tuple(arguments.artifact), Path(arguments.path)
                        )
                        if arguments.mode == "experiment"
                        else tuple(arguments.artifact)
                    ),
                )
                if command == "plan":
                    with freeze_plan(Path(arguments.path), arguments.profile) as frozen:
                        selected = normalize_artifact_paths(
                            select_artifacts(
                                arguments.profile, tuple(arguments.artifact), Path(arguments.path)
                            )
                            if arguments.mode == "experiment"
                            else tuple(arguments.artifact)
                        )
                        contract = execution_contract(
                            frozen,
                            backend=arguments.backend,
                            mode=arguments.mode,
                            artifacts=selected,
                        )
                        rendered = (
                            dumps_json(
                                contract,
                                indent=2,
                            )
                            + "\n"
                            if arguments.format == "json"
                            else render_plan(
                                frozen.plan,
                                contract=contract,
                                backend=arguments.backend,
                                mode=arguments.mode,
                                artifacts=selected,
                                width=terminal_width(),
                                color=enabled,
                                left_out=frozen.left_out,
                                chosen_profile=arguments.profile,
                            )
                        )
                        _write_or_print(rendered, arguments.output)
                else:
                    report = guided_run(
                        Path(arguments.path),
                        profile=arguments.profile,
                        backend=arguments.backend,
                        mode=arguments.mode,
                        artifacts=tuple(arguments.artifact),
                        approved=arguments.approve,
                        approval_digest=arguments.approve_plan,
                        allow_host_exec=arguments.allow_host_exec,
                        receipt_path=arguments.receipt,
                        interactive=not getattr(arguments, "no_interactive", False)
                        and arguments.format == "terminal",
                        plain=plain or getattr(arguments, "plain", False),
                        color=getattr(arguments, "color", color),
                    )
                    if report is not None:
                        latest = report
                        _write_or_print(
                            _render(
                                latest,
                                arguments.format,
                                verbose=getattr(arguments, "verbose", False),
                                plain=plain or getattr(arguments, "plain", False),
                                color=getattr(arguments, "color", color),
                            ),
                            arguments.output,
                        )
            elif command == "findings":
                details()
            elif command == "receipt":
                print(
                    "  " + safe_text(latest.summary.get("receipt_path"))
                    if latest and latest.evidence_receipt
                    else "  No run receipt yet. Use /run."
                )
            elif command == "history":
                print(_saved_history(root), end="")
            elif command == "diff":
                from ..investigation import render_investigation

                comparison = latest.summary.get("experiment_comparison") if latest else None
                if isinstance(comparison, dict):
                    print(
                        render_investigation(
                            {
                                "classification": latest.summary.get("experiment_status")
                                if latest
                                else None,
                                "comparison": comparison,
                                "limitations": (
                                    "Bounded redacted evidence; inspect hashes "
                                    "and completeness in JSON."
                                ),
                            }
                        ),
                        end="",
                    )
                else:
                    print("  No artifact differences available. Run an experiment.")
            else:
                print_formatted_text("  Unknown command. Use /help or Tab to explore.")
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print("  Input canceled. Ctrl+D to exit.")
        except _ParserExit:
            continue
        except (_UsageError, OSError, ValueError, RuntimeError) as error:
            print("  " + safe_text(error), file=sys.stderr)
        except Exception as error:
            print("  Workflow error: " + safe_text(error), file=sys.stderr)
