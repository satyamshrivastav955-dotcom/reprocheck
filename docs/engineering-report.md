# ReproCheck implementation and validation report

Validation date: 2026-10-21. Package version: **0.1.0**. This is a functioning,
tested local evidence workbench, with the validation boundaries below. Passing
these checks does not establish universal production readiness or reproducibility.

## Delivered behavior

The developer can inspect a repository, review a deterministic plan, approve its
digest, execute independent workspaces, inspect actual changed content, preserve
receipts, make a deliberate source edit, and compare a recheck. The terminal leads
with the pair result and each verification run's status. The final actual Docker
demonstration produced two passing runs and artifact drift (exit 1); its
[receipt](assets/product-drift-receipt.json) validates, including source
correspondence, and its [investigation output](assets/product-drift-output.txt)
identifies the changing line. README output is taken from that execution.

The public surface is `scan`, `plan`, `verify`, `experiment`, `run`, `shell`,
`diff`, `receipt validate`, `receipt compare`, and `doctor`. Optional prompt_toolkit
interaction adds persistent bounded history, completion, repository switching,
plan approval, actual execution milestones, cancellation and expandable findings.
It uses shared services; CI and JSON do not enter the composer. Rich supplies
optional progress; the base installation has no third-party runtime dependencies.

## Architecture and correctness

- Shared application contracts bind captured source bytes and permissions, argv
  arrays, cwd, environment digests, backend, selected artifacts, limits, and image
  identity. Changed inputs invalidate digest approval. The plan renderer uses the
  bound image observation. `--approve` authorizes the current invocation;
  `--approve-plan DIGEST` binds a previously reviewed contract.
- A frozen snapshot supplies independently materialized run workspaces. Root
  manifests and lockfiles are distinguished from nested projects. Unsafe paths,
  symlinks/junctions and source/output overlaps are rejected. Tool state beneath
  root `.reprocheck` is explicitly excluded by versioned source policy.
- One workflow outcome model separates preview, verification pass/failure,
  interruption, timeout, blockage, incomplete evidence and pair drift/match.
  Acquisition-only completion remains prepared/unverified. A pass requires the
  required verification argv sequence to complete successfully.
- Docker records an installed immutable image ID and executes with `--pull=never`.
  Dependency acquisition may use networking and lifecycle hooks; verification
  uses `--network none`. Docker never falls back to host execution.
- Output is bounded and redacted before persistence; truncation and failed pipe
  capture are explicit. Cancellation/timeout target owned process groups and
  container IDs; cleanup failures preserve the original diagnostic. Windows does
  not attempt tree termination after an exited root could have lost its identity.
- Artifact v2 manifests hash sorted relative paths, file sizes/content and
  directory membership. Empty, missing, unsafe, unreadable and resource-limited
  evidence cannot match. Complete manifests must cover every selected path.
- Text unified diffs, structured JSON paths, tree membership, archive entries,
  metadata and binary hash/size explanations are grounded in collected evidence.
  ZIP/TAR inspection never extracts or recursively opens archives. Input, entry,
  expansion, compression-ratio, LZMA-memory and time budgets constrain analysis.
- Receipt v2 protects timestamps and all retained evidence with canonical SHA-256,
  rejects unknown model fields and duplicate JSON keys, and validates cross-field
  source/plan/run/manifest/outcome invariants. V1 remains readable under its weaker
  historical timestamp policy. Comparison validates both receipts and qualifies
  changed inputs, criteria, environments and inconclusive results.

Focused modules separate discovery, application contracts/events/storage/outcomes,
backends, artifacts, explanation, receipts and presentation. CLI orchestration is
shared with the prompt; it remains in `cli.py` to avoid a second execution engine.
See [architecture](architecture.md), [receipt contract](receipt-format.md),
[artifact semantics](artifact-investigation.md) and [command reference](command-reference.md).

## Deliberate scope and residual risks

