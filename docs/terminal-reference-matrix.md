# Reference-Driven CLI UX Engineering Matrix for ReproCheck

A comparative implementation analysis of 7 mature developer tools, their CLI architecture and UX patterns, and their translation into ReproCheck's reproducibility audit and clean-room verification workflow.

---

## 1. Reference Analysis Matrix

| Project | Concrete UX / Architectural Pattern | How It Serves Its Users | Translation to ReproCheck Workflow | What NOT to Copy (ReproCheck Differences) |
| :--- | :--- | :--- | :--- | :--- |
| **`astral-sh/uv`** (Rust, `clap`, `indicatif`, `console`) | **Unified lockfile contracts & clean progress bars.** Multi-level subcommand hierarchy (`uv pip`, `uv tool`, `uv run`). Progress spinners auto-detect TTY and collapse into single lines; completely silenced in non-TTY/CI (`CI=1`). Actionable, hinted error messages with suggested remediation. | Users get sub-second feedback, zero visual flicker in CI logs, and clear next steps when builds or dependencies fail. | **Execution contracts & phase progress.** ReproCheck defines frozen execution contracts (frozen plan + review digest). Terminal progress cleanly separates dependency acquisition (network on) from verification execution (network off), silencing spinners in CI and logging milestone timestamps. | Do not copy ephemeral dependency resolution without immutability. ReproCheck's core job is auditability; every execution plan must be strictly pinned, SHA-fingerprinted, and recorded in an immutable evidence receipt. |
| **`cli/cli`** (Go, `cobra`, `pflag`, `survey`) | **Context-aware dual-mode operation & predictable scripting.** Automatic TTY detection: interactive wizards and survey prompts when run by a human in a terminal, but strictly scriptable, non-interactive tabular/JSON output when redirected or piped. Universal `--json` output with key selection. | Humans enjoy guided, interactive experiences; scripts and CI pipelines never hang waiting for stdin and receive predictable machine-readable outputs. | **Optional interactive shell with dual-mode CLI.** `reprocheck` commands (`scan`, `plan`, `run`, `verify`, `experiment`) are fully scriptable and never block on stdin in non-TTY mode. The interactive workspace (`reprocheck shell` or bare interactive launch) provides a stateful investigation shell with command completion and instant diffs. | Do not copy remote API polling or GitHub-specific resource workflows. ReproCheck operates on local repositories and reproducible container sandboxes without network dependencies. |
| **`Tracer-Cloud/opensre`** (Go, declarative SRE) | **Declarative state inspection & explicit approval tokens.** Distinct separation between detection/plan phase and execution phase. Execution requires explicit operator approval tokens to prevent unintended destructive actions. | Operators inspect what will happen before it happens; prevents accidental production drift or unauthorized execution. | **Plan preview & approval digests.** ReproCheck requires explicit approval for executing user repositories. `reprocheck plan` calculates a SHA-256 contract digest. `reprocheck run` enforces either `--approve` or explicit interactive confirmation (`[y/N]`). Host execution requires typing `"run on host"`. | Do not copy complex distributed cluster state reconcilers. ReproCheck executes bounded, single-machine containerized or host verification jobs with deterministic local receipt outputs. |
| **`BurntSushi/ripgrep`** (Rust, `grep-printer`, `termcolor`) | **Rock-solid stream handling & terminal resilience.** Zero-overhead streaming output, strict adherence to `NO_COLOR`, `TERM=dumb`, and redirect detection. Automatic line-ending normalization across Windows PowerShell and Unix. Explicit exit code contracts (0=match, 1=no match, 2=error). | Users on any OS (including legacy Windows consoles and narrow terminals) get reliable, uncorrupted, blazingly fast text output without broken Unicode escapes. | **Strict ASCII safety & terminal width wrapping.** ReproCheck guarantees ASCII-safe output (`ord(c) < 128`) on Windows CP1252/PowerShell, uses ANSI color only when streams support it, respects `NO_COLOR` and `TERM=dumb`, and strictly bounds line widths. | Do not copy raw unstructured grep streaming. ReproCheck outputs structured reproducibility findings, impact scores, and artifact diffs rather than regex line matches. |
| **`pytest-dev/pytest`** (Python, `pluggy`) | **Summary-first reporting & distinct run outcomes.** Succinct progress symbols during execution, followed by a short summary line, with full failure tracebacks and captured stdout/stderr displayed separately. Individual test outcomes (passed, failed, skipped, xfail) are cleanly separated from the overall test suite verdict. | Developers get high-level outcome status in milliseconds, with granular diagnostics readily available below without wading through megabytes of raw logs. | **Individual run outcomes vs pair-level reproducibility conclusion.** ReproCheck clearly separates the outcome of Run 1 and Run 2 (e.g., both exited 0 / passed) from the pair-level reproducibility conclusion (`ARTIFACT DRIFT` vs `REPRODUCIBLE` vs `RUN DISAGREEMENT`). | Do not copy dynamic plugin discovery or test-collection semantics. ReproCheck plans are static, deterministic, and hermetically isolated; build profiles are strictly typed. |
| **`Textualize/rich`** (Python, `rich.console`, `rich.table`) | **Panel-based visual hierarchy & graceful terminal degradation.** High-craft panels, tables, and status chips that gracefully degrade from 24-bit TrueColor to ANSI 16-color, monochrome, or plain text depending on terminal capabilities and width. | Developers get beautiful, modern developer tool aesthetics without sacrificing compatibility in legacy or headless environments. | **High-craft summary cards & status chips.** ReproCheck uses Rich and ASCII-safe styled framing for status chips (`[ PASS ]`, `[ ARTIFACT DRIFT ]`, `[ FAIL ]`), structured execution contracts, and formatted unified diffs. | Do not add gratuitous visual animations or heavyweight dependencies to core CLI execution. Keep ReproCheck's base package lightweight, with terminal styling cleanly isolated in `reprocheck.terminal`. |
| **`prompt-toolkit`** (Python, `prompt_toolkit`) | **Stateful interactive workspaces with keybindings & completions.** Full-featured readline replacement: syntax-highlighted prompts, dynamic bottom toolbars, command/path tab autocompletion, persistent command history, and custom key bindings (e.g. `Ctrl+O`, `Ctrl+C`, `Ctrl+D`). | Developers exploring complex state can navigate, autocomplete, inspect history, and toggle views interactively without re-running CLI commands from scratch. | **Interactive Investigation Workspace.** ReproCheck's `launch_session` provides an interactive shell where users can `/scan`, `/plan`, `/run`, `/findings`, and `/diff` with Tab autocompletion, a contextual prompt showing active repository `reprocheck [repo] > `, and `Ctrl+O` finding toggles. | Do not make the interactive shell mandatory. ReproCheck must remain 100% scriptable via standard non-interactive POSIX commands (`reprocheck scan .`, `reprocheck run . --approve`). |

