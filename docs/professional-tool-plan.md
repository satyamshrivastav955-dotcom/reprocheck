# ReproCheck: professional product and terminal redesign

**Status:** Proposed implementation plan. **Reviewed:** 2026-10-21.

The recommendation is to build a **reproducibility workbench for existing repositories**: discover the real workflow, review an exact experiment, run independent workspaces, explain differences, test a repair, and preserve the evidence. Its defining experience should be: **“Both runs passed. Here is why their output still changed.”**

The terminal should feel like a focused developer workspace: compact context, an editable composer, useful progress, expandable evidence, and a clear next action. A successful redesign improves the experiment logic and the interface together.

This document is a plan, not a claim that the proposed features already exist. The accompanying [interactive terminal concept](assets/reprocheck-terminal-concept.html) uses simulated fixture data and executes no repository commands.

## Implementation checkpoint ? 2026-10-21

The working implementation now includes the shared terminal workflow, source/argv
approval contracts, independent execution, honest run/pair outcomes, cancellation,
bounded text/JSON/ZIP/TAR investigation, optional diffoscope, receipt v2 integrity
and semantic invariants, portable JSON/Markdown, and qualified receipt rechecks.
Installed Docker image identity is bound before approval; uv verification uses
`--no-sync`; Docker never pulls implicitly. Real Docker uv drift and pip acquisition/
offline verification have run, alongside Windows and Linux Python 3.12 quality gates.

This document preserves the original broader proposal as research. It is not the
current command contract. Exact implemented scope, validation results, and remaining
limits are in [the engineering report](engineering-report.md), [command reference](command-reference.md),
and [artifact investigation](artifact-investigation.md). Complete artifact retention,
variation matrices, automatic repairs, signed provenance, and resumable execution
remain outside this implementation. The HTML concept uses simulated data; it is a
design reference, not a functional or validation artifact.

## 1. What the review established

The repository contains 41 Python source files, approximately 10,948 source lines, 19 unit-test files, 13 built-in static checks, versioned report/receipt schemas, and two demonstration repositories. The major paths reviewed were discovery, fingerprints, command extraction and parity, static checks, scoring, profile planning, workspace copying, subprocess/Docker execution, experiments, artifact collection, receipt loading/validation/comparison, all report formats, welcome rendering, tests, packaging, and CI.

The existing architecture has valuable foundations:

- Static scans execute no target code; execution uses argument arrays and an explicit approval boundary.
- Experiments capture a source snapshot and use independent workspaces.
- Test outcomes and pair-level reproducibility conclusions are distinct.
- Missing artifacts and incomplete comparisons do not establish reproducibility.
- Receipts are portable, locally inspectable, versioned, and protected by a canonical hash.
- Tests cover conservative parsing, workflow consistency, approval, timeouts, output bounds, redaction, scoring, and receipt regressions.

Measured in this checkout, before the planning files were added:

| Observation | Result | Product implication |
|---|---:|---|
| Welcome at 80 columns | 39 lines | Users must scroll before doing anything. |
| Default self-scan | 195 lines for 13 findings | Positive findings and technical fields obscure the next action. |
| Self-scan duration | About 1.64 seconds in this environment | Useful baseline; not a benchmark or performance guarantee. |
| Self-scan score | 77.5/100 | A static readiness number cannot explain experiment success. |
| Unit suite | 215 tests and 215 subtests passed | Strong base for incremental refactoring. |

The suite ran with installed Python **3.13.13** and `PYTHONPATH=src`. The declared release runtime is Python **3.12**; no project `.venv` or installed uv-managed Python was available. This is useful local evidence, not validation of the declared release environment. No real Docker verification experiment was run during this planning review.

## 2. Product promise and audience

Start with maintainers of Python and Node repositories who need to know whether a clean test/build workflow produces stable selected output. A second valuable audience is developers reviewing changes produced by coding agents. Both groups need understandable evidence before merging.

Three questions should drive every screen:

1. **What can this repository actually verify?** Discover a supported workflow and explain unresolved prerequisites.
2. **What happened across independent runs?** Show commands, artifacts, conditions, and outcomes clearly.
3. **What should I do next?** Inspect a difference, test a suspected cause, or apply and verify a reviewed repair.

The best attainable product has six connected capabilities:

| Capability | User value | Evidence requirement |
|---|---|---|
| Guided repository inspection | Start without learning profile internals. | Every recommendation cites the source metadata or configuration. |
| Exact plan review | Understand commands, network access, artifacts, and cost before execution. | The executed plan must match the reviewed contract. |
| Independent experiments | Catch differences hidden by a green test run. | Frozen source, independent state, explicit comparison scope. |
| Drift explanation | See the changed file, field, or archive entry. | Raw differences remain inspectable; suspected causes are labeled. |
| Repair and recheck | Turn an observed problem into a tested improvement. | Before/after source and evidence, reviewed patch, fresh experiment. |
| Portable evidence | Use the same workflow locally, in CI, and from coding tools. | Stable schemas, local validation, explicit trust information. |