Supported execution profiles are uv/pytest, explicitly supported editable pip
environments, and root npm. Other detected package managers/ecosystems are not
silently executed. Python support remains `>=3.12,<3.13`; no version increase was
introduced. The optional terminal extra is Rich 14 and prompt_toolkit 3.

Matching selected artifacts in two runs is the entire match claim. Child runtime
and dependency resolution versions are not independently measured; image identity
and launch inputs are recorded. Host launcher-byte measurement does not bind
helpers, interpreter modules or shared libraries, and host execution is not
hermetic. Time-of-check filesystem/executable races remain a residual risk.

Source identity uses inherited documented discovery exclusions; it is not every
file on disk. Empty source directories and special entries are not materialized.
Artifact selection is separate and may include generated build directories.
The full exclusion list is in [receipt-format.md](receipt-format.md).

No signing, authenticated provenance, automated source repair, resumable run,
environment-variation matrix, VM backend, cloud/AI service or unrestricted shell
execution was added. Reprotest remains a complementary environment-variation tool.
Diffoscope is optional and processes explicit local files through a bounded host
adapter; its helper coverage is not replicated by the core.

Docker still trusts its daemon/kernel/image and uses the image user and writable
root filesystem. Host has no filesystem/network isolation; process cleanup is
best effort, especially escaped descendants or a stopped Docker daemon. Budgets
cannot preempt a stalled filesystem call. Persistent redaction is heuristic;
unlabeled secrets can escape it. Prompt history skips recognized credentials but
does not rewrite old history. Full artifacts are discarded; bounded redacted
previews may still contain sensitive data. Review selections before sharing.

Physical Windows Terminal/PowerShell and Linux interactive screen appearance,
macOS, Windows container backends, hostile concurrent mutation, arbitrary large
repositories and exhaustive binary/format helper behavior are unverified.
Virtual terminal input, narrow/plain/color rules and Windows paths were tested.
No outside-developer usability study or public CI run is claimed.

## Exact validation and results

Native platform: **Microsoft Windows 11 Home Single Language**, PowerShell,
Python **3.12.14**. Host uv **0.12.17**. Linux checks used an actual read-only source
mount in the uv Debian image, Python **3.12.12**, uv **0.9.30**. Docker Desktop's
Linux Engine was **29.8.2**. WSL's Python 3.14 was outside the declared support
range and was not used as a supported-version validation.

The project quality gate was executed directly (GNU Make wrapper was not needed):

```powershell
.\.reprocheck\dev-env\Scripts\ruff.exe check src tests
.\.reprocheck\dev-env\Scripts\ruff.exe format --check src tests
.\.reprocheck\dev-env\Scripts\mypy.exe src
.\.reprocheck\dev-env\Scripts\python.exe -m pytest --basetemp .reprocheck/final-evidence-windows --tb=short
```

Ruff lint and format: **exit 0**, 84 files formatted. Strict mypy: **exit 0**, 58
source files. Windows pytest: **312 passed, 5 skipped in 54.74 s; exit 0**. The
five cases require opt-in real Docker, and were run separately below.

Actual Linux quality/test command:

```powershell
docker run --rm --name reprocheck-evidence-linux --mount 'type=bind,src=C:/Users/satya/PROJECTS/reprocheck,dst=/src,readonly' --workdir /tmp --env UV_PROJECT_ENVIRONMENT=/tmp/reprocheck-dev --env PYTHONDONTWRITEBYTECODE=1 --env RUFF_CACHE_DIR=/tmp/ruff-cache --env MYPY_CACHE_DIR=/tmp/mypy-cache --entrypoint /bin/sh ghcr.io/astral-sh/uv:python3.12-bookworm-slim -c 'cd /src && uv sync --locked --dev && uv run --no-sync ruff check src tests && uv run --no-sync mypy src && uv run --no-sync ruff format --check src tests && cd /tmp && /tmp/reprocheck-dev/bin/python -m pytest /src/tests -p no:cacheprovider --basetemp /tmp/reprocheck-tests --tb=short'
```

