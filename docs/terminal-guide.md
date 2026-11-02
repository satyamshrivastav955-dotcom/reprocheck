# Terminal workspace

ReproCheck makes reproducibility inspection and experiments available from one
persistent prompt. It uses the same planner, executor, classifiers, and receipts
as the scriptable commands. There is no required AI service or cloud account.

## Launch

In a source checkout with Python 3.12:

```powershell
uv sync --locked --dev --extra terminal
uv run --locked reprocheck
```

For an installed package, use `pip install "reprocheck[terminal]"`, then
`reprocheck shell PATH`. Bare `reprocheck` always prints the welcome screen and
exits 0 (it needs no optional package); only `reprocheck shell` opens the
workspace, and it requires a terminal. `--plain` disables color and run
animation. `NO_COLOR` and `TERM=dumb` take precedence over color flags.

This checkout's existing `.venv` contains an incompatible Linux layout. A separate
Windows development environment was created without changing that directory:

```powershell
$env:UV_PROJECT_ENVIRONMENT = '.reprocheck\dev-env'
uv sync --locked --dev --extra terminal
.\.reprocheck\dev-env\Scripts\reprocheck.exe shell .
```

## Work loop

```text
/scan
/findings
/plan --mode experiment --artifact output.json
/run --mode experiment --artifact output.json
/diff
/receipt
/history
```

Use `/open PATH` to switch repositories, `/help` for commands, and `/quit`, `/exit`, or
Ctrl+D to leave. Commands also work without the leading slash. Tab completes
commands, flags, and paths; Up/Down recalls input; Ctrl+O expands the current
report. Quote paths containing spaces. Relative paths resolve from the selected
repository, including after `/open`.

`/scan` performs static inspection and presents the highest-impact findings first.
`/findings` exposes all check outcomes, evidence locations, suggested fixes, and
static readiness. A scan does not execute target code. A plan captures source
once and shows argv arrays, working directories, phases, timeouts, networking,
backend, image reference, limits, and artifact selections.

`/run` captures a fresh plan, displays it, and asks for execution approval.
Docker confirmation defaults to no. Host execution requires typing `run on host`
to acknowledge local execution. In scripts, both approvals must be explicit:

```powershell
reprocheck plan PATH --mode experiment --artifact output.json --format json
reprocheck run PATH --mode experiment --artifact output.json --approve --format json
```

`plan` exits 0 after successful inspection. A separate `run` captures and reviews
the current source again; exported plans contain a digest that can be passed to `--approve-plan DIGEST`;
execution rejects changed source or settings. `--approve` authorizes the current
invocation rather than a previously viewed plan. Within a guided run, changed source, commands, environment, or
execution settings invalidate review before execution. Host scripting also needs
`--backend host --allow-host-exec`. There is no automatic Docker-to-host fallback.

## Progress and evidence

Progress reports actual command starts, completions, run outcomes, artifact
collection, and comparison events. Colored interactive runs have a spinner;
headless/plain runs emit stable lines to stderr. This version does not stream
raw subprocess output live. Bounded redacted output is available in receipts.

Ctrl+C during guided execution requests cancellation, stops the owned process
group, attempts Docker container cleanup via its command-specific container ID,
and saves partial evidence. Canceled runs do not establish verification; the
headless guided command returns 130. Cleanup is bounded and best effort, and a
failed Docker daemon can prevent container removal.

Guided runs save `receipt.json` and `report.json` in
`TARGET/.reprocheck/runs/<UTC-time>-<id>/`. `/receipt` prints the current receipt
path; `/history` lists up to 20 recent reports in the selected repository. It
does not resume old executions. Input history is local to the repository, bounded to 1 MiB, and omits recognizable credential input. Detection is heuristic; never enter credentials. Existing history is not rewritten.
`--receipt FILE` selects another receipt destination; the local report remains
available in run history.

The root `.reprocheck` directory is reserved tool state and excluded from
`filesystem-v2` source fingerprints, discovery, and run snapshots. Do not store
project source there. Historical `filesystem-v1` receipts retain their original
selection behavior. Custom report or receipt paths elsewhere inside the target are rejected;
choose `.reprocheck` or an external destination.

Two successful runs can still differ. `/diff` exposes exact file hashes plus
bounded redacted UTF-8 unified diffs and changed JSON field paths when available.
Timestamp explanations are hypotheses. Equality always uses raw bytes and paths;
previews never normalize a difference away. Text previews are limited to 64 KiB
per file and 256 KiB total per run; large, binary, or unavailable previews retain
hash evidence. Comparison returns at most 50 changed-file explanations and 60
lines/4,000 characters per text diff. Raw artifacts are cleaned with workspaces.

Artifact collection stops at 10,000 selected entries, 256 MiB read, or a checked
30-second budget. Budgets are checked between filesystem operations; they cannot
interrupt a stalled filesystem call. Symlinks, junctions, and non-regular entries
are rejected. An incomplete collection does not count as matching output.

## Current scope

The supplied Python/uv, explicit Python/pip, and root npm profiles remain the
execution surface. Acquisition-only success is `prepared`, with no verified
pass. Installed Docker image IDs, OS and architecture are inspected before review,
bound in the contract, and used for execution. Images must already be installed;
ReproCheck uses `--pull=never`. Missing image identity cannot establish equivalence.
Host evidence describes launch inputs; child runtime identity remains unmeasured.
Resource limits are best effort; host CPU limits are omitted when terminal threads
make POSIX pre-exec unsafe. No automatic source repair or resumable execution exists.

`reprocheck diff RECEIPT` reopens retained text/JSON/archive differences after exit.
`reprocheck diff A B --artifact PATH` compares live directories without executing
repository code. `/quit` and `/exit` both leave the session.
See [artifact investigation](artifact-investigation.md), [command reference](command-reference.md),
and [receipt compatibility](receipt-format.md).