Avoid trying to solve every ecosystem, every production incident, or every supply-chain problem in the first release. Those ambitions would dilute the reproducibility workflow and make support expensive.

## 3. Terminal experience: first priority

### Entry behavior

`reprocheck` should open an interactive session when stdin and stdout are terminals. It shows repository context immediately and begins read-only discovery, with progress for expensive inspection. Outside a repository it offers a path picker or `open PATH`.

With redirected input/output or `TERM=dumb`, it prints concise usage and exits. It must never unexpectedly wait for input in CI. `--help`, `--version`, JSON, Markdown, and explicit subcommands remain straightforward command invocations.

Existing `scan`, `verify`, `experiment`, and `receipt` commands remain supported. Add a guided `run` entry and a real `plan` command. Do not change existing exit-code semantics during the initial UI release.

### The first screen

```text
  ◈ reprocheck                                     ~/projects/payments
  Python · uv                                      Docker available

  Check whether your workflow produces the same output twice.

  › /scan

  / commands     Tab complete     Ctrl+O details     Ctrl+C cancel
```

Target 8–12 lines before the first action at 80 columns. A compact identity mark replaces the large block banner. The product purpose gets one sentence. Detailed reference material belongs in `/help` and documentation.

### The interaction model

Keep a scrollable transcript above a persistent composer. The composer accepts deterministic commands with optional `/` prefixes, autocomplete, history, and path completion. Show at most three contextually useful suggestions.

Suggested initial commands: `/scan`, `/plan`, `/run`, `/findings`, `/artifacts`, `/diff`, `/receipt`, `/history`, `/help`, `/exit`. Add `/doctor`, `/open`, `/config`, `/export`, and `/cancel` when their workflows exist. Completion should hide actions that cannot yet run, or explain their prerequisite.

Plain phrases such as `scan this repo` can map to documented intents without an LLM. Free-form investigation belongs to a later optional assistant. Unsupported input should suggest a relevant command, not pretend to understand it.

Keyboard contract:

| Key | Behavior |
|---|---|
| Tab / Shift+Tab | Cycle completions or visible choices. |
| Up / Down | History in composer; selection in an open picker. |
| Ctrl+R | Search command history. |
| Ctrl+O | Expand/collapse transcript evidence. |
| Enter | Submit a command or confirm the focused selection. |
| Esc | Close a picker; retain the draft. |
| Ctrl+C | Cancel active work; at idle clear the draft. A subsequent idle Ctrl+C exits. |
| Ctrl+D | Exit at an empty idle prompt; request cancellation during active work. |

Read-only inspection can run automatically. Execution starts after one review of the exact plan. Approval is scoped to the displayed source, commands, backend, artifacts, and run count; a changed contract requires a new review. Host execution gets its existing explicit acknowledgement in the same review flow.

### Default scan output

Lead with a useful assessment, then actionable findings. Keep check IDs and technical states in expanded detail and structured exports.

```text
  Inspection complete · 13 checks · 1.6s

  Ready to review a verification plan
  1 warning · 2 areas need execution evidence

  ! A machine-specific path may affect portability
    docs/example.md:42 · use a repository-relative path

  Next: /plan       Details: /findings       Export: /export
```

This is illustrative copy, not the measured finding count for the current repository. The actual UI must derive every count and next action from typed results.

Show failures, warnings, blockers, and uncertainties in order of impact. Collapse positive findings into a count. Distinguish a missing requirement from an unsupported check. Do not turn unsupported checks into a reassuring “all good.”

Use two presentation orders: deterministic impact order for humans, existing stable ID/path/fingerprint order for JSON and full reports. Preserve every finding in exports.

Move the static readiness score into detail as **“Static readiness”**. Show execution coverage by concrete claims, such as `tests executed; lock consistency not established`. Retain existing machine fields for compatibility; stop leading with a verified numerical score that most users will misread.

### Plan review

```text
  Experiment plan · 2 independent runs

  Source      frozen snapshot 8ce1…
  Runtime     Python 3.12 · resolved container image
  Prepare     uv sync --locked                  network enabled
  Verify      uv run --no-sync python -m pytest network disabled
  Compare     dist/                             exact bytes
  Limits      1 CPU · 512 MiB · 10 min/command

  [ Run this plan ]    [ Edit artifacts ]    [ Cancel ]
```