All Linux quality checks: **exit 0**. Linux pytest: **312 passed, 5 skipped in
44.65 s; exit 0**. Early harness attempts tried to write caches/fixtures under the
read-only source mount and failed; using writable `/tmp` fixed the harness.

Real Docker integration (images explicitly installed first):

```powershell
docker pull ghcr.io/astral-sh/uv:python3.12-bookworm-slim
docker pull node:22-slim
$env:REPROCHECK_DOCKER_TESTS='1'
.\.reprocheck\dev-env\Scripts\python.exe -m pytest tests/integration/test_workbench.py --basetemp .reprocheck/evidence-real-docker --tb=short
```

**7 passed in 94.37 s; exit 0**. This consists of five actual Docker cases (uv
drift, pip acquisition/offline unittest, npm match, timeout, cancellation) and
two CLI cases (JSON preview and a real local executable shim exercising digest
approval, drift, stale rejection, deliberate fix and receipt recheck). The shim
is not represented as real uv validation. Actual host uv/pytest drift also ran
separately: two passing runs, drift exit 1, receipt/source validation exit 0.

Unit/regression coverage includes first/second verification failure, pre-execution
blockage, interruption, missing evidence, stale source/settings/executable plans,
tampered/malformed receipts, incompatible criteria, changed JSON/text/archive
content, unsupported repositories, symlinks/traversal, archive resource limits,
redaction, history bounds, atomic persistence and render/CLI contracts.

Self-scan:

```powershell
.\.reprocheck\dev-env\Scripts\python.exe -m reprocheck scan . --format json --fail-on high --output .reprocheck/self-scan-complete.json
git diff --check
```

Both **exit 0**. Two medium warnings remain visible: RC-CMD-002 sees full and
targeted test invocations as differing command families; RC-PATH-001 sees the
intentional container PATH. Checks were not weakened or findings suppressed.

Packaging and container commands:

```powershell
uv build --out-dir .reprocheck/product-evidence-dist
docker build --tag reprocheck:evidence-session .
docker run --rm --read-only reprocheck:evidence-session --version
docker run --rm --read-only reprocheck:evidence-session --help
```

Sdist/wheel build and runtime image build **exit 0**. Installed read-only image
entry points **exit 0**, version 0.1.0. The build's root-pip warning remained
visible; it is not evidence of non-root isolation.

Clean Windows venvs installed the built wheel with core and terminal extras.
Core installed only ReproCheck; terminal installed Rich 14.3.4 and prompt_toolkit
3.0.53 plus their dependencies. Version/help, packaged schemas, noninteractive
welcome, installed scan/plan, receipt validation and diff ran independently of
source-directory cwd. Receipt validation exit **0**; drift diff exit **1** as
expected. Final post-report rebuild/install commands and statuses are recorded
in the completion checkpoint below.

Real optional diffoscope 332 smoke command:

```powershell
docker run --rm --name reprocheck-deep-analysis-native --mount 'type=bind,src=C:/Users/satya/PROJECTS/reprocheck,dst=/src,readonly' --workdir /tmp --env PYTHONDONTWRITEBYTECODE=1 --entrypoint /bin/sh ghcr.io/astral-sh/uv:python3.12-bookworm-slim -c 'apt-get update -qq && apt-get install -y --no-install-recommends libmagic1 libarchive13 >/tmp/apt.log && uv pip install --system diffoscope /src/.reprocheck/product-final-dist/reprocheck-0.1.0-py3-none-any.whl >/tmp/pip.log && printf old > /tmp/first.txt && printf new > /tmp/second.txt && reprocheck diff /tmp/first.txt /tmp/second.txt --deep --format json'
```

**Exit 1**, `classification=different`, actual `-old/+new` diff. Diffoscope's
max-report-size warning remains in the diagnostic. Earlier missing package
metadata/native-library setups failed and reported errors; this completed setup
resolved them. Only this small text case establishes actual external-tool execution.