---

## 2. Implementation Architecture in ReproCheck

### A. First-Run & Interactive Workspace Onboarding
- When a user enters the interactive workspace (`reprocheck` or `reprocheck shell`), the CLI renders an onboarding banner displaying:
  1. Brand and version header (`>_ ReproCheck v0.1.0 Interactive Workspace`).
  2. Active target repository and detected build profile.
  3. The core reproducibility thesis: *"Passing tests does not prove reproducibility. Run independently. Compare outputs. Inspect the evidence."*
  4. Quickstart command catalog (`/scan`, `/plan`, `/run`, `/diff`, `/findings`, `/help`).
  5. Context-aware prompt: `reprocheck [<repo-name>] > ` with styled tokens.
  6. Dynamic bottom toolbar: `[<repo-name>] | Findings: N | Ctrl+O Details | Tab Complete | Ctrl+D Exit`.

### B. Summary-First Diagnostic Output
- ReproCheck's terminal reports prioritize the most important conclusion first:
  - **Verdict Chip**: `[ REPRODUCIBLE ]`, `[ ARTIFACT DRIFT ]`, `[ RUN DISAGREEMENT ]`, `[ FAILED ]`, or `[ BLOCKED ]`.
  - **Run Independence**: Displays Run 1 and Run 2 exit codes and durations separately from the artifact comparison conclusion.
  - **Evidence Comparison**: Shows exact byte comparisons, checksum changes, structured field deltas, and unified text diffs bounded to 8 lines with `+` / `-` coloring.
  - **Actionable Findings**: Categorized by severity (`[HIGH]`, `[MEDIUM]`, `[LOW]`), displaying check ID, file path, line number, and a direct `"Next:"` remediation hint.

### C. Execution Plan & Approval Contract
- Before any code executes, `reprocheck plan` (and interactive `/plan` and `/run`) presents a complete execution contract:
  - Container image SHA-256 and resource limits (1 CPU, 512 MiB, 128 procs, 64 KiB stream bounds).
  - Explicit network boundaries: dependency acquisition has network enabled; verification execution has network **disabled**.
  - Plan review digest: a deterministic SHA-256 hash ensuring that what was approved is exactly what runs.
  - Host execution safety: requires explicit typed confirmation (`"run on host"`) to prevent accidental host contamination.

### D. Windows PowerShell & Terminal Compatibility
- Strict ASCII safety (`ord(c) < 128`) guarantees zero crashes under Windows code page 1252 or legacy command prompts.
- Terminal width wrapping respects columns from 20 to 200+.
- Automatic color suppression on `NO_COLOR`, `TERM=dumb`, and non-TTY redirected streams.