The proposed `--no-sync` verification command requires acceptance testing and belongs to the frozen-environment redesign; it is not the current command.

Allow expansion of the exact argv array, working directory, effective environment policy, image digest, selected files, limitations, resource limits, and expected phases. Do not approximate argv with an ambiguous space-joined string. Display quoted shell examples for copying and preserve the array as the authority.

Artifact selection should be assisted. Suggest outputs based on explicit project metadata and configured build destinations, state the reason, and require selection before comparison. If no output is known, offer single-run verification or artifact configuration. A test-only repository should not be forced into a fake artifact experiment.

### Live execution

```text
  Run A  ✓ environment prepared      ✓ tests passed      ✓ 3 artifacts
  Run B  ✓ environment prepared      … tests running     · artifacts pending

  Testing Run B · 00:18 elapsed · 10:00 command limit
  Ctrl+O logs     Ctrl+C cancel
```

Progress comes from real events, never an invented percentage. Keep completed milestones compact. Summarize noisy package-manager output; retain bounded redacted logs in the inspector. Show ongoing phase and elapsed time even when the child process emits nothing.

### Result and follow-through

```text
  ARTIFACT DRIFT
  Both verification runs passed. 1 of 3 selected files changed.

  dist/manifest.json
  - generated_at: "2026-10-21T09:14:02Z"
  + generated_at: "2026-10-21T09:14:19Z"

  Likely cause: a wall-clock timestamp is embedded in output.
  Next: inspect the writer, then rerun after a reviewed fix.

  /diff     /receipt     /run
```

Explain conclusion scope: `Selected outputs matched in 2 runs under recorded conditions`, `Output drift`, `Run disagreement`, `Verification failed`, `Infrastructure blocked`, or `Comparison incomplete`. Keep the full existing classification in the underlying result.

For an infrastructure blocker, show one concrete diagnosis and the next action. For missing artifacts, show selected paths and what was absent. For cancellation, preserve partial evidence and mark it incomplete.

### Visual language

- Refined technical minimalism: a small geometric mark, generous spacing, clear status words.
- Use the user's terminal background. Default accent: cool cyan; successful evidence: restrained green; differences: amber; errors: red. Support light, dark, monochrome, and user-selected themes.
- Use color plus words or symbols, never color alone. No required emoji, Nerd Fonts, or special font installation.
- Unicode when supported, ASCII equivalents otherwise. Width-aware wrapping at 40, 60, 80, 100, and 140 columns.
- One subtle spinner for actual running work. No artificial delays, repeated banners, decorative animations, or celebratory claims beyond the evidence.
- `NO_COLOR`, `--color auto|always|never`, `--plain`, reduced motion, copyable paths, keyboard access, and readable screen-reader output.
- One component owns rendering. Multiple progress libraries must not compete for cursor control.

## 4. CLI and workflow logic

The interactive shell and subcommands should call the same application services. A slash command is a front-end action, not a separate implementation of scanning or execution.

| Command | Purpose | Execution behavior |
|---|---|---|
| `reprocheck` | Interactive repository session | Read-only discovery, followed by reviewed actions. |
| `reprocheck scan [PATH]` | Static assessment | No target execution. |
| `reprocheck plan [PATH] --mode experiment --artifact dist --save plan.json` | Create an inspectable execution contract | Exit 0 for a complete valid plan; no target execution. |
| `reprocheck run [PATH]` | Guided end-to-end workflow | Review and approve in a terminal; preview only without approval in noninteractive mode. |
| `reprocheck run --plan plan.json --approve` | Execute the saved contract | Reject stale or changed contracts. |
| `reprocheck verify [PATH]` | Existing single-run workflow | Preserve current explicit approval behavior. |
| `reprocheck experiment [PATH] --artifact PATH` | Existing two-run workflow | Preserve current explicit approval and result behavior. |
| `reprocheck diff RUN_A RUN_B` | Inspect stored artifact differences | Read-only analysis of retained evidence. |
| `reprocheck history` / `show RUN_ID` | Reopen local evidence | No target execution. |
| `reprocheck doctor` | Diagnose installed backend capabilities | Controlled tool probes, no repository hooks. |
| `reprocheck receipt validate/compare` | Existing evidence operations | Preserve existing behavior; add structured output later. |

New paths default to `.` where it is unambiguous. `run` accepts `--mode verify|experiment`; an experiment needs an explicit artifact contract. Configuration can supply artifacts, but the plan always displays them.

Global presentation options should work predictably before or after a subcommand: `--format`, `--plain`, `--color`, `--verbose`, `--quiet`, `--output`, and `--no-interactive`. Introduce these incrementally without breaking current command flags.