A local performance observation collected 1,000 files / 1,152,000 bytes in
4.746 s, a single file in 0.0199 s and a self-scan in 1.845 s. This is one Windows
measurement, not a benchmark or comparative performance claim. Entry/read/time
budgets remain the operational contract.

## Install and use

From this checkout, without replacing an existing environment:

```powershell
uv python install 3.12
$env:UV_PROJECT_ENVIRONMENT = '.reprocheck/dev-env'
uv sync --locked --dev --extra terminal
.\.reprocheck\dev-env\Scripts\reprocheck.exe shell .
```

Standard package installation on Python 3.12: `python -m pip install .` for the
base CLI, or `python -m pip install ".[terminal]"` for interaction. A publication
to a registry is not part of this session.

The exact noninteractive workflow (use installed `reprocheck` or the executable
above):

```powershell
docker pull ghcr.io/astral-sh/uv:python3.12-bookworm-slim
reprocheck scan examples/reproducibility-drift-python
reprocheck plan examples/reproducibility-drift-python --mode experiment --artifact reprocheck-demo-artifact.txt --format json --output .reprocheck/plan.json
$plan = Get-Content .reprocheck/plan.json -Raw | ConvertFrom-Json
# Review source, argv, backend, immutable image and limits before approval.
reprocheck experiment examples/reproducibility-drift-python --artifact reprocheck-demo-artifact.txt --approve-plan $plan.digest --receipt .reprocheck/drift.json
reprocheck diff .reprocheck/drift.json
reprocheck receipt validate .reprocheck/drift.json --repository examples/reproducibility-drift-python
```

Expected fixture experiment/diff exit: 1; receipt validation: 0. After a deliberate
fix, create/review a fresh plan and save `.reprocheck/recheck.json`; then run
`reprocheck receipt compare .reprocheck/drift.json .reprocheck/recheck.json --format json`.
Changed inputs are disclosed and a comparable drift-to-match recheck does not
establish causation. Default/detailed exit semantics are in the command reference.

## Repository preservation and concurrent activity

Initial inspection found branch `main`, HEAD `e473eec`, existing modified and
untracked planning, presentation, application and terminal work. Those changes
were preserved and extended. No destructive reset/clean, commit, push, remote
mutation or history rewrite was issued by this implementation agent.

During completion, another process advanced HEAD and committed the shared changes
(observed through `8541c9c`), then moved HEAD back to `e473eec` while preserving
the working files. These commit/reset operations were observed in the reflog;
none was issued by this implementation agent. Final inspection sees `main` at
`e473eec` with the complete product delta modified/untracked for review. Concurrent
repository writers remain outside this agent's control. Inspect `git status --short` and the comparison to
`e473eec` for the complete product delta. Local validation state/environments/builds
remain under ignored `.reprocheck` and are not source deliverables.

The inventory below is the complete delivered difference from the initially
observed HEAD plus new review files. It includes preexisting user work; it is
not an assertion that every listed file was created wholly by this session.

## Complete changed-file inventory

