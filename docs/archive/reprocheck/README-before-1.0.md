# WorksThere

**Passing tests doesn't prove reproducibility.**

WorksThere runs approved verification plans twice in independent workspaces,
compares selected artifacts, and records inspectable evidence—not just an exit code.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-333333)](pyproject.toml)
[![MIT license](https://img.shields.io/badge/license-MIT-750014)](LICENSE)

[Quick start](#quick-start) · [Drift demo](#live-demo-detect-artifact-drift) ·
[Architecture](#architecture) · [Security](#security-and-trust-boundaries)

```text
worksthere 0.1.0  Python build reproducibility
Build twice. Compare. Explain.

  Do two independent builds make the same artifacts?
  If not, see what changed.
  ------------------------------------------------------------
  GET STARTED
    worksthere scan .   inspect the project; runs none of its code
    worksthere plan .   review an experiment before anything runs
    worksthere doctor   check which tools are installed
    worksthere --help   all commands and options
  ------------------------------------------------------------
  HOW IT WORKS
    1  Inspect  scan reads files only
    2  Approve  plan shows exact commands; runs only after approval
    3  Compare  compares artifacts; --receipt FILE saves the evidence
  ------------------------------------------------------------
  Tip: start with worksthere scan .
```

Bare `worksthere` prints this welcome and exits. `worksthere shell` opens an
optional workspace with completion, history, expandable findings, plan review,
progress, and saved evidence. [Terminal guide](docs/terminal-guide.md).

![Actual terminal renderer output: compact inspection and two passing runs with artifact drift. Static SVG preview, not an interactive screenshot.](docs/assets/reprocheck-terminal-preview.svg)

## Why two passing runs can still drift

A test can pass while its output contains a timestamp, a random identifier, or
another changing value. Command success answers **“did verification pass?”**
Artifact comparison asks **“did both runs produce the same selected output?”**

![Two actual passing verification runs produced different selected artifact hashes. The experiment reports drift_detected: reproducibility is not established.](docs/assets/reprocheck-drift-insight.png)

The bundled Python fixture demonstrates exactly this gap: **two `verified_pass`
runs, different artifact hashes, `drift_detected`.** Neither passing run is
relabeled as a test failure; the pair-level reproducibility conclusion is negative.

*The illustrated hashes come from a real `python-uv` experiment using the
explicitly acknowledged host backend—not a Docker capture. Host execution is not
a sandbox. [Recorded conditions and full hashes](docs/assets/README.md#3-the-reproducibility-gap--observed-not-simulated).*

**Explore:** [Commands](#commands) · [Results and scores](#understanding-the-results) ·
[Profiles](#supported-profiles-and-backends) · [Limitations](#limitations-and-project-maturity) ·
[Development](#development) · [Documentation](#documentation)

## Quick start

**You need:** Python **3.12**, [uv](https://docs.astral.sh/uv/getting-started/installation/)
(CI uses `0.12.17`), and Git. Docker Engine or Docker Desktop is needed for the
isolated demo—not for static scans. GNU Make is only needed for the quality-gate wrapper.

### Install and inspect

These commands work in **POSIX shells and Windows PowerShell**:

```bash
git clone https://github.com/satyamshrivastav955-dotcom/reprocheck.git
cd reprocheck
uv python install 3.12
uv sync --locked --dev --extra terminal
uv run --locked worksthere
uv run --locked worksthere scan .
```

Already in a checkout? Start at `uv python install 3.12`. Dependencies stay in the
project environment; no global `worksthere` installation is required. Initial
runtime/dependency acquisition needs network access or a populated cache.

No cloud account or required environment variables are needed. `NO_COLOR` and
`TERM` affect terminal presentation only. For scripting, use
`uv run --locked worksthere --help`; JSON stdout contains only JSON. Plan review
and execution progress go to stderr. The interactive interface is optional:
`pip install ".[terminal]"` from this checkout includes it; base installation supports all
headless commands without third-party runtime dependencies.

**Where evidence goes:** reports print to stdout unless `--output FILE` is given;
`--receipt FILE` saves verification/experiment evidence at the path you choose.
The guided `run` command saves a receipt and report beneath
`TARGET/.worksthere/runs/` by default. This reserved directory is excluded from
new source fingerprints and snapshots. Interactive input history stays under root `.worksthere` too.
Paths such as `.worksthere/experiment-receipt.json` are relative to your shell's current directory.
Temporary run workspaces are cleaned up; selected artifacts are represented in
the receipt by manifests and hashes, not an exported copy of their contents.

## Live demo: detect artifact drift

Install the image explicitly before reviewing a Docker plan:

```powershell
docker pull ghcr.io/astral-sh/uv:python3.12-bookworm-slim
```

The engine executes the installed immutable ID with `--pull=never`. A changed
image or source invalidates `--approve-plan DIGEST`. A fresh `--approve` grants
approval for that invocation. The optional `--detailed-exit-codes` distinguishes
drift (5), failed verification (4), incomplete evidence (6), blocked (7), timeout (8), and a plan awaiting approval (9).


The [bundled fixture](examples/reproducibility-drift-python/tests/test_artifact.py)
writes a fresh random value to `reprocheck-demo-artifact.txt`, then passes its
test. Repeating that success does not make its output deterministic.

**Review before running.** With Docker running, preview the experiment in a
POSIX shell. This returns `1`, with no target commands executed:

```bash
uv run --locked worksthere experiment examples/reproducibility-drift-python \
  --profile python-uv --backend docker \
  --artifact reprocheck-demo-artifact.txt
```

After reviewing the argv plan and its network phases, explicitly approve both runs:

```bash
uv run --locked worksthere experiment examples/reproducibility-drift-python \
  --profile python-uv --backend docker \
  --artifact reprocheck-demo-artifact.txt \
  --receipt .worksthere/experiment-receipt.json --format terminal --approve
```

The current [captured Docker result](docs/assets/product-drift-receipt.json) shows:

```text
  ARTIFACT DRIFT
  Verification runs: 2/2 passed.
  python-uv-run-1: verified_pass
  python-uv-run-2: verified_pass
  Both runs passed; selected artifact bytes differed.

  changed: reprocheck-demo-artifact.txt
  --- Run A
  +++ Run B
  @@ -1 +1 @@
  -a788ed289de7067202df25a009e40afa
  +27fcca875fc0e4cb95c9aa7beff3b826
```

**Exit `1` is the intended result:** verification succeeded twice, but the
selected artifact differed. This is an excerpt of real final command output;
[full investigation output](docs/assets/product-drift-output.txt) includes hashes.
Exact content and hashes change on rerun.

Validate your generated receipt separately—do not put this behind `&&`, because
the drift experiment intentionally exits nonzero:

```bash
uv run --locked --offline worksthere receipt validate \
  .worksthere/experiment-receipt.json --repository examples/reproducibility-drift-python
```

Expect `valid` with exit `0`. That confirms receipt integrity and source
correspondence, **not** reproducibility or producer identity.

<details>
<summary>Windows PowerShell: preview, approve, validate</summary>

Preview first. Then repeat with the explicit approval and receipt options:

```powershell
uv run --locked worksthere experiment `
  examples/reproducibility-drift-python `
  --profile python-uv --backend docker `
  --artifact reprocheck-demo-artifact.txt

uv run --locked worksthere experiment `
  examples/reproducibility-drift-python `
  --profile python-uv --backend docker `
  --artifact reprocheck-demo-artifact.txt `
  --receipt .worksthere/experiment-receipt.json `
  --format terminal --approve

uv run --locked --offline worksthere receipt validate `
  .worksthere/experiment-receipt.json `
  --repository examples/reproducibility-drift-python
```

The preview and drift commands return `1`; validation should return `0`.
Use `$LASTEXITCODE` immediately after a command to inspect its process status.

</details>

Artifact paths are relative to **each materialized workspace**, not the shell's
working directory. Repeat `--artifact` to select more files or directories.
Missing or unselected artifacts cannot establish reproducibility.

Need the full walkthrough or a trusted-fixture host execution? See the
[guided Docker demo](docs/reproducibility-drift-demo.md) and
[recorded host recipe](docs/assets/README.md#reproduce-the-captured-host-workflow).
Without Docker or Podman, `--local` runs on this computer from an empty home. It is not a sandbox.

## How it works

![WorksThere experiment workflow: repository inspection, plan review, a distinct --approve gate, isolated execution, two-run artifact comparison, and a JSON evidence receipt.](docs/assets/reprocheck-experiment-workflow.png)

- **Approval is a boundary, not a prompt to click through.** `verify` and
  `experiment` show the planned argv and network intent. Omit `--approve` to
  inspect them without executing target code.
- **One snapshot, two independent workspaces.** The experiment freezes the
  source and plan, then compares manifests for the artifacts you selected.
  Docker is the default backend; host mode is explicitly selected non-isolated execution.
- **Evidence survives the workspace.** The receipt records source fingerprints,
  command outcomes, environments, artifact hashes and limitations for local validation.

## Understanding the results

Four different claims are kept separate. A positive result in one layer does
not imply a positive result in another:

| Layer | Question answered | Example values |
|---|---|---|
| Static assessment | What does the repository expose or omit? | `looks_correct`, `static_fail`; unsupported checks stay explicit |
| Verification run | Did a verification phase complete successfully? | `pass`, `fail`, `prepared`, `blocked`, `denied`, `timeout`, `canceled` |
| Experiment | Did both runs pass and all selected artifacts match? | Classification below; artifact equality is recorded separately |
| Receipt integrity | Does the supported receipt match its canonical hash? | `valid` or `invalid`—not a signature |

### Experiment classifications

| Result | What it establishes |
|---|---|
| `reproducible` | Both runs passed; every selected artifact matched under the recorded conditions. |
| `drift_detected` | Both runs passed; at least one selected artifact differed. |
| `pass_fail_disagreement` | One run passed and the other failed. |
| `both_failed` | Both runs reached verification and failed. |
| `infrastructure_failure` | Startup, acquisition, backend or timeout failure prevented a meaningful comparison. |
| `comparison_invalid` | The source or frozen comparison contract was inconsistent. |
| `incomplete` | Runs, selected artifacts or other required evidence was missing. |
| `plan_only` | Preview awaiting approval; no experiment executed. |

`comparison_valid: true` means the pair can be meaningfully compared, not that
it is reproducible. `artifacts_match` in the detailed terminal report corresponds to
`artifact_equal` in the experiment comparison data.

### Scores are not reproducibility percentages

- **`score / denominator`** summarizes static readiness, using the least
  optimistic applicable finding in each weighted group. Unsupported and
  not-applicable findings are excluded before weighting.
- **`coverage`** is the fraction of the 100-point model that applies to this
  repository—not test coverage or confidence in reproducibility.
- **`verified_score`** is separate execution evidence. Recognized test/build
  outcomes linked to `RC-CMD-001` can earn the **commands** group's 15 points;
  acquisition alone earns none. Failed, denied, missing or unlinked execution
  evidence earns no positive credit. On a static-only scan it is unavailable.

The verified denominator retains all statically applicable groups; unverified
groups remain zero and appear in limitations. Passing tests do not verify CI,
lockfiles, portability, environment documentation or repository hygiene, and do
not erase static findings. Command-execution credit can coexist with
`drift_detected`. JSON, Markdown, and `--verbose` retain separate scores and
group breakdowns; the default terminal report focuses on outcomes and next actions.

## Commands

Inspect drift later with `worksthere diff RECEIPT`. Text/JSON and bounded ZIP/TAR
entry explanations are first-party features; `diff --deep` invokes optional
host-installed diffoscope on two explicit files. Compare an earlier receipt with
a new one using `receipt compare FIRST SECOND --format json`; compatibility and
changed source inputs are reported before any recheck conclusion.

[Complete command reference](docs/command-reference.md) ?
[Artifact policy](docs/artifact-investigation.md) ? [Receipt v2](docs/receipt-format.md)


| Command | Use it to | Executes target code? |
|---|---|---|
| `scan PATH` | Inspect static reproducibility signals | No |
| `plan [PATH]` | Review a captured source and execution contract; exit 0 | No |
| `run [PATH]` | Review, execute, and save evidence in one flow | After terminal confirmation or `--approve` |
| `shell [PATH]` | Open the persistent terminal workspace | Only through an approved run |
| `verify PATH` | Preview or execute one recognized verification plan | Only with `--approve` |
| `experiment PATH --artifact PATH` | Run twice and compare selected output | Only with `--approve` |
| `receipt validate FILE` / `receipt compare FIRST SECOND` | Check or compare saved evidence | No |

### Scan and export

Terminal summaries are the human-readable default. `--verbose` expands the full
report; `--plain` disables color and animations. `--color auto|always|never`,
`NO_COLOR`, and `TERM=dumb` control presentation. JSON is the machine-readable interface;
Markdown produces a review artifact:

```bash
uv run --locked worksthere scan . --format json --output report.json --fail-on high
uv run --locked worksthere scan . --format markdown --output report.md
```

### Preview, then approve one verification

Use a profile that matches the target; this checkout supports `python-uv`:

```bash
uv run --locked worksthere verify . --profile python-uv --backend docker

# Only after reviewing the plan:
uv run --locked worksthere verify . --profile python-uv --backend docker \
  --approve --receipt verification-receipt.json
```

The unapproved preview returns `1`: no verification has been completed.
`--format terminal|json|markdown`, `--output FILE`, `--receipt FILE` and
`--fail-on SEVERITY` are available on both execution commands. Run
`worksthere verify --help` or `worksthere experiment --help` through uv for the
full option reference; the [two-run recipe](#live-demo-detect-artifact-drift) is above.

To invoke this checkout from elsewhere, separate uv's project path from the target:

```bash
uv run --project /path/to/worksthere --locked worksthere scan /path/to/target
```

```powershell
uv run --project C:\src\worksthere --locked worksthere scan C:\src\target
```

**Exit policy:** `0` means an acceptable result under the command's policy;
`1` means a policy finding, failed/blocked/incomplete verification, negative
experiment conclusion, failed receipt integrity validation or changed receipt comparison.
`2` means invalid usage/input; `3` an unexpected internal error; `130` interruption.
An experiment can exit `0` only when reproducibility is established **and** the
selected static-finding threshold is satisfied. The default `--fail-on` is `high`.

## Receipts and integrity

Receipts are portable JSON records of the source fingerprint, profile/backend,
commands, environments, outcomes, artifact manifests and limitations. Validation
and comparison are local operations; neither runs repository code:

```bash
uv run --locked --offline worksthere receipt validate verification-receipt.json
uv run --locked --offline worksthere receipt compare before.json after.json
```

`validate` checks the supported structure and canonical SHA-256 metadata. Add
`--repository PATH` to check the recorded source fingerprint too. `compare`
validates both inputs, then prints `equal` or `changed` and the changed evidence
categories; changed evidence returns `1`, invalid comparison input returns `2`.

> **Integrity is not authenticity.** A `valid` receipt can describe failed tests
> or artifact drift. Its hash is not a digital signature or external provenance
> attestation: someone who rewrites both the content and hash can create another
> integrity-valid receipt.

See the [versioned receipt contract](docs/receipt-format.md) for details.

## Supported profiles and backends

| Profile | Requirements | Commands planned |
|---|---|---|
| `python-uv` | `pyproject.toml` and `uv.lock` | `uv sync --locked`, then `uv run --no-sync python -m pytest` when tests are present |
| `python-pip-editable` | Python metadata, discoverable test environment; explicit opt-in | Editable install with recognized test/dev requirements/extras, then pytest or unittest |
| `node-npm` | `package.json` and `package-lock.json` | `npm ci`, then declared `npm test`/`npm run build` scripts |
| `python-build` | `pyproject.toml` with `[build-system]`; explicit opt-in | `uv build --out-dir dist` (network on for build requirements); `experiment` compares `dist` by default and explains wheel/sdist differences |

Aliases are `python`, `python-pip` and `node`. pnpm, Yarn, unfamiliar lockfiles and
other ecosystems are not silently translated into npm or Python verification.
For editable pip, an ambiguous runner or dependency setup stops planning rather
than attempting a known-incomplete environment. PEP 735 groups are **not** pip
extras and remain unsupported by that profile. An unlocked editable install does
not establish dependency determinism. [Supported layouts and limits →](docs/supported-platforms.md)

- **Docker** is the default and the required backend for the documented isolated
  experiment. Missing Docker blocks execution; there is no silent host fallback.
- **Host** requires `--local` (short for `--backend host --allow-host-exec`). It is a local-only,
  explicit local execution with no enforced network isolation.

## Architecture

A local-first Python engine with optional terminal dependencies. The
[workflow above](#how-it-works) is implemented as separate inspection,
planning/execution, comparison and evidence layers:

- [`discovery.py`](src/worksthere/discovery.py),
  [`fingerprint.py`](src/worksthere/fingerprint.py) and [`checks/`](src/worksthere/checks/)
  perform bounded static inspection without invoking target code.
- [`verification/`](src/worksthere/verification/) owns profile planning,
  approval-gated execution, clean workspaces, two-run classification and artifact manifests.
- [`receipts/`](src/worksthere/receipts/) builds canonical JSON evidence,
  validates integrity and compares saved receipts.
- [`cli.py`](src/worksthere/cli.py) connects these layers;
  [`reporting/`](src/worksthere/reporting/) renders terminal, JSON and Markdown output.

[Architecture and evidence flow →](docs/architecture.md)

## Security and trust boundaries

**Before approval:** static scanning and planning read repository files. They do
not run README commands, package scripts, CI jobs, Dockerfiles or installers.
`--approve` gates target execution; it does not make the target trustworthy.

**After approval:** dependency installers, build backends and test/package
scripts can execute repository-controlled code. The executor uses argv arrays
with `shell=False`, workspaces holding only what git tracks, containment/symlink checks, an
environment allowlist, bounded redacted output, timeouts, process-group cleanup
and best-effort Unix resource limits.

**Network and isolation:** setup, image acquisition and dependency installation
may need network access. Docker verification commands use `--network none`,
with capability dropping and configured resource controls. This is bounded
isolation, not complete hermeticity: the daemon, host kernel, image, image user
and install hooks remain trusted. Universal non-root execution is not guaranteed.
Host mode is neither a sandbox nor a network-isolation mechanism.

**Review before approving:** argv, profile, backend/image, acquisition phases,
selected artifact paths and reported limitations. Do not expose credentials or
a production Docker socket to an untrusted target. Receipt validation checks
integrity—not the honesty of the producer or safety of the code.

[Read the security model →](docs/security-model.md)

## Where WorksThere fits

For maintainers inspecting an unfamiliar checkout, developers investigating
changing outputs, and reviewers who need evidence beyond a green test command.
The focus is a **reviewable plan → approved experiment → portable receipt**.

[`reprotest`](https://manpages.debian.org/testing/reprotest/reprotest.1.en.html)
already repeats builds under environment variations and compares artifacts;
WorksThere does not replace its variation matrix or diffoscope integration.
[`diffoscope`](https://diffoscope.org/) remains useful for deeply investigating
*why* outputs differ once drift has been detected.

Keep your CI, Dagger pipelines, repo2docker environments, Bazel builds, uv/Ruff
tooling, and security/provenance tools where they fit. WorksThere is not a hosted
runner, package manager, vulnerability scanner or signed provenance system.
The [competitive landscape](docs/competitive-landscape.md) preserves the detailed
comparisons, evidence and non-goals.

## Limitations and project maturity

WorksThere **0.1.0 is a prototype**, with a Python-first two-run experiment and
explicit verification profiles for Python and npm. Linux/Windows support and
layout constraints are documented in [supported platforms](docs/supported-platforms.md).
The presentation's recorded demo used Linux host execution; it is not evidence
of a Docker or native PowerShell run.

- A conclusion applies only to the recorded **source snapshot, profile, backend,
  environment and selected artifacts**—not every machine or every possible run.
- Matching hashes cover only the selected outputs. Passing tests do not prove
  the tests are correct. Missing artifact evidence remains incomplete.
- Static checks are conservative, bounded heuristics. They do not resolve full
  dependency graphs or prove security, malware absence or dependency determinism.
- This is not an environment-variation matrix, universal hermetic build system
  or release/deployment attestation. Read the receipt's limitations with its result.

## Troubleshooting

| Situation | Meaning and next step |
|---|---|
| Missing uv or wrong Python | Install uv, then `uv python install 3.12` and `uv sync --locked --dev`. Python must be `>=3.12`. |
| Docker unavailable | Podman is used when installed. With neither, add `--local` to run on this computer; it is never chosen for you. |
| Preview is denied/incomplete | Expected without approval. Review the plan before adding `--approve`. |
| Profile rejected | Check `uv run --locked worksthere verify --help` and the target's required manifests, lockfile and test dependencies. |
| Artifact missing | Select a workspace-relative path actually written by the verification commands; the fixture writes its file during pytest. |
| Receipt is `invalid` | Preserve the original. Inspect the error for malformed/unsupported content, changed integrity metadata or a source mismatch. |

## Development

Install once, then run the canonical offline quality gate:

```bash
uv sync --locked --dev
make test
```

`make test` runs Ruff lint, strict mypy, formatting validation and pytest through
locked/offline uv execution. Install dependencies first; acquisition itself is
not promised to work offline. Without GNU Make—including in PowerShell—run the
same checks directly:

```bash
uv run --locked --offline ruff check src tests
uv run --locked --offline mypy src
uv run --locked --offline ruff format --check src tests
uv run --locked --offline python -m pytest
```

Standard-library discovery is also available via
`uv run --locked --offline python -m unittest discover -s tests -p 'test_*.py'`;
it uses the project's Python environment but does not replace the full quality gate.

### Build and run the runtime image

The following commands also work unchanged in PowerShell:

```bash
uv build
docker build --tag worksthere:local .
docker run --rm --read-only worksthere:local --version
```

The runtime image packages the CLI; verification uses its own backend profile
images and requires Docker access. Building or running this image alone does
not perform an isolated experiment. The [CI workflow](.github/workflows/ci.yml)
runs the locked gate, a self-scan, the image build and its entry-point smoke test.

### Contributing

Keep changes focused on evidence quality, portability and honest user
communication. Preserve the approval boundary, run the quality gate, update
receipt/platform documentation and add regression tests for changed evidence or
security semantics. Keep generated receipts, builds, environments, credentials
and machine-specific paths out of commits.

## Documentation

- [Guided reproducibility-drift demo](docs/reproducibility-drift-demo.md)
- [Architecture and trust boundaries](docs/architecture.md)
- [Supported platforms and profiles](docs/supported-platforms.md)
- [Receipt format](docs/receipt-format.md)
- [Security model](docs/security-model.md)
- [Static checks](docs/checks.md)
- [Benchmark methodology](docs/benchmark-methodology.md)
- [Competitive landscape](docs/competitive-landscape.md)
- [Visual sources and capture provenance](docs/assets/README.md)

## License

WorksThere is distributed under the [MIT License](LICENSE).

Validated implementation and limitations: [engineering report](docs/engineering-report.md).