Stdout contains the requested result; progress and diagnostics use stderr. JSON gets exactly one JSON document. A separately versioned `--events jsonl` mode can stream event objects; do not mix it with single-document JSON. Interactive sessions show each task result and return a normal session-exit status; explicit subcommands retain task exit codes.

Retain `0`, `1`, `2`, `3`, `130` as the initial exit contract. Show separate policy, operational, and experiment outcomes in structured results so callers can distinguish negative conclusions without fragile string parsing. An intentionally unapproved execution preview stays exit 1 for existing commands. The new `plan` command solves the valid-preview use case with exit 0.

### State model

```mermaid
stateDiagram-v2
    [*] --> Discovering
    Discovering --> Ready
    Discovering --> Blocked
    Ready --> Planning
    Planning --> NeedsInput
    NeedsInput --> Planning
    Planning --> AwaitingApproval
    AwaitingApproval --> Preparing: exact contract approved
    AwaitingApproval --> Ready: canceled
    Preparing --> Verifying
    Verifying --> Collecting
    Collecting --> Preparing: next independent run
    Collecting --> Comparing: all runs collected
    Comparing --> Complete
    Preparing --> Blocked
    Verifying --> Failed
    Preparing --> Canceled
    Verifying --> Canceled
    Failed --> Saved
    Blocked --> Saved
    Canceled --> Saved
    Complete --> Saved
    Saved --> Ready
```

Operational state and evidence conclusion are separate. `Complete` can contain artifact drift; `Saved` never means verification passed. A valid receipt does not turn a failed or incomplete run into a positive conclusion.

## 5. Problems to address before expanding execution

| Priority | Finding and code evidence | Required change and acceptance criterion |
|---|---|---|
| P0 | `cli.py` combines parsing, scanning, plan output, orchestration, receipt writes, and exit policy in 697 lines. | Extract application services and presentation. Existing CLI JSON, classification, approval, and exit behavior stay covered by regression tests. |
| P0 | `experiment_repository()` displays a plan from the original repository; `run_experiment()` reconstructs one from the snapshot. The displayed contract is not compared with the executed contract. | Capture source and build one exact contract before review; execute that object. A mutation of source or contract between review and execution prevents startup. |
| P0 | `_plan_fingerprint()` omits cwd, env, timeouts, backend configuration, image resolution, and artifact selection. | A versioned execution-contract digest covers every execution/comparison-relevant value. Changing any covered value invalidates approval. |
| P0 | `_node_plan()` searches lockfile basenames across the whole tree. A temporary root `package.json` with only `nested/package-lock.json` was accepted in review. | Require the selected project root's regular lockfile and matching manifest. Nested lockfiles cannot satisfy root npm requirements. |
| P0 | `SubprocessExecutor.execute()` initializes overall status to pass. A successful acquisition-only stub produced `pass / verified_pass`, despite no verification command. | Model `prepared` separately; no recognized verification means `not_verified`/incomplete. Test/build evidence is required for verification success. |
| P0 | Saving a receipt at the target root adds a discovered source file. A receipt validated before saving and failed source correspondence immediately afterward. | Own a reserved evidence directory excluded consistently from source capture; use atomic writes. Do not silently exclude arbitrary user source paths. Historical v1 fingerprints retain their original semantics. |
| P0 | Docker client timeouts terminate the client process group; the code does not track and explicitly stop each owned container. `_run_argv()` lacks a cancellation cleanup guard around `KeyboardInterrupt`. | Track container IDs and process ownership; cancel/timeout explicitly stops owned containers and descendants, joins collectors, and records partial evidence. Verify on real Docker and native Windows. |
| P0 | `_environment_fingerprint()` records host `platform`/Python data even for Docker. Images use mutable tags, although a helper describes them as pinned. | Record host, daemon, container OS/architecture, actual runtime/tool versions, and resolved image digest separately. Two runs use the same resolved image. Unavailable values remain unknown. |
| P0 | `report_limitations()` aggregates check limitations and `summary.limitations`, but execution writes `verification_limitations` and `experiment_limitations`. | One typed limitation collection feeds every renderer. Backend and incomplete-comparison limitations remain visible in terminal, JSON, Markdown, and receipt. |
| P1 | Discovery hashes every regular file; fingerprints rediscover and reread them. Checks repeatedly rebuild file maps and parse metadata. | Share a bounded scan context and immutable source manifest. Cache per-scan reads/parses. Measure before/after; do not substitute stale size/mtime caches for verified source bytes. |
| P1 | Source capture excludes directory names such as `dist` and `build`, ignores Git state, and fingerprints bytes/paths but not executable modes. | Version source capture; distinguish generated outputs from tracked build inputs, record exclusions and file modes, and optionally include trusted Git metadata. Do not globally assume every `build/` directory is disposable. |
| P1 | Root-level manifests dominate planning; Python tests require a `tests/` prefix; Python build verification is absent. | Add project-root discovery, explicit suite/build configuration, and capability states. Test metadata and custom layouts must be respected without guessing an arbitrary command. |
| P1 | `command_parser.py`, `command_analysis.py`, and checks each have overlapping command interpretation. | Build one bounded command-observation model with source spans, scope, wrapper relationships, uncertainty, and supported capabilities. Keep discovery separate from authorization to execute. |
| P1 | `_docker_argv()` always uses `/workspace` even though command cwd is validated elsewhere; phase containers only share workspace files. | Honor contained cwd in Docker; define profile-specific persistence explicitly. Test nested projects, installed console scripts, and acquired environments across phases. |
| P1 | Artifact hashing streams bytes but has no total byte/file/time budget; `_file_digest()` lacks the source reader's explicit fstat regular-file guard. Receipt loading reads entire input and leaves nested experiment details loosely typed. | Add resource budgets and safe file-handle checks; reject oversized/deep/duplicate-key receipts; validate nested experiment contracts. Budget exhaustion produces incomplete evidence. |
| P1 | Canonical v1 hash excludes timestamp-named keys recursively; content-derived receipt IDs repeat across executions. | Preserve v1 validation. In v2 distinguish whole-record integrity from timestamp-insensitive evidence identity; use unique run IDs and explicit normalization paths. Avoid presenting time metadata as protected by the v1 hash. |
| P1 | Static scanner and CLI error text can contain repository-controlled terminal control characters. Redaction removes secrets and paths but not all display controls. | Sanitize displayed untrusted text, including ANSI/OSC sequences and control characters, before rendering. Bound and redact streamed logs before the UI receives them. |
| P1 | CI currently runs on Ubuntu only; the platform document claims Windows support/testing. Package metadata permits only Python 3.12. | Add native Windows/Linux release gates, then macOS if declared supported. Test supported Python versions before widening metadata; build/install wheels in fresh environments. |