```text
.dockerignore
.github/workflows/ci.yml
.gitignore
README.md
docs/architecture.md
docs/artifact-investigation.md
docs/assets/README.md
docs/assets/product-drift-output.txt
docs/assets/product-drift-receipt.json
docs/assets/render-welcome.py
docs/assets/reprocheck-terminal-concept.html
docs/assets/reprocheck-terminal-preview.svg
docs/command-reference.md
docs/competitive-landscape.md
docs/engineering-report.md
docs/professional-tool-plan.md
docs/receipt-format.md
docs/reproducibility-drift-demo.md
docs/security-model.md
docs/supported-platforms.md
docs/terminal-guide.md
pyproject.toml
schemas/receipt-v2.json
schemas/report-v1.json
src/reprocheck/__init__.py
src/reprocheck/application/__init__.py
src/reprocheck/application/contracts.py
src/reprocheck/application/events.py
src/reprocheck/application/outcomes.py
src/reprocheck/application/scan.py
src/reprocheck/application/storage.py
src/reprocheck/archives.py
src/reprocheck/cli.py
src/reprocheck/comparisons.py
src/reprocheck/discovery.py
src/reprocheck/fingerprint.py
src/reprocheck/integrations.py
src/reprocheck/investigation.py
src/reprocheck/receipts/builder.py
src/reprocheck/receipts/canonical.py
src/reprocheck/receipts/compare.py
src/reprocheck/receipts/invariants.py
src/reprocheck/receipts/io.py
src/reprocheck/receipts/validator.py
src/reprocheck/reporting/__init__.py
src/reprocheck/reporting/json_report.py
src/reprocheck/reporting/markdown.py
src/reprocheck/reporting/terminal.py
src/reprocheck/terminal/__init__.py
src/reprocheck/terminal/history.py
src/reprocheck/terminal/render.py
src/reprocheck/terminal/session.py
src/reprocheck/terminal/style.py
src/reprocheck/verification/artifacts.py
src/reprocheck/verification/docker_identity.py
src/reprocheck/verification/executor.py
src/reprocheck/verification/experiment.py
src/reprocheck/verification/planner.py
src/reprocheck/verification/redaction.py
src/reprocheck/verification/workspace.py
src/reprocheck/welcome.py
tests/integration/test_workbench.py
tests/unit/test_cli.py
tests/unit/test_execution_scoring.py
tests/unit/test_experiment.py
tests/unit/test_investigation.py
tests/unit/test_outcomes.py
tests/unit/test_phase1_contracts.py
tests/unit/test_pip_docker_environment.py
tests/unit/test_python_profiles.py
tests/unit/test_receipt_cli_regressions.py
tests/unit/test_receipts.py
tests/unit/test_terminal_workflow.py
tests/unit/test_verification.py
tests/unit/test_welcome.py
uv.lock
```

## Completion checkpoint

Final sdist and wheel were rebuilt with the updated documentation:

```powershell
uv build --out-dir .reprocheck/product-complete-dist
uv pip install --reinstall --python .reprocheck/product-final-base/Scripts/python.exe .reprocheck/product-complete-dist/reprocheck-0.1.0-py3-none-any.whl
uv pip install --reinstall --python .reprocheck/product-final-terminal/Scripts/python.exe '.reprocheck/product-complete-dist/reprocheck-0.1.0-py3-none-any.whl[terminal]'
```

Build and both installs **exit 0**. From the system temporary working directory,
the installed base entry point reported version 0.1.0 (**exit 0**), validated
`docs/assets/product-drift-receipt.json` with source correspondence (**exit 0**),
and reopened the JSON drift explanation (**exit 1**, expected). The terminal-extra
entry point produced its compact redirected welcome (**exit 0**). Schema package
content and source-module correspondence were checked in the built wheel.

Final lint/format/mypy and `git diff --check` **exit 0**. Final self-scan at high
threshold **exit 0**; medium findings remain visible. Documentation-only updates
after the 312-test gates do not change the tested application. CI now explicitly
pulls both Python/uv and Node images before its opt-in integration suite.

Final package-source comparison subsequently detected that a concurrent writer had
replaced `cli.py` with the initial HEAD contents. The older copy was preserved at
`.reprocheck/concurrent-preserved/src/reprocheck/cli.py`; its correspondence to
`e473eec` was checked before restoring the already validated CLI from the built
wheel. No other Python source differed. After restoration, all application source
bytes and packaged schemas matched the final wheel, main documentation links
resolved, and the 76-file inventory matched Git's modified/untracked list.
A further full Windows quality/test gate checked the restored tree.

Restoration quality/test command: the same Ruff lint/format and strict mypy gates,
then `.\.reprocheck\dev-env\Scripts\python.exe -m pytest --basetemp .reprocheck/restored-final-validation --tb=short`.
All gates **exit 0**; **312 passed, 5 skipped in 48.38 s**. Linux and real Docker
results above apply to identical application bytes. The final local hash inventory
is `.reprocheck/final-validation-files.json` for detecting concurrent changes.