The reproduced planner and receipt behaviors used temporary fixtures. The acquisition-only check used a stubbed process result and ran no target package-manager command. The plan/source, cancellation, environment, and rendering findings are code-level review findings requiring targeted reproduction during implementation.

## 6. Architecture decision

**Decision proposed:** retain Python, keep the domain engine independent of terminal libraries, and add a shared application layer with typed lifecycle events.

| Option | Advantages | Costs | Recommendation |
|---|---|---|---|
| Python + Rich + prompt_toolkit | Fits current code and expertise; styled reports, completion, history, keyboard controls, transcript workflow. | Requires disciplined ownership of rendering and worker events. | Preferred. |
| Python + Textual | Strong full-screen components and structured inspectors. | Default full-screen app changes scrollback/copy behavior; more UI state to maintain. | Reconsider for a later optional evidence browser. |
| Rust + Ratatui | Efficient native distribution and precise terminal control. | Engine rewrite or cross-process protocol, duplicated packaging, delayed core improvements. | Revisit only after measured distribution/performance needs. |
| TypeScript + Ink | Familiar React model for terminal UI. | Node runtime/package burden and a Python bridge. | Adds little value to this Python engine today. |

Rich and prompt_toolkit are candidates to validate in a short integration spike. Keep existing stdlib-only scans usable through lazy imports and an optional `reprocheck[terminal]` extra initially. Document installation of the polished experience; reconsider a standard terminal dependency set once startup and packaging are measured.

Proposed ownership:

```text
src/reprocheck/
  cli.py                 argument entry point and compatibility adapter
  application/
    scan.py              one read-only scan service
    planning.py          source capture + resolved execution contract
    run.py               state machine and approval-scoped orchestration
    events.py            typed lifecycle/output events
    results.py           typed operational, comparison, and policy outcomes
    history.py           evidence persistence and indexing
  terminal/
    session.py           composer, keybindings, completions
    renderer.py          single rendering owner
    components.py        context, timeline, findings, plan, result, inspector
    themes.py            semantic styles and capability fallback
  profiles/
    registry.py          detect / plan / probe / validate capabilities
    python_uv.py         Python uv workflow
    python_pip.py        explicit editable pip workflow
    node_npm.py          npm workflow
  verification/          workspace + process/backend execution adapters
  comparisons/           exact manifests, text, JSON, archives, diffoscope
  receipts/              versioned load, integrity, validation, comparison
  checks/                stable static checks and shared observation context
  reporting/             terminal/plain, JSON, Markdown, later HTML/SARIF
```

Move responsibilities incrementally rather than moving every file in one change. Compatibility functions delegate to the new services while existing tests protect callers.

Lifecycle events should include: discovery started/progress/completed; plan created; approval required/granted; workspace materialized; acquisition started/completed; verification started/completed; output chunk; artifacts collected; comparison completed; evidence saved; canceled; error. Every event includes a schema version, session/run identity, sequence, type, time, and bounded payload.

Execution occurs in a worker; the terminal owns the main event loop. A bounded queue and coalescing prevent logs from starving cancellation or input. Use explicit cancellation tokens and owned-process cleanup. This is event-driven presentation, not event-sourced reconstruction of a complex distributed system.

Configuration starts in `reprocheck.toml`: selected project root, profile, suite/build selection, artifacts, comparison policy, run count, timeouts, resource limits, backend preference, and output retention. Configuration is untrusted data: strict validation, contained paths, no imports, no executable plugin loading on repository open, and no implicit execution approval.

Built-in profile objects expose supported capabilities. Third-party profile installation can come later through an explicit trusted install boundary. A profile detection confidence is a reasoned eligibility state, not an arbitrary numerical confidence score.

Store tool-owned data in `.reprocheck/` with explicit reserved-directory semantics and Git ignore guidance. Use atomic evidence writes, a lightweight SQLite index for local history, and portable JSON receipts as the authoritative export. Distinguish transcript history, plan identity, run identity, and evidence identity. Bound retention and allow export before deletion.

## 7. Addressing the core limitations

| Current boundary | Strong attainable solution | Residual limit to show |
|---|---|---|
| Exactly two runs | Configurable repeated runs and stability summaries. | Repetition detects observed flakiness; it cannot prove universal determinism. |
| Similar environments | One-variable-at-a-time perturbations: locale, timezone, path, ordering, seed, later CPU/architecture. | Only exercised conditions are covered; host kernel and external systems remain relevant. |
| Hash-only drift | Retained selected artifacts; per-file classification; text/JSON/ZIP/tar adapters; optional diffoscope. | Some formats need external tools, budgets, or remain opaque binary changes. |
| Explicit manual paths | Metadata-based suggestions plus reviewed artifact configuration. | Unselected outputs and side effects remain outside the claim. |
| Limited lockfile checks | Manager-specific consistency probes and resolved dependency manifests captured during preparation. | Dynamic registries and install hooks remain relevant; presence alone stays a static signal. |
| Mutable environment preparation | Resolve images once; capture actual tool versions; frozen acquisition output; verify without implicit resync. | Complete hermeticity needs stronger builders and a modeled dependency/input closure. |
| Cost of repeated acquisition | Reuse immutable, content-addressed downloaded blobs with isolated mutable install state per run. | A shared writable environment can hide drift and must never be called independent. |
| Monorepos and custom scripts | Discover projects separately; choose scope; support explicit bounded argv plans and project-specific profiles. | Arbitrary shell syntax remains opaque unless explicitly declared with an additional reviewed execution contract. |
| Python/npm-first support | Prove Python and npm end-to-end first; then pnpm/Yarn, Go/Rust, and further adapters. | “Detected,” “planned,” and “acceptance-tested” are separate support states. |
| Integrity-only receipts | Full-record integrity v2; optional signing/attestations and verification of signer identity. | A signature authenticates a signer, not the correctness or honesty of its observations. |
| Static readiness score | Detailed evidence coverage, actionable findings, configurable policy thresholds, baselines. | Heuristic checks retain uncertainty and false-positive review. |
| No repair workflow | Reviewed deterministic fixes, isolated reruns, before/after evidence; optional assistant later. | A proposed cause/fix is not confirmed until controlled experiments support it. |

No design can eliminate every limitation. The product should make supported claims stronger and unsupported claims visible. That honesty is useful when users decide whether to trust the result.

### Comparison policy

Exact bytes remain the default authoritative comparison. Structured adapters explain changed fields without silently normalizing them away. If a user chooses semantic comparison, record both exact-byte and semantic outcomes, normalization version, ignored fields, and reason. A semantic match must never be labeled byte reproducible.

Artifact content retention is explicit and local, with safe paths and byte/file budgets. Receipts contain manifests and references; artifact bundles are separate and their integrity is linked. Viewing JSON/text can be read-only; archive unpacking and diffoscope run in controlled workers because they parse untrusted output. Never automatically upload artifact contents.

### Environment experiments

Start with repeatability under the same resolved contract. Add controlled variations only after this is reliable. Show a matrix of conditions and outcomes, then reduce a failing matrix to the smallest reproduced variation. Call an observed association a suspected cause until a controlled change supports the explanation.

When reporting repeated-run stability, show the sample count and observed failures/differences. Do not invent a reproducibility probability from two passes. Statistical intervals, if later added, require documented sampling assumptions and do not transfer automatically to unseen environments.

## 8. Competitive position and novelty

ReproCheck's strongest distinction can be **approachable, evidence-backed diagnosis and repair of reproducibility problems in an existing developer workflow**. It can connect inspection, reviewed plans, execution, explanations, and rechecks in one terminal session.

Repeated builds and artifact comparison already exist. [reprotest](https://manpages.debian.org/testing/reprotest/reprotest.1.en.html) offers environment variations and comparison; [diffoscope](https://diffoscope.org/) deeply explains files and archives. Integrate their strengths where useful rather than claiming to have invented them.

| Existing technology | ReproCheck strategy |
|---|---|
| reprotest | Offer an approachable repository workflow and later adapt supported variation experiments. |
| diffoscope | Use as an optional deep comparison adapter with resource limits and linked evidence. |
| CI systems | Export local experiment plans and receipts into existing pipelines; avoid building a hosted runner platform. |
| Dagger/Bazel/Nix-style environments | Accept evidence from supported builders or provide adapters; preserve their stronger environment semantics. |
| Coding agents | Supply a deterministic verification tool and clear evidence for proposed changes. |
| Security/provenance scanners | Link complementary reports without turning static reproducibility heuristics into security certification. |

The terminal inspiration is interaction design. [Codex CLI](https://learn.chatgpt.com/docs/codex/cli) demonstrates a focused work loop and saved sessions; [Claude Code](https://code.claude.com/docs/en/interactive-mode) demonstrates a composer, history, and expandable transcript; [OpenSRE](https://github.com/Tracer-Cloud/opensre) documents interactive/headless modes and cancellation that retains session state. Adapt those ideas to reproducibility evidence with ReproCheck's own identity. OpenSRE is assumed to mean `Tracer-Cloud/opensre` pending clarification.

A compelling demonstration sequence:

1. Open a repository and get a suggested plan in one compact screen.
2. Review it, select outputs, and execute.
3. Observe two green runs followed by a visible artifact difference.
4. Inspect the changed field and its suspected writer.
5. Review a repair and run a fresh experiment.
6. Export before/after evidence showing the improvement and its scope.

Measure adoption and usefulness before claiming to outperform established tools. The existing repository defers public benchmarking; keep that disclosure until a reproducible benchmark is published.

## 9. Implementation sequence and release gates

Indicative effort assumes one focused developer, supported by code assistance. The ranges are planning estimates, not delivery guarantees. Begin with a short packaging/rendering spike and revise estimates using actual results.

| Phase | Deliverable | Indicative effort | Exit gate |
|---|---|---:|---|
| 0. Contract repair | Root lockfile validation, prepared vs verified outcomes, shared limitations, immutable reviewed plan, output-directory semantics. | 3–5 working days | Targeted regressions pass; old JSON/receipt/exit behavior is preserved or explicitly versioned. |
| 1. Terminal foundation | Application services, typed lifecycle events, concise reports, capabilities/themes, proper output routing. | 5–8 days | Common scan fits one screen; JSON has no UI text; native Windows/Linux smoke tests pass. |
| 2. Interactive session | Composer, completion/history, plan/artifact review, live timeline, cancellation, evidence inspector. | 5–8 days | A new user can perform scan → plan → experiment without consulting the README; real owned processes/containers clean up. |
| 3. Useful drift diagnosis | Artifact retention, per-file differences, text/JSON/archive adapters, optional diffoscope. | 7–12 days | Fixture drift is explained with actual changed content and linked raw manifests. |
| 4. Repeatability experiments | More runs, controlled environment variations, matrix summaries, frozen preparation. | 10–15 days | Each variation is recorded; independent state and classification hold across failure/missing-output cases. |
| 5. Professional release | Proven profile adapters, config, CI exports, install/release gates, benchmark pilot, documentation. | 7–12 days | Fresh installations and real supported Python/npm experiments pass on declared platforms. |
| Later | Reviewed repairs, assistant/MCP integration, optional signing, remote builders. | Scope after evidence | New capabilities must retain deterministic results and explicit trust boundaries. |

The first coherent release is **phases 0–3**: roughly 4–7 weeks under these assumptions. It delivers the new terminal and the essential drift explanation. Phases 4–5 extend this toward a broader professional v1; do not hold the useful first release hostage to every future integration.

### First implementation slices

1. **Correctness regression slice:** reproduce the root-lockfile and acquisition-only cases, fix them, and unify operational limitations. Add meaningful tests for these behaviors.
2. **Application boundary slice:** extract scan and result/exit policy from `cli.py`; keep compatibility entry points. Cache safe reads/parses within the scan context.
3. **Execution-contract slice:** freeze source and commands once, include all relevant fields in identity, and execute only the approved contract. Add stale-plan tests.
4. **Presentation slice:** add summary/detail view models, bounded wrapping, stream-aware color, and a 12-line welcome. Preserve full JSON and Markdown evidence.
5. **Event and cancellation slice:** emit lifecycle events and add owned process/container cancellation; test quiet-process progress, log pressure, Ctrl+C, timeout, and cleanup.
6. **Session slice:** connect the composer and plan picker to those services; add artifact configuration and keyboard inspector.
7. **Explanation slice:** retain selected artifacts and render a bounded actual JSON/text diff with receipt references.

Treat each slice as a small reviewable PR. Do not simultaneously replace the parser, profile engine, schemas, renderer, and backend.

### Acceptance criteria for the terminal release

- At 80×24, the opening screen and ordinary summary each fit without scrolling; unusually complex results disclose the extra count.
- First meaningful repository context appears within 500 ms on the reference machine; a typical small fixture scan aims for under 2 seconds. Large scans show progress and measured limits. These are targets to benchmark.
- No frame contains invented progress or a fabricated diagnosis.
- Every negative result explains what happened and exposes one usable next action.
- Full findings, raw classification, command outcomes, limitations, and comparison scope are always available.
- TTY, pipe, file, JSON, Markdown, `NO_COLOR`, `TERM=dumb`, and narrow terminals behave intentionally.
- Completion, cancellation, inspection, and plan approval are keyboard-accessible; screen-reader/plain mode avoids cursor repainting.
- Backend failures cannot be confused with failed tests. Passing tests cannot be confused with matching artifacts.
- UI exceptions cannot skip approval, overwrite source, lose evidence, or leave owned executions running.

### Validation that makes the release credible

Keep the existing unit suite, lint, typecheck, and formatting gates. Add integration fixtures for: deterministic output; random/timestamp drift; pass/fail disagreement; both failures; missing outputs; no verification commands; stale plans; nested projects; malformed manifests; source changes; resource exhaustion; hostile display controls; interrupted quiet commands; and partial receipt writes.

Use real Docker integration tests for image resolution, acquisition/verification environment persistence, network-disabled verification, selected artifact export, timeout cleanup, and cancellation. Stubs alone cannot establish backend isolation or cleanup.

Build a native OS/Python compatibility matrix matching declared support. Install the wheel into a fresh environment and test the entry point. Test terminal widths and route semantics with a virtual input/output harness, then perform practical PowerShell and POSIX terminal sessions. UI snapshots are useful for overflow/copyability; assertions should focus on behavior rather than freezing decorative whitespace.

For product validation, ask 5–8 developers to complete the main flow and explain a drift result. Track time to first useful result, plan completion rate, understanding of “tests passed but artifacts changed,” ability to find the changed output, and next-action completion. Do not add telemetry automatically; local usability sessions are enough to start.

Publish a fixed-fixture evaluation first. Then follow `docs/benchmark-methodology.md` with a preselected commit manifest and manual actionability review. Report detection quality, unsupported rate, infrastructure failure rate, duration, and limitations. Comparisons with other tools must use equivalent input/artifact/variation scope.

## 10. Explicit deferrals

The initial redesign does not need a mandatory LLM, cloud account, hosted dashboard, autonomous package installation, unrestricted shell execution, custom terminal renderer, plugin marketplace, or support claims for every detected ecosystem.

Optional AI can later explain evidence, propose configuration, and draft repairs. It must cite the recorded artifacts/commands, label hypotheses, show patches, and require real reruns for conclusions. Keep deterministic classification and receipt construction inside the engine.

The immediate goal is specific and achievable: **make the existing experiment engine trustworthy and pleasant enough that developers can find, understand, and resolve a real reproducibility defect from one terminal session.**

## Source references

The implementation observations above refer to the current checkout. Product and library references consulted for interaction/architecture choices:

- [Codex CLI](https://learn.chatgpt.com/docs/codex/cli) and [developer commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli).
- [Claude Code interactive mode](https://code.claude.com/docs/en/interactive-mode).
- [OpenSRE repository and CLI quick start](https://github.com/Tracer-Cloud/opensre).
- [Rich introduction](https://rich.readthedocs.io/en/stable/introduction.html).
- [prompt_toolkit documentation](https://python-prompt-toolkit.readthedocs.io/en/stable/).
- [reprotest manual](https://manpages.debian.org/testing/reprotest/reprotest.1.en.html).
- [diffoscope](https://diffoscope.org/).

These references support capability and interaction comparisons. They do not establish market leadership, adoption, or a performance ranking.
