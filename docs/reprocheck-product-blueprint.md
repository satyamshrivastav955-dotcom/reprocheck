# ReproCheck product blueprint

**Status:** research and planning document. Nothing here is implemented by this document.
**Prepared:** 2026-10-26 against branch `main` @ `e473eec` plus a dirty working tree (68 uncommitted entries).
**Research access date for all external sources:** 2026-10-26.
**Scope rule:** every statement about *current* behaviour is labelled with a code location or a command that was run. Everything under "Proposed" is a design, not existing behaviour. Terminal mockups in §11 are simulated.

---

## Implementation status (updated after the first implementation pass)

Implemented in the working tree (uncommitted), each with tests: first-run welcome (bare `reprocheck` prints it and exits 0; `shell` opens the prompt); the result-screen output grammar; and, from the M0 list in section 19, F-03 (limits come from one set of constants), F-04 (Docker startup-error classification needs a client prefix and a client exit code), F-05 (`dist`, `build`, `coverage`, `htmlcov` are skipped at the repository root only), F-06 (omitted environment variable names are no longer written to receipts), F-07 (banner crash), F-08 (descriptor ownership), F-09 (redaction of `NPM_TOKEN`, `_authToken`, `AWS_SECRET_ACCESS_KEY`, `token=`, `Authorization: Basic`, URL and drive-path mangling), F-10 (read-only files no longer break workspace cleanup), F-11 (command output keeps its head and tail), F-12 in part (static test detection accepts `test/`, `test_*.py`, `*_test.py`), F-13 (an approved experiment with no artifacts is rejected before any run), F-18 (image inspection uses the execution environment), F-19 (mount quoting), the snapshot re-check before each run (part of F-02), and a separate detailed exit code 9 for a plan awaiting approval (F-01).

M1 started: the explicit `python-build` profile (`uv build --out-dir dist`, `dist` compared by default) and archive summaries with labelled, rule-based inferences (`timestamp-only`, `entry-order`, `container-header`). It is tested against a stand-in `uv`, **not** against a real Docker daemon or real build backends (no Docker daemon was running).

Not done: committing the work (M0.1), the executor-side digest check (the rest of F-02), in-run tool-version capture, receipt cross-check invariants and the `integrity.verified` rename (F-14), Docker `--user`/`--read-only`, SHA-pinned CI actions, Python 3.13, macOS, real-Docker validation of the build profile, the flaky test (not reproduced in 5 full runs and 25 file runs, cause unknown), monorepo support, the `--exit-code-mode` migration and everything after M1.

## 1. Executive recommendation

1. **Narrow the product to one defensible workflow and make it excellent:**
   *run a Python project's build (and optionally tests) twice from a frozen source snapshot in independent workspaces, then explain exactly why the selected artifacts (wheel, sdist, files) are or are not identical, and record that as a validated receipt.*
2. **Primary audience:** maintainers of Python libraries/packages who publish wheels and sdists. Secondary: release/CI engineers and developers chasing "green tests, different artifact" problems. Supply-chain teams are a *consumer* of receipts later, not the launch audience.
3. **Strategy B — Python-first.** Not a general repository analyzer (A), not a multi-language platform (C). Node/npm remain "detected, experimental" and leave the headline claims until they have their own acceptance suite.
4. **Do not reimplement what exists.** Use `uv`/`python -m build` to build, `diffoscope` for deep binary diagnosis, and treat `reprotest` as the environment-variation tool ReproCheck coexists with (and may later drive). ReproCheck's own value is the *controlled experiment contract + honest outcome model + Python-package-aware explanation + receipts + recheck loop*.
5. **The working tree already contains most of the 2026-10-21 redesign** (application layer, terminal session, receipt v2, artifact investigation) but **none of it is committed**, and `docs/engineering-report.md` itself records a concurrent writer reverting `cli.py` once. Securing that work is the first action (M0).
6. **Biggest gap between the repository and the promise:** there is no Python *build* profile. The planner only produces `uv sync --locked` / `pip install -e` / `npm ci` + tests (`verification/planner.py`). Wheel/sdist build comparison — the flagship workflow — is not implemented, and the artifact explainers know nothing about wheel/sdist semantics (RECORD, zip timestamps, entry ordering).
7. **Correctness work remaining is real but bounded** (§3): a Docker-error regex that can reclassify real results, redaction holes, a confirmed crash in the workspace banner, ignore-by-name semantics that silently drop source directories called `build`/`dist`, executor not enforcing the approved digest itself, and a flaky test.

**Minimum coherent release (v0.2):** M0 (correctness/hygiene) + M1 (Python build profile and wheel/sdist diagnosis) + the "M2-lite" UX items (severity-ordered findings, stable exit codes, plain/narrow/mono contract tests). Everything else is sequenced after evidence from real projects.

---

## 2. Current codebase assessment

### 2.1 What exists (verified by reading code and running commands)

| Area | State | Evidence |
|---|---|---|
| Static scan (no project code executed) | Implemented. Discovery uses `os.scandir`/byte reads with `O_NOFOLLOW`; command parsing only reads README/`pyproject.toml`/`package.json` as data. | `discovery.py` (`_file_digest`, `_open_regular_file`), `command_parser.py` imports only `json,re,shlex,tomllib`. Ran `reprocheck scan .` → exit 0, 13 checks, 2 medium findings. |
| Plan → digest-bound approval | Implemented in-process. `freeze_plan` snapshots source; `execution_contract` hashes plan, source, modes, backend, artifacts, image, limits; `--approve-plan DIGEST` binds a reviewed contract. | `application/contracts.py` (`plan_digest`, `execution_contract`, `freeze_plan`, `FrozenPlan.validate`), `cli.py` `_validate_approval`. |
| Independent runs | Two runs from one frozen snapshot into separate workspaces. | `verification/experiment.py`, `verification/workspace.py`. |
| Backends | `docker` (default, `--pull=never`, `--cap-drop ALL`, `no-new-privileges`, cpu/mem/pids limits, `--network none` for verification) and `host` (needs explicit acknowledgement). | `executor.py` `_docker_argv`. |
| Outcome model | `VerificationStatus` (incl. `PREPARED`, `ACQUISITION_FAILED`), `ExperimentStatus`, `WorkflowOutcome`, exit-code mapping. | `executor.py:83-94`, `experiment.py`, `application/outcomes.py`. |
| Artifact manifests/comparison | Fail-closed: missing/empty/unreadable/unsafe selections cannot match. Bounded text/JSON diffs, tree membership, ZIP/TAR entry listing without extraction. | `verification/artifacts.py`, `comparisons.py`, `archives.py`, `investigation.py`. |
| Receipts | v1 (legacy) and v2 (strict loader, duplicate-key rejection, semantic invariants, canonical SHA-256). Compare, validate, source correspondence. | `receipts/*`, `schemas/receipt-v2.json`. |
| Terminal UX | Compact summary, plain/NO_COLOR/narrow handling, optional `prompt_toolkit` shell with slash commands, optional Rich spinner. | `terminal/render.py`, `terminal/session.py`, `terminal/style.py`. |
| Deep diff | Optional bounded `diffoscope` adapter (`diff --deep`). | `integrations.py`. |
| Supported profiles | `python-uv`, `python-pip-editable`, `node-npm` — **root only**. | `planner.py:634-713`. |

### 2.2 Checks actually run for this review

| Check | Result |
|---|---|
| `git status --short`, `git log` | `main` @ `e473eec`; 68 uncommitted entries; ~20 untracked (new `application/`, `terminal/`, `archives.py`, `comparisons.py`, `investigation.py`, `integrations.py`, `receipts/invariants.py`, `verification/docker_identity.py`, `schemas/receipt-v2.json`, `tests/integration/`, six docs, concept HTML/SVG). |
| `reprocheck --version / --help / doctor` | exit 0; `doctor`: uv, python, npm, docker present; `diffoscope`, `reprotest` absent. |
| `reprocheck scan .` | exit 0; 13 checks; 2 medium findings (RC-CMD-002, RC-PATH-001 — the second flags a machine-specific path in `docs/engineering-report.md`). |
| `reprocheck plan . --format json` | produced a contract with a digest. |
| `reprocheck shell` without TTY | exit 2, as designed. |
| `NO_COLOR=1 reprocheck scan . --color always` | no escape codes emitted. |
| Full `pytest` (project venv, Python 3.12.14) | Run 1: **1 failed, 311 passed, 5 skipped** (`tests/unit/test_verification.py::WorkspaceAndExecutorTests::test_approval_and_host_policy_gate_execution`). Failure output was not captured. Re-running that test twice, its file, and the full suite with `-x` all passed: **312 passed, 5 skipped**. → *Flaky or order-dependent; cause unverified.* |
| `render_workspace_banner(empty_dir, "0.1.0")` | **Raised `UnboundLocalError: is_utf8`** (see F-07). |
| Redaction regexes loaded standalone | Gaps confirmed (F-09). |
| **Not run** | `verify`/`experiment`/`run`, Docker integration tests (5 skipped by design; need `REPROCHECK_DOCKER_TESTS=1`), Linux/macOS, Python ≠ 3.12, any registry access. Results claimed in `docs/engineering-report.md` (312 passed on Windows and Linux, 7 Docker integration passed) were **not independently re-run** here, except the Windows full-suite which reproduced 312/5 on the second run. |

### 2.3 Prior planning documents — reconciliation

| Document | Treatment |
|---|---|
| `docs/professional-tool-plan.md` (2026-10-21) | Good diagnosis of the P0 list; most P0s are now fixed in the working tree. Its flagship promise ("Python and Node", repair/assistant loop, `/`-command workbench) is **too wide**. Retain: events/application layer, contract digest, severity-first output. Drop for now: Node flagship, repair workflow, assistant. |
| `docs/engineering-report.md` | Useful evidence log; "delivered behavior" mostly matches code. Overstates in places (see §3 "status of reported problems"). Its own note on a concurrent writer is the strongest argument for committing. |
| `docs/competitive-landscape.md` | Accurate and appropriately modest. Extended in §5. |
| `docs/terminal-reference-matrix.md` | **Contains unverified or incorrect claims** about reference tools (e.g. describes OpenSRE as Go with "approval tokens"; the OpenSRE README describes a Python-based AI-SRE agent framework with interactive and headless modes, and does not claim reproducibility tooling; attributes `survey` prompts to `gh`). Do not cite it. |
| `docs/assets/reprocheck-terminal-concept.html` | Reused for ideas; the new concept (`docs/design/reprocheck-cli-concept.html`) supersedes it as the design reference. |

---

## 3. Confirmed problems and evidence

Classification: **CB** confirmed bug · **MC** missing capability · **UX** poor user experience · **AW** architectural weakness · **SR** security/evidence-integrity risk · **IT** intentional trade-off · **EL** external limitation · **UH** unverified hypothesis.

### 3.1 Status of the problems reported in the brief

| # | Reported problem | Verdict after code trace | Residual risk |
|---|---|---|---|
| R1 | Preview results appear as errors despite zero runs | **Partly true (UX).** A preview is `Assessment.INFO`, `workflow_state=plan_only`, `execution_started=False` (`cli.py` `_preview_report`). It is not an error status. But `exit_code()` returns **1** (`application/outcomes.py`), or 7 with `--detailed-exit-codes` — the same code as `BLOCKED`. A CI job cannot distinguish "needs approval" from "infrastructure blocked". `reprocheck plan` exits 0. | F-01 |
| R2 | Dependency preparation counted as verification | **Fixed in working tree.** `VerificationStatus.PREPARED` (`executor.py:92`, set at ~1053-1058); `PASS` requires `verification_completed`, else downgraded to `INFRA_ERROR`. | Command-level acquisition still gets `ResultState.VERIFIED_PASS` (phase distinguishes it); `_phase_class` (`executor.py:473`) uses purpose-text matching (F-12). |
| R3 | Displayed plan ≠ executed plan | **Fixed in-process.** The same `FrozenPlan` object is rendered and executed; cross-process safety via `--approve-plan DIGEST`. | Executor accepts any plan + `approved: bool` and never checks a digest (F-02); contract limits are hardcoded constants (F-03). |
| R4 | Root vs nested manifests/lockfiles | **Fixed for the wrong-lockfile case** (planner is root-only; nested manifests yield an error listing candidates, `planner.py:660-699`). | Monorepos unsupported (MC). Ecosystem detection matches markers at any depth while planning is root-only → inconsistent scan summary (UX). |
| R5 | Receipts/outputs altering source snapshots | **Fixed.** Root `.reprocheck` excluded by versioned policy (`discovery.py:218`, `fingerprint.py`); `validate_output_paths` (`application/storage.py`). | Name-based ignore applies at every depth (F-05). |
| R6 | Incomplete/misleading environment evidence | **Partly fixed.** Docker records immutable image ID, OS, architecture (`docker_identity.py`). | Runtime/tool versions inside the environment are not measured; run-to-run environment equality is tautological (F-06). |
| R7 | Inconsistent cleanup/cancellation | **Substantially improved.** Process-group kill / `taskkill /T`, cidfile + `docker rm --force` in `finally`, reader threads joined. | `shutil.rmtree` has no `onerror` (F-10, UH); descendants that escape their group are best-effort (EL). |

### 3.2 Findings (new, with evidence)

| ID | Class | Finding | Evidence | Fix direction |
|---|---|---|---|---|
| F-01 | UX/AW | Plan-only previews share exit 1 / detailed 7 with failures and blocks. | `outcomes.py` exit mapping; `cli.py` `_preview_report`. | Distinct code for "awaiting approval" (§14). |
| F-02 | SR/AW | `SubprocessExecutor.execute(plan, approved: bool)` does not verify the reviewed digest; snapshot is compared only to itself after `FrozenPlan.validate()`. Window for post-review mutation. | `executor.py:695`, `848-857`; `contracts.py:179-190`. | Executor takes an `ApprovedContract` and re-derives the digest immediately before each phase. |
| F-03 | CB | Contract records constants (`default_timeout_seconds: 600`, host CPU 120 s, Docker limits) rather than the limits the executor actually uses. A changed executor setting would not change the digest. | `contracts.py:119-129`. | Single `Limits` dataclass used by both. |
| F-04 | CB | A Docker run whose stderr matches `_DOCKER_STARTUP_ERROR_RE` is recorded as `INFRA_ERROR` **before** the exit code is considered, even for exit 0 or a legitimate test failure whose output mentions e.g. "Error response from daemon" or "executable file not found in $PATH". | `executor.py:64-71, 127, 945`. | Gate on Docker client exit codes 125–127 *and* the pattern. Test with a project test that prints those strings. (Confirmed by reading; not executed against Docker.) |
| F-05 | CB/MC | `IGNORED_DIRECTORY_NAMES` (`.git`, `build`, `dist`, `coverage`, `.tox`, …) is matched by name at every depth. A legitimate `src/pkg/build/` package directory is dropped from the snapshot and the fingerprint without notice; `.git` is dropped, so VCS-derived versions (setuptools-scm, hatch-vcs) cannot be built from the snapshot. | `discovery.py:20-38, 220`; `workspace.py:129-185`. | Ignore only at the root (or by explicit policy), record exclusions in the receipt, add VCS-metadata policy. This matters directly for Python build comparison. |
| F-06 | SR/MC | Environment equality is vacuous: both runs share one `launch_environment`. Interpreter/tool versions *inside* the environment (python, uv, build backend, resolved dependency versions) are not captured. Receipts also list the **names** of non-allowlisted host environment variables. | `experiment.py:188`, `executor.py:172-190, 570-585`. | Capture in-run tool versions (`python -VV`, `uv --version`, `pip freeze`/`uv pip list` after acquisition); stop listing host env names. |
| F-07 | CB (confirmed by running) | `render_workspace_banner` raises `UnboundLocalError: is_utf8` when the repository has none of `uv.lock`, `pyproject.toml`, `package-lock.json`: the `is_utf8 = …` line is indented under `if tools:`. | `terminal/session.py:~95-99`; reproduced with an empty temp directory and a version argument. | Dedent; add test for an empty repo in `shell`. |
| F-08 | CB (latent) | After `os.fdopen` has taken ownership, an exception in the `with` body closes the descriptor, then the `except BaseException` handler calls `os.close` again. In a multithreaded process the number can be reused. | `discovery.py:150-176`, `fingerprint.py:50-70`, `verification/workspace.py:76-95`, `verification/artifacts.py:140-152`. | Track ownership with a flag. Low severity. |
| F-09 | SR | Redaction misses `NPM_TOKEN=…`, `//registry/:_authToken=…`, `AWS_SECRET_ACCESS_KEY=…`, bare `token=…`, `Authorization: Basic …` (the `\b` anchors fail after `_`; `token` only appears in the quoted-JSON pattern). `_ABSOLUTE_PATH_RE` rewrites URLs (`https://registry.npmjs.org/x` → `https:/<ABSOLUTE_PATH>`). | `verification/redaction.py:14-32` (tested standalone). Docs already state redaction is heuristic (IT). | Key-suffix matching; URL-aware path rule; known-token list update. |
| F-10 | UH | `shutil.rmtree(self.path)` without `onerror`: read-only files (Windows) or root-owned files created by a root container on native Linux may raise, downgrading a good run (inside executor) or surfacing as exit 2 and losing the report (from `freeze_plan`). | `workspace.py:119`; Docker runs without `--user`. | Reproduce on native Linux Docker; add `onerror` chmod + run containers with `--user`. |
| F-11 | MC | Output capture keeps the **head** 64 KiB per stream; pytest's final summary and tracebacks are lost on long runs. | `executor.py` `_OutputCollector.value`. | Keep head + tail with an explicit elision marker. |
| F-12 | AW | `_phase_class` classifies commands by substring match on the `purpose` text; `has_tests` is true only if a root `tests/` path exists, so `test/` or in-package tests yield `PREPARED` with a limitation rather than a verification. | `executor.py:473-478`; `planner.py:497-499`. | Carry an explicit `VerificationClass` on `PlannedCommand`; derive test presence from pytest/unittest configuration. |
| F-13 | UX | `experiment` accepts zero `--artifact` and runs both executions before ending `INCOMPLETE (artifact_evidence_missing)`; only the guided path rejects up front. | `cli.py` argument parsing (~213, 1102-1112); `experiment.py:195-198`; `terminal/session.py:215-216`. | Reject in planning, or default to build-profile artifacts (M1). |
| F-14 | SR | Receipt integrity is an unsigned self-hash; `integrity.verified` is hardcoded `True` at build time; anyone who edits a receipt can recompute the hash. This is *documented* (IT) but the field name invites over-trust. Validator does not cross-check `details.outcome` vs runs, `evidence[].command` vs `run.commands`, or contract backend/image vs experiment. | `receipts/builder.py:228,246-263`; `receipts/invariants.py`. | Rename to `self_consistent`; add the cross-checks; design signature/attestation as optional (M4). |
| F-15 | AW | `application/` and `terminal/` import from `cli.py`, which still holds ~600 lines of orchestration (`verify_repository`, `experiment_repository`); the `plan` body is duplicated in `cli.main` and `launch_session`. | Static trace of imports and `cli.py`. | Move orchestration into `application/` (§12). |
| F-16 | UX | Full reports sort findings by `(check_id, path, fingerprint)`; severity ordering exists only in the compact summary (`terminal/render.py:impact_findings`). `doctor` always exits 0. | `reporting/__init__.py`, `terminal/render.py`. | One shared ordering for humans; keep stable order for JSON. |
| F-17 | IT/EL | Host backend: no filesystem or network isolation; `network_required` is not enforced; resource limits are unavailable on Windows. Docker: no `--user`, no `--read-only`; trusts daemon/kernel/image. | `executor.py` `_docker_argv`; `terminal/render.py:238-242`. | Document; add `--user` and read-only rootfs where profiles allow (M4). |
| F-18 | UH | `docker_identity.inspect_image` runs with the full inherited environment and `shutil.which("docker")`, whereas execution uses a sanitized environment that may drop `DOCKER_HOST`/`DOCKER_CONFIG`; the two could address different daemons. | `docker_identity.py:22-35` vs `executor.py` env allowlist. | Use the same environment for inspect and run; assert same daemon. |
| F-19 | UH | Docker mount built as `type=bind,src={workspace},…`; a temp path containing a comma would break it. | `executor.py` `_docker_argv`. | Use `--volume` or reject such paths. |
| F-20 | CB (packaging) | `requires-python = ">=3.12,<3.13"` rules out the Python versions most users have; the CI matrix covers OS but only 3.12. | `pyproject.toml:10`; `.github/workflows/ci.yml`. | Test 3.12/3.13 before widening. |
| F-21 | AW | CI pins actions by major tag, not commit SHA. | `.github/workflows/ci.yml`. | Pin by SHA (M4). |
| F-22 | CB (test) | One full-suite run failed `test_approval_and_host_policy_gate_execution`; later runs passed. | Subagent run, see §2.2. | Capture failure output with `-p no:randomly -x --tb=long` in a loop; likely shared-state/ordering. |

### 3.3 What is sound and should be protected

- Scan never executes target code; no `shell=True` anywhere (`Popen(shell=False)`, argv arrays).
- `--pull=never`, `--cap-drop=ALL`, `no-new-privileges`, resource caps, verification phase on `--network none`.
- Artifact manifests fail closed (missing, empty, unreadable, symlink, junction → cannot match).
- Archive inspection bounded (8 MiB input, 16 MiB expansion, 1,000 entries, 5 s, compression-ratio limit, no extraction).
- Receipt v2 strict loader (unknown fields, duplicate keys, NaN rejected, 16 MiB cap) plus semantic invariants.
- Zero runtime dependencies in the base install; Rich/prompt_toolkit are an optional extra.

---

## 4. Product thesis, users, use cases, non-goals

### 4.1 The distinctions that decide the scope

| Concept | Meaning | ReproCheck position |
|---|---|---|
| Test reproducibility | Same tests give same pass/fail. | **Supporting signal** (flaky vs stable), not the headline. |
| Build reproducibility | Same source + declared inputs → bit-identical artifacts. | **Core promise**, for selected Python artifacts. |
| Environment reproducibility | Same toolchain/dependencies can be recreated. | **Recorded and compared**, not guaranteed (lockfiles do not make build backends deterministic; uv's docs describe hash-checking of build requirements but do not claim byte-identical outputs). |
| Artifact equivalence | Two artifacts are the same (bytes) or equivalent (semantics). | **Core.** Bytes authoritative; semantic comparison reported *separately*, never labelled "reproducible". |
| Determinism / nondeterminism | A process's output varies with identical inputs. | Observed only for exercised runs; two matching runs never prove determinism. |
| Hermeticity | Build isolated from host (Bazel definition). | **Non-goal to claim.** Docker ≠ hermetic; say "isolated workspace + recorded image". |
| Provenance / authenticity | Who built what, from what (SLSA). | **Out of scope for v1.** Receipts are *self-consistent*, not authenticated. |
| Repeated successful execution | The command passes N times. | A *precondition*, never a conclusion. |

### 4.2 Product thesis

> **ReproCheck tells a Python maintainer whether their package build produces the same artifacts twice from the same source — and when it doesn't, shows which file and which field changed and what to try next — leaving behind evidence another person can validate.**

Every claim carries its scope: "*Selected artifacts matched in 2 independent runs under the recorded image and inputs.*"

### 4.3 Questions the brief asked

1. **Problems not solved by tests/CI/package managers:** "tests are green but the wheel changes between builds" (zip entry timestamps from `bdist_wheel`/backends, unordered file lists, embedded build paths, generated files with timestamps). CI shows one build; package managers don't compare builds. Real example class: setuptools builds without `SOURCE_DATE_EPOCH` can produce byte-different wheels because `*.dist-info` entries carry build wall-clock timestamps (reported in the Python-SIP/runspecimen community PRs found in research; treat as anecdotal, to be re-verified with the acceptance fixtures). Hatchling documents reproducible-by-default output honouring `SOURCE_DATE_EPOCH`; Flit documents the same variable.
2. **Who:** Python maintainers publishing to PyPI; teams that re-build releases in CI; distro/downstream packagers asking "can I rebuild your sdist?"
3. **Trigger:** before tagging a release; when a downstream rebuild hash differs; when adding a build step/codegen; when CI "reproducibility" jobs fail.
4. **Useful decision outcomes:** "safe to release", "set SOURCE_DATE_EPOCH / fix file ordering in X", "drift is in generated file Y", "environment problem, not code".
5. **Smallest unmistakable-value workflow:** `reprocheck experiment --mode build` on a pure-Python project showing *"tests passed, wheel differs: `pkg-1.0.dist-info/RECORD` timestamp"* with a copyable next action.
6. **Long-term recurring workflow:** a CI step that runs the same experiment per release/PR and compares receipts to a baseline (`receipt compare`), failing on new drift.
7. **Noise to cut from the first-class story:** the 0–100 static "readiness" score as a headline, Node as flagship, the repair/assistant ideas, the 13-check lint-style output as default, full-screen/TUI ambitions.
8. **Do not attempt:** proving reproducibility; hermetic builds; vulnerability/SBOM scanning; signing/SLSA attestation (consume, don't produce, at first); distro rebuild infrastructure (rebuilderd's job); general multi-language support.

### 4.4 Audience prioritisation

| Group | Priority | Reason |
|---|---|---|
| Python library/package maintainers | **1 (launch)** | Own build config; wheel/sdist artifacts well-defined; fixable causes. |
| Open-source contributors verifying a PR | 2 | Same workflow, lower stakes; needs speed and a clear verdict. |
| CI/release engineering | 2 | Needs stable exit codes, policy, JSON/Markdown. |
| Flaky-test / environment-dependent investigators | 3 | Different problem (test flake); reprotest-like variation matrix is better served by existing tools in v1. |
| Backend/application developers | 3 | Artifacts less well-defined (containers, deploy bundles). |
| Reproducible-builds / supply-chain teams | 3 (consumers) | They already have reprotest, diffoscope, rebuilderd, SLSA; ReproCheck must interoperate, not compete. |

---

## 5. Competitive landscape (sources in §21)

**Direct tools — verified 2026-10-26**

- **`reprotest`** (man page documents 0.7.33 in Debian testing). Builds the same source twice in different environments and compares artifacts. Default variations `+all`: environment, build_path, kernel, aslr, num_cpus, time, user_group, fileordering, domain_host, home, locales, exec_path, timezone, umask. Virtual servers: chroot, lxc, lxd, null (default; builds in /tmp), qemu, schroot, ssh. Uses diffoscope, falls back to `diff`; by default ignores directory metadata. Documented limits: some variations need sudo or the `fuse` group; the `time` variation (faketime) can hang or produce false differences; RPM only supports the null server; kernel variation does not work for RPM.
- **`diffoscope`** (v335, published 2026-10-23, GPL-3+, developed under Reproducible Builds on Salsa). Recursively unpacks archives (ZIP, tar, RPM, ISO …), converts binary formats (ELF, PE, PDF, SQLite, Python `.pyc`, Java classes …) into readable form; text and HTML output; fuzzy matching for renamed files; hexdump fallback.
- **`rebuilderd`** (kpcyrd). Daemon + workers monitoring *distribution package repositories* and checking whether binaries reproduce; supports Arch (archlinux-repro), Debian (debrebuild), experimental Tails/Fedora, Alpine planned; optional diffoscope reports. Different problem (post-publication distro verification); it did not show a release date in the fetched page, so maintenance cadence is **unknown** to this review.
- **Reproducible Builds project** documentation: definitions, `SOURCE_DATE_EPOCH`, timestamps, stable ordering; the reference vocabulary ReproCheck should use.

**Python ecosystem**

| Tool | Responsibility | Relevance |
|---|---|---|
| `uv` (`uv build`, `uv sync --locked`) | Env + dependency + build frontend; backend decides content; build-constraint hash pinning | Primary executor for the uv profile; does not compare builds. |
| PyPA `build` | Isolated PEP 517 frontend; builds sdist then wheel from it by default; `--installer uv` | Executor for pip/non-uv projects. |
| `pip` | Installer; builds from sdists | Used for acquisition; `-e` host installs are intrusive. |
| Hatch / hatchling | Env manager + backend; reproducible by default, honours `SOURCE_DATE_EPOCH` | Reference "good" backend; fixture. |
| setuptools | Backend; docs page reviewed has no reproducibility guidance; anecdotal reports of timestamp drift without `SOURCE_DATE_EPOCH` | Reference "drifting" backend; fixture. |
| Flit | Backend; documents reproducible builds via `SOURCE_DATE_EPOCH` (search result, not fetched in full) | Fixture. |
| tox / nox | Test-matrix orchestration (tox: INI/TOML; nox: `noxfile.py`) | Complementary; ReproCheck may *detect* but should not drive them in v1. |
| pytest / unittest | Test runners | Verification signal. |
| PEP 427 | Wheel spec: RECORD hashes, dist-info placement; says nothing about timestamps/reproducibility | Informs wheel-aware diagnosis. |

**Hermetic / infrastructure:** Bazel (hermeticity = isolation from host; named non-hermetic sources: system binaries, absolute paths, timestamps/build IDs, writing to the source tree), Nix (page makes repeatability claims but no bit-for-bit guarantee), Dagger (DAG of sandboxed functions, local or remote engine — plausible future *backend*, not a competitor). Use these when the project can adopt a new build architecture; ReproCheck serves projects that cannot.

**Interactive CLI references (design inspiration, not competitors):** Claude Code (composer, slash commands, history, permission prompts, Ctrl+C semantics), GitHub CLI (primer: symbols ✓ ✗ !, colour "enhances meaning, not communicates it", scriptability rules), uv, ripgrep (exit-code contract), clig.dev (stdout/stderr, `--json`, `NO_COLOR`, `--no-input`, dry-run, Ctrl-C), Rich, prompt_toolkit. **OpenSRE** (Tracer-Cloud) is a Python AI-SRE framework with an interactive REPL and a headless mode; useful only as an example of dual-mode design — it is not a reproducibility tool.

### 5.1 Capability matrix

Legend: ● documented · ◐ partial/limited · ○ not offered · ? unknown from sources reviewed.

| | ReproCheck (working tree) | reprotest | diffoscope | rebuilderd | Python build/test tools | Hermetic systems (Bazel/Nix/Dagger) | CI platforms |
|---|---|---|---|---|---|---|---|
| Purpose | Local experiment + evidence | Detect build nondeterminism by varying env | Explain differences | Verify distro packages continuously | Build/test/env management | Make builds hermetic/cached | Run automation |
| Main users | Python maintainers | Debian/RPM packagers | Anyone comparing artifacts | Distro verifiers | Python devs | Large-scale build owners | All |
| Inputs / model | Repo → frozen snapshot → 2 runs | Source + build cmd | Files/dirs/archives | Distro packages | Project dirs | Declared build graph | Workflows |
| Repeated runs | ● (exactly 2) | ● (control + varied) | ○ | ● (rebuilds) | ○ | ◐ (cache) | ◐ (matrix) |
| Environment variation | ○ (same image) | ● 14 variations | ○ | ? | ○ | ◐ (hermeticity instead) | ◐ |
| Artifact comparison depth | ◐ bytes, text/JSON, ZIP/TAR entry list | ◐ via diffoscope | ● deep | ◐ via diffoscope | ○ | ◐ hash | ○ |
| Explains differences | ◐ bounded | ◐ | ● | ◐ | ○ | ○ | ○ |
| Evidence/receipts | ◐ unsigned v2 receipt | ◐ hashes/`--store-dir` | ○ | ● tracked results | ○ | ◐ (Dagger tracing) | ◐ logs/artifacts |
| Interactive UX | ◐ optional shell | ○ | ◐ HTML | web frontend | ◐ | ◐ | ● web |
| CI integration | ◐ JSON/MD, exit codes | ● CLI | ● CLI | n/a | ● | ● | ● |
| Key limitations | Python/uv/npm root only; no build profile; Docker not hermetic | Needs sudo/fuse for some variations; faketime issues; Debian-centred | Not an experiment runner | Distro scope | Not comparators | Requires migration | Not reproducibility-aware |
| Recommendation | Differentiate on workflow | **Coexist**; later optionally drive | **Integrate** (optional deep diff) | Coexist | **Orchestrate** (uv/build) | Coexist; future backend | Export to |

No numeric score is given: no defensible evaluation methodology exists in this review.

### 5.2 Overlap and integrate-vs-reimplement decisions

| Capability | Overlap today | Decision |
|---|---|---|
| Environment variation matrix | Entirely reprotest's | **Do not reimplement.** Document `reprotest` coexistence; consider an adapter after v1. |
| Deep binary diagnosis | diffoscope | **Integrate** (already optional); keep first-party layers for common, bounded, *safe* explanations. |
| Wheel/sdist semantic explanation | Partial in diffoscope (zip entries) | **Build first-party**: RECORD/METADATA/mtime/order/permission rules are the flagship value and give actionable advice. |
| Build execution | uv, build | **Wrap** (never reimplement). |
| Hermetic execution | Bazel/Nix/Dagger | **Do not claim.** Backend protocol keeps a door open. |
| Provenance | SLSA/in-toto | **Consume later**; do not invent a format. |

### 5.3 The honest differentiator

Not "first to run twice". The defensible bundle is: *reviewed, digest-bound plan → frozen snapshot → independent workspaces → honest status axes → Python-package-aware diagnosis → validated receipt → comparable recheck*. Each piece exists elsewhere in isolation; the claim to substantiate is **time-to-explanation for a Python maintainer**, to be measured in §18 (pilots) rather than asserted.

---

## 6. Direct versus adjacent competitors

| Class | Tools | Why in this class | Stance |
|---|---|---|---|
| **Direct** (repeat a build, compare outputs) | `reprotest`, `rebuilderd` (distro scale) | They answer "does this rebuild identically?" | Coexist and learn; do not claim superiority. reprotest is stronger on environment variation; ReproCheck is narrower, Python-specific and receipt-centred. |
| **Direct (diagnosis only)** | `diffoscope` | Explains differences; does not run experiments | Integrate. |
| **Adjacent: build/test tooling** | `uv`, `build`, `pip`, Hatch, tox, nox, pytest | Produce artifacts or run tests; no comparison | Wrap/orchestrate. |
| **Adjacent: hermetic/infra** | Bazel, Nix, Dagger, Docker | Prevent drift by construction | Recommend them for teams ready to migrate; possible future backends. |
| **Adjacent: CI** | GitHub Actions etc. | Can run twice with effort | Export to; ship an example workflow. |
| **Adjacent: provenance** | SLSA/in-toto | Attest who built what | Consume later; the SLSA v1 provenance spec removed its `reproducible` field in favour of builder identity, which illustrates that "reproducible" and "attested" are separate facts. |
| **UX inspiration only** | Claude Code, GitHub CLI, uv, ripgrep, OpenSRE, Rich, prompt_toolkit | Interaction patterns | Borrow patterns, not appearance. |

---

## 7. Python ecosystem analysis

- **Wheels:** ZIP archives; every entry has a timestamp (minimum representable 1980-01-01), order, permissions, compression; `RECORD` lists sha256 hashes of all files except itself. Backends differ: hatchling documents `SOURCE_DATE_EPOCH` use by default; flit documents honouring it; setuptools-based builds have community reports of differing `dist-info` entry timestamps when it is unset. *To verify with fixtures, not assume.*
- **sdists:** tar.gz; member ordering, mtimes, uid/gid, gzip header timestamp. Backend-dependent.
- **Build requirements:** unpinned `build-system.requires` resolve at build time, so a *lockfile for runtime deps does not make builds deterministic*; uv offers `--build-constraint` with hashes (documented as experimental for hash-checking).
- **Native extensions:** platform/compiler/path-dependent; expect drift; label *Partial* at best, and gate on the image.
- **Generated files / codegen / VCS versions:** need `.git` in the snapshot (F-05) or explicit version overrides.
- **Flagship decision:** **Yes — Python package build reproducibility is the flagship.** Reasons: artifacts are well-defined and small; causes are common and fixable (timestamps, ordering, versions, absolute paths); Python tooling is standardised (PEP 517/518/427) so one profile covers many backends; competitors' coverage of "explain it in Python terms" is thin (diffoscope is generic). *Counter-risk:* maintainers using hatchling already get reproducibility "for free" — the value then is **verification and regression detection**, which is the CI use case, so both sides of the audience are served.
- **Lockfiles:** `uv.lock` pins runtime/dev dependencies; says nothing about build backends or build-time network resolution. ReproCheck must record resolved build requirements (e.g. `uv build -v`/`pip freeze` of the isolated env) and flag unpinned `requires`.
- **Wrap vs reimplement:** `uv build` / `python -m build` are *called* with a recorded argv; ReproCheck never emulates PEP 517.

---

## 8. Python-only versus multi-language

| Criterion | A. General analyzer | **B. Python-first engine** | C. Multi-language platform |
|---|---|---|---|
| Depth of useful functionality | Shallow everywhere | Deep for one domain | Deep nowhere initially |
| Demand / audience | Diffuse | Clear (PyPI maintainers) | Large but unfocused |
| Implementation burden | Low | Medium | Very high (per-ecosystem adapters) |
| Safety/correctness risk | Low (static) | Medium | High (arbitrary build scripts) |
| Platform test burden | Low | Medium (OS × Python × Docker) | Very high |
| Differentiation | Weak (linters, Scorecard) | Strong (wheel/sdist diagnosis) | Competes with Bazel/Nix |
| Explanations (not just detection) | No | **Yes** | Only where adapters exist |
| Long-term maintenance | Heuristics rot | Contained | Linear in ecosystems |

**Recommendation: B.** Avoiding "thin wrapper" status: own (1) the frozen snapshot and exclusion policy, (2) the digest-bound approval contract, (3) the status-axis model, (4) wheel/sdist-aware comparison and advice, (5) in-environment tool/dependency capture, (6) receipts and recheck. If `uv`, `pytest`, or `build` changed tomorrow, these remain ReproCheck's.

**Expansion trigger (evidence-based):** add an ecosystem only when (a) ≥10 real-project pilots on the Python flow produce a clear verdict in ≥80 % of supported cases with correct failure-vs-drift classification, (b) ≥3 independent users ask for the same second ecosystem with a concrete project, and (c) that ecosystem has a standard artifact format and a documented determinism knob (e.g. npm tarball, Cargo `--locked`, Go `-trimpath`). Node stays *experimental* until it has the same acceptance suite.

### 8.1 Detecting ambiguity without running project scripts

Allowed inputs (data only): `pyproject.toml` (`[build-system]`, `[project]`, `[tool.*]`), `uv.lock`, `requirements*.txt`, `setup.cfg`, presence of `setup.py` (flag as *executes arbitrary code at build — detected, not introspected*), `tox.ini`/`noxfile.py` (detected; contents not executed), `pytest.ini`/`[tool.pytest]`. Never import or run `setup.py`, `conftest.py`, `noxfile.py`, or build backends during scan. Ambiguity cases produce a labelled state (see §17) and a plan that requires explicit user choice rather than a guess: multiple build backends, `setup.py`-only, dynamic version, nested package roots, missing test config.

---

## 9. User journeys

Commands below mix **existing** commands and **proposed** ones; proposed items are marked ⊕.

| # | Journey | Commands | Reads / plans / executes | Approval | Receipt | Exit |
|---|---|---|---|---|---|---|
| 1 | First run | `reprocheck` | Reads cwd markers only | none | none | 0 |
| 2 | Unfamiliar repo | `reprocheck scan PATH` | Static read; no project code | none | none | 0 / 1 per policy |
| 3 | Safe scan | same | `os.scandir` + data parsing | none | none | – |
| 4 | Plan | `reprocheck plan PATH --mode experiment` (⊕ `--mode build`) | Freezes snapshot, computes digest | none | optional plan JSON | 0 |
| 5 | Approve | `experiment … --approve-plan DIGEST` or interactive `[y/N]` | Executes only the matching contract | **here** | written | per outcome |
| 6 | Both pass, match | – | 2 runs | – | `reproducible` | 0 |
| 7 | Both pass, differ | – | 2 runs | – | `drift_detected` | 5 (detailed) |
| 8 | One fails | – | – | – | `pass_fail_disagreement` | 4/5 per policy |
| 9 | Install fails / unsupported | – | acquisition fails or profile missing | – | `blocked` | 7 |
| 10 | Interrupt / timeout | Ctrl+C / limit | partial evidence preserved | – | incomplete | 130 / 8 |
| 11 | Understand diff | `reprocheck diff RECEIPT` (⊕ `--wheel` semantics) | read retained evidence | none | – | 1 while different |
| 12 | Fix and recheck | edit source → `plan` → `experiment` → `receipt compare A B` | new snapshot | **new digest** | new | 0 if now matches |
| 13 | Validate/compare | `receipt validate F --repository PATH`; `receipt compare A B` | read only | none | – | 0/1/2 |
| 14 | CI | `reprocheck experiment … --format json --detailed-exit-codes --approve-plan "$DIGEST"` ⊕ policy file | non-interactive, no prompts | digest pinned in repo | artifact upload | stable codes |
| 15 | Interactive | `reprocheck shell` | same services | prompts | – | session exit |

Recovery steps are in the mockups (§11). Key rules: no command prompts when stdin/stdout is not a TTY; `--approve` authorises one invocation and binds nothing; `--approve-plan` binds a reviewed digest.

---

## 10. CLI command hierarchy

### 10.1 Current (verified from `--help` and `cli.py`)

`scan`, `plan`, `verify`, `experiment`, `run`, `shell`, `diff`, `receipt validate|compare`, `doctor`. Global flags: `--version --plain --color --verbose --no-interactive` (not on `receipt`, `diff`, `doctor`).

### 10.2 Proposed (smallest coherent surface)

```text
reprocheck                       first-run / TTY: workspace banner; non-TTY: concise usage (exit 0)
reprocheck scan [PATH]           read-only assessment                      (existing)
reprocheck plan [PATH]           frozen, digest-bound plan; never executes (existing; ⊕ --mode build)
reprocheck verify [PATH]         one run: prepare + tests                  (existing)
reprocheck experiment [PATH]     two independent runs + comparison         (existing; ⊕ --mode build|test)
reprocheck diff RECEIPT|A B      explain differences; --deep → diffoscope (existing; ⊕ wheel/sdist layer)
reprocheck receipt validate|compare                                          (existing; ⊕ --policy)
reprocheck doctor                backend/tool probes; non-zero when a required tool is missing (⊕ change)
reprocheck shell [PATH]          optional interactive session over the same services (existing)
```

- **`build-compare` is not added as a command.** It is `experiment --mode build` (same contract, same receipts, same exit codes); a second verb would fork documentation and tests.
- **`run`** (guided plan+approve+execute) is kept as an alias of the interactive flow and documented as such; it is not a separate engine.
- **Migration policy:** additive flags only until 1.0; renamed/removed commands keep a working alias for at least two minor releases and print a one-line deprecation to **stderr**; exit-code changes are announced one minor release ahead and gated by `--exit-code-mode legacy|stable` (default `legacy` for 0.2, `stable` for 0.3).
- **Output contract:** stdout = requested result; stderr = progress/diagnostics; `--format json` yields exactly one document; ⊕ `--events jsonl` for streaming; no prompts without a TTY (`--no-input` implied).

### 10.3 Proposed root help (simulated)

```text
reprocheck 0.2 — run a Python build twice and explain any difference

Usage: reprocheck <command> [options]

Start here
  scan PATH         Read-only check of what can be verified (runs no project code)
  plan PATH         Show the exact experiment and its digest (runs nothing)
  experiment PATH   Build twice in independent workspaces and compare outputs

Investigate
  diff RECEIPT      Show what changed between the two runs
  receipt           validate | compare saved evidence

Other
  verify  shell  doctor

Examples
  reprocheck scan .
  reprocheck plan . --mode build --artifact dist
  reprocheck experiment . --mode build --approve-plan <digest>

Run 'reprocheck <command> --help' for options.   Docs: docs/command-reference.md
```

---

## 11. Terminal mockups (SIMULATED — proposed, not current output)

Design rules: status is always a **word + symbol** (`✓ ✗ ! ·` with ASCII fallback `[ok] [FAIL] [warn] [-]`); colour only reinforces (green evidence, amber difference, red failure, dim secondary); first screen ≤ 12 lines at 80×24; the verdict line is the first line a user reads after the header; every negative result ends with exactly one `Next:` line; stdout/stderr split as in §10.2. Rich is *not* required for any screen below except live progress.

### 11.1 Welcome / first action (TTY)

```text
 ◈ reprocheck 0.2                                  ~/projects/acme-lib
   Python · uv · hatchling                         Docker available

 Build twice. Compare. Explain any difference.

 › scan                  read-only check, runs no project code
   plan --mode build     review the exact experiment

 Tab complete   ? help   Ctrl+C cancel
```

Plain / non-TTY (`reprocheck | cat`, exit 0):

```text
reprocheck 0.2 - build twice, compare, explain differences
Usage: reprocheck <scan|plan|experiment|diff|receipt|verify|doctor> [PATH]
Try:   reprocheck scan .
```

### 11.2 Read-only scan summary

```text
 Scan  acme-lib  ·  14 checks  ·  1.3 s  ·  no project code executed

 ✓ Can build   python-uv · hatchling · uv.lock present
 ! 1 warning   RC-PATH-001  docs/dev.md:42  machine-specific path
 · 2 not verified until executed: lock consistency, test pass

 Next: reprocheck plan . --mode build          Details: --verbose
```

Narrow (40 col) and monochrome:

```text
Scan acme-lib  14 checks  1.3s
[ok]   Can build: uv, hatchling
[warn] RC-PATH-001 docs/dev.md:42
[-]    2 not verified yet
Next: reprocheck plan . --mode build
```

### 11.3 Plan preview with explicit approval

```text
 Plan  build experiment · 2 independent runs               digest 7f3a9c…e1
 Nothing has been executed.

 Source     frozen snapshot  214 files  (excluded: .reprocheck/ ; .git/ — see note)
 Backend    docker  image sha256:4be1…  (installed, --pull=never)
 Prepare    uv sync --locked                       network ON
 Build      uv build --out-dir dist                network off
 Compare    dist/*.whl  dist/*.tar.gz              exact bytes
 Limits     1 CPU · 512 MiB · 600 s per command

 Note  .git excluded: a version derived from VCS cannot be built from this snapshot.
 Approve:  reprocheck experiment . --mode build --approve-plan 7f3a9c…e1
 or approve this exact plan now [y/N]
```

### 11.4 Successful independent runs, artifacts match

```text
 ✓ MATCH   Selected artifacts were identical in 2 independent runs

 Run A  ✓ prepared  ✓ built  ✓ tests passed   2 artifacts
 Run B  ✓ prepared  ✓ built  ✓ tests passed   2 artifacts

 dist/acme_lib-1.4.0-py3-none-any.whl   sha256 91c2…  = 91c2…
 dist/acme_lib-1.4.0.tar.gz             sha256 5d0a…  = 5d0a…

 Scope  same snapshot, same image (sha256:4be1…), tool versions recorded.
        This does not prove reproducibility in other environments.
 Receipt  .reprocheck/receipts/2026-10-26T14-02.json   (validate: receipt validate)
```
Exit 0.

### 11.5 Artifact drift despite two passing runs (the signature screen)

```text
 ≠ DRIFT   Both runs passed. 1 of 2 selected artifacts differs.

 Run A  ✓ built  ✓ tests passed          Run B  ✓ built  ✓ tests passed

 dist/acme_lib-1.4.0-py3-none-any.whl      DIFFERENT
   entry acme_lib-1.4.0.dist-info/RECORD   same size, different mtime
   zip timestamp  A 2026-10-26 14:02:11   B 2026-10-26 14:02:29
   0 of 14 entries differ in content; 14 of 14 differ in timestamp
 dist/acme_lib-1.4.0.tar.gz                identical

 Likely cause (probable, not proven): entry timestamps follow the build clock.
 Try:   declare SOURCE_DATE_EPOCH in the plan (reviewed variation), then rerun
 Then:  reprocheck receipt compare before.json after.json
 Detail: reprocheck diff .reprocheck/receipts/…json
```
Exit 5 (stable/detailed) / 1 (legacy). Observed facts (timestamps) are separated from the probable cause.

### 11.6 Build mismatch, informative diff summary

```text
 diff  wheel A ↔ B      entries 14 · identical 13 · changed 1 · added 0 · removed 0
   acme_lib/_version.py        content differs (sha256 3be1… vs c07a…)
   - __version__ = "1.4.0+g3fa91c2.d20261026"
   + __version__ = "1.4.0+g3fa91c2.d20261027"
   metadata: file mode A 0644  B 0664
 Observed: 1 entry content differs, 1 metadata field differs.
 Not established: why the generated file differs. Deeper binary view: diff --deep (needs diffoscope).
```

### 11.7 Failed verification

```text
 ✗ FAILED  Run A: tests failed (exit 1)   Run B: tests failed (exit 1)
   Artifacts not compared: verification did not pass.

 tests/test_io.py::test_roundtrip  AssertionError …           (tail of pytest output)
 2 failed, 118 passed

 Next: fix the failing tests, then rerun   reprocheck experiment . --mode build
 Evidence  .reprocheck/receipts/…json (verification: verified_fail, comparison: not_applicable)
```
Exit 4. A test failure is never reported as a ReproCheck error.

### 11.8 Unsupported or incomplete execution

```text
 ⊘ BLOCKED  Dependency preparation failed — nothing was verified

 Run A  ✗ prepare: uv sync --locked  exit 2  "lockfile out of date"
 Run B  not started

 This is a project problem, not a reproducibility result.
 Next: uv lock && git diff uv.lock, then rerun.
```
```text
 ⊘ NOT SUPPORTED  setup.py-only project; 3 package roots (packages/*)
   Detected but not executable. Run one root at a time:  reprocheck plan packages/core
```
Exit 7. Interrupted: `◌ INTERRUPTED  Run B cancelled after 00:18 — partial evidence saved`, exit 130; timed out: exit 8; awaiting approval: exit 9.

### 11.9 Receipt validation and comparison

```text
 Receipt  before.json                       schema v2
 ✓ integrity     self-consistent (SHA-256)   not signed · authorship not established
 ✓ invariants    26 checks
 ✓ source        matches ./ (214 files)

 Compare  before.json → after.json
   input changed      plan  (SOURCE_DATE_EPOCH added)
   outcome            drift_detected → reproducible
   Comparable: yes. Causation is not established by this comparison.
```
Exit 0 (valid) / 1 (invalid or differs) / 2 (unreadable).

### 11.10 Detailed diagnostic mode (`--verbose`)

```text
 Contract  digest 7f3a…  source 214 files/0 symlinks  modes digest c9…
 Commands  [acq] uv sync --locked   cwd /workspace   env: 7 vars (names hidden)
           [ver] uv build --out-dir dist
 Phases    A: prepare 14.2 s · build 3.1 s · tests 8.7 s     B: …
 Evidence  tool versions: python 3.12.12 · uv 0.9.30 · hatchling 1.27 (captured in-run)
 Limits    output kept: 64 KiB head + 64 KiB tail; redaction is heuristic
```

### 11.11 Rendering dependency strategy

| Option | Pros | Cons | Use |
|---|---|---|---|
| stdlib only (current `terminal/style.py`) | zero deps, deterministic, easy behavioural tests | hand-maintained wrapping | **All non-interactive output** |
| Rich | width-aware tables, colour degradation; docs state macOS/Linux/Windows incl. legacy cmd.exe | extra dependency; competing cursor control | Optional: live progress only |
| prompt_toolkit | completion, history, key bindings (Emacs/Vi), Windows, depends only on Pygments + wcwidth | needs a TTY; larger surface | Optional: `shell` |
| Textual / full-screen TUI | rich widgets | changes scrollback/copy; large maintenance | **No**; revisit only on measured need |

Keep `dependencies = []` and the `[terminal]` extra.

---

## 12. Application architecture

### 12.1 Current call flow (as traced)

```mermaid
flowchart TD
  CLI[cli.main / argparse] -->|scan| SCAN[application.scan.scan_repository]
  CLI -->|verify / experiment| VR[cli.verify_repository + experiment_repository ~600 lines]
  SESSION[terminal.session] -->|imports| CLI
  APP[application.*] -->|imports| CLI
  VR --> FREEZE[contracts.freeze_plan + execution_contract]
  FREEZE --> PLAN[verification.planner.plan_verification]
  VR --> EXEC[executor.SubprocessExecutor.execute]
  VR --> EXP[experiment.run_experiment]
  EXP --> EXEC
  EXP --> ART[artifacts.collect_artifacts]
  VR --> REC[receipts.builder -> io -> validator]
  VR --> OUT[outcomes.exit_code + terminal render]
```

The cycle `application/terminal → cli → terminal` is the principal structural weakness (F-15).

### 12.2 Proposed components

```mermaid
flowchart LR
  subgraph Front[Front ends]
    CLIP[cli: argparse + compat adapter]
    SH[terminal.session]
    CIF[ci: policy + formats]
  end
  subgraph App[application: use cases]
    UC[scan / plan / run_experiment / investigate / receipts]
    EV[events + CancelToken]
  end
  subgraph Dom[Domain]
    SNAP[snapshot + SourcePolicy]
    CON[ApprovedContract + Limits]
    PROF[profiles: python_uv, python_pip, python_build]
    BE[backends: host, docker]
    CMP[comparison layers]
    OUTC[outcomes: status axes]
    RCP[receipts v2]
  end
  subgraph Pres[Presentation]
    TXT[text / plain]
    JS[json / jsonl]
    MD[markdown]
    RICH[rich progress, optional]
  end
  Front --> App --> Dom
  App --> Pres
```

Rule: front ends depend on `application`; `application` depends on the domain; nothing imports `cli`. `cli.py` shrinks to parsing, dispatch and exit mapping.

### 12.3 Module responsibility map

| Module | Action | Why |
|---|---|---|
| `discovery.py`, `fingerprint.py` | **Refactor** | Ignore policy → versioned `SourcePolicy`, root-only defaults, recorded exclusions (F-05). |
| `command_parser.py`, `command_analysis.py`, `checks/modules/commands.py` | **Merge gradually** | Overlapping command interpretation; one observation model. Not a rewrite. |
| `verification/planner.py` | **Refactor** → `profiles/` | Add `python_build` profile; explicit `VerificationClass` per command (F-12). |
| `verification/executor.py` (1163 lines) | **Split** | Process runner / Docker backend / host backend / result assembly; accept `ApprovedContract` (F-02). |
| `verification/experiment.py` | **Keep** | Add build mode and in-run tool capture. |
| `artifacts.py`, `comparisons.py`, `archives.py`, `investigation.py` | **Keep + extend** | Add wheel/sdist semantic layer. |
| `receipts/*` | **Keep** | Add cross-checks; rename `integrity.verified` (F-14). |
| `application/*` | **Extend** | Receives `verify_repository`, `experiment_repository`, `plan`. |
| `cli.py` | **Reduce** | Parser, dispatch, exit mapping only. |
| `terminal/*` | **Keep** | Fix F-07; consume typed events. |
| `scoring.py` | **Demote** | "Static readiness" detail, not the headline. |
| Full rewrite | **Not recommended** | 312 tests and sound primitives; incremental refactoring is demonstrably workable. |

### 12.4 Data flow

`discover` (static) → `fingerprint` → `freeze_plan` (snapshot + `SourcePolicy`) → `plan` (profile → argv list) → `execution_contract` + digest → approval (digest or interactive) → `ApprovedContract` → per run: `materialize_workspace` → acquire → build/verify → `collect_artifacts` → compare (layers) → classify → `build_receipt` → validate → render.

### 12.5 State transitions

```mermaid
stateDiagram-v2
  [*] --> Previewed: plan
  Previewed --> Approved: digest matches
  Previewed --> Previewed: source or settings changed (stale, re-plan)
  Approved --> Running
  Running --> Completed
  Running --> Interrupted
  Running --> TimedOut
  Completed --> Recorded: receipt written
  Interrupted --> Recorded
  TimedOut --> Recorded
  Recorded --> [*]
```

Orthogonal facts recorded per run/pair rather than one status: **run verification** {verified_pass, verified_fail, prepared_only, blocked}; **evidence** {complete, incomplete(reason)}; **pair comparison** {matched, drift_detected, not_comparable, not_applicable}; **receipt integrity** {self_consistent, invalid}; **authenticity** {none}.

### 12.6 Trust boundaries

1. Repository content (untrusted) is read as data in `scan`.
2. Snapshot: read-only source for runs.
3. Workspace: writable, per run, discarded.
4. Container/host process: runs untrusted project code; network ON only in acquisition.
5. Docker daemon/kernel/image: trusted by assumption.
6. Output channel: redaction and control-character sanitisation before display or persistence.
7. Receipt file: untrusted input to validators.

### 12.7 Interfaces (proposed)

```python
@dataclass(frozen=True)
class Limits: timeout_s: int; cpus: float; memory_mib: int; pids: int; output_head: int; output_tail: int

@dataclass(frozen=True)
class ApprovedContract: digest: str; plan: VerificationPlan; limits: Limits; source: SourceIdentity

class Backend(Protocol):
    def identity(self) -> BackendIdentity: ...      # image id, daemon, os/arch
    def run(self, contract: ApprovedContract, cmd: PlannedCommand, cancel: CancelToken) -> CommandResult: ...

class ComparisonLayer(Protocol):
    def explain(self, a: ArtifactEntry, b: ArtifactEntry, budget: Budget) -> list[Difference]: ...
```

`Difference.kind ∈ {observed, probable_cause, not_established}` enforces the fact/hypothesis separation.

An application layer does remove real duplication: `plan` is implemented twice (`cli.main`, `launch_session`) and `verify_repository`/`experiment_repository` duplicate receipt and summary assembly. It is tested by calling use cases with a fake `Backend`, a fixed clock and an in-memory `EventSink`; front-end tests only check argument mapping and rendering.

### 12.8 Error propagation and cancellation

One `CancelToken` shared by workflow, backends and renderers. Cleanup order: stop containers (cidfile) → terminate process group → join reader threads (bounded) → remove workspace (with `onerror`) → write receipt marked `interrupted`. A cleanup failure never replaces the primary diagnosis; it is appended as a limitation. A second Ctrl+C skips cleanup waits (clig.dev guidance) and prints what remains on disk.

### 12.9 Compatibility

Receipt v1 stays readable (weaker hash semantics documented). v2 additive within the major version; breaking field changes get a new `schema_version`. `report-v1` JSON gains optional fields only. Legacy exit codes remain default until the migration in §14.2 completes.

---

## 13. Execution safety and trust model

| Control | Current | Gap | Proposed |
|---|---|---|---|
| Shell | none; argv arrays (`Popen(shell=False)`) | – | keep; lint test forbidding `shell=True` |
| Allowlist | profile-generated commands only | build backends and `setup.py` execute arbitrary project code (inherent) | plan states: "build backend executes project code" |
| Approval | digest-bound or per-invocation | executor does not enforce digest (F-02) | executor verifies before each phase |
| Stale plans | source, modes and plan digest re-checked | limits not in digest (F-03) | include real `Limits` |
| Env inheritance | allowlist + secret-name filter | env **names** in receipts (F-06); inspect/run env mismatch (F-18) | hide names; same env for both |
| Redaction | heuristic regexes | F-09 | key-suffix rules, URL-aware paths, corpus test |
| Network | acquisition ON, verification `none` (Docker); host unrestricted | lifecycle hooks run during acquisition | state clearly; later `--offline` with pre-fetched wheelhouse |
| Docker | `--pull=never`, cap-drop, no-new-privileges, limits | no `--user`, no read-only rootfs (F-17), comma path (F-19) | `--user`, `--read-only` + tmpfs where profiles allow, safe mount syntax |
| Host exec | needs acknowledgement | no isolation; no Windows limits | keep opt-in; never default |
| Symlinks/paths | `O_NOFOLLOW`, junction checks, containment | – | keep; add race tests |
| Archives | bounded, no extraction | silent skips beyond 20 archives / shared 8 MiB budget | report skips as limitations |
| Output | 64 KiB head | tail lost (F-11) | head + tail |
| Cleanup | cidfile + force rm | F-10 | `onerror`, `--user` |

**Threat model summary**

| Adversary | Asset | Mitigation | Residual |
|---|---|---|---|
| Malicious repository | host files, secrets, network | scan executes nothing; container; env allowlist; digest approval | container escape / daemon trust; hooks during acquisition |
| Malicious dependency or build backend | same | network off during verification | registry compromise; unpinned `build-system.requires` |
| Malicious artifact (archive bomb, terminal escapes) | analyst terminal, memory | budgets, no extraction, `safe_text` | budgets cannot preempt a stalled filesystem call |
| Tampered receipt | trust in evidence | strict loader, invariants, hash | unsigned: anyone can recompute (F-14) |
| Concurrent local process | source integrity | re-fingerprint, 0700 temp dirs on POSIX | TOCTOU races |
| Credential leakage via logs/receipts | secrets | redaction, env filtering | heuristic; unlabeled secrets escape |

**Test strategy:** property tests for path containment; hostile fixtures (symlink swap, zip-slip names, tar device entries, high-ratio compression); redaction corpus (env assignments, URLs, config lines); Docker argv snapshot test; kill-during-phase tests on Windows and POSIX.

---

## 14. Status and exit-code contract

### 14.1 Status axes

| Axis | Values |
|---|---|
| Lifecycle | `previewed`, `awaiting_approval`, `running`, `completed`, `interrupted`, `timed_out` |
| Run verification | `verified_pass`, `verified_fail`, `prepared_only`, `blocked` (reason: acquisition_failed, infra_error, denied) |
| Evidence | `complete`, `incomplete(reason)` |
| Pair comparison | `matched`, `drift_detected`, `not_comparable`, `not_applicable` |
| Receipt | `self_consistent`, `invalid(reason)`; authenticity `none` |

"Reproducible" is a rendering of (both runs `verified_pass` ∧ evidence complete ∧ `matched`), always shown with its scope sentence.

### 14.2 Exit codes

| Code | Current default | Current `--detailed-exit-codes` | Proposed (`--exit-code-mode stable`) |
|---|---|---|---|
| 0 | success / policy ok | same | matched, verify passed, or scan within policy; `plan` valid |
| 1 | any non-success | policy fail | legacy only; in stable mode: policy threshold exceeded |
| 2 | usage/input error | same | usage/input error (incl. unreadable receipt) |
| 3 | internal error | same | internal error |
| 4 | – | verified fail | verification failed |
| 5 | – | drift | artifact drift |
| 6 | – | incomplete | incomplete evidence |
| 7 | – | blocked **and** plan-only | blocked (acquisition / infra / unsupported) |
| 8 | – | timeout | timeout |
| 9 | – | – | awaiting approval / plan-only (separated from blocked, F-01) |
| 130 | interrupted | same | interrupted |

Migration: 0.2 ships `stable` opt-in; 0.3 makes it default; `legacy` is removed no earlier than 0.5. CI examples always pass the mode explicitly.

### 14.3 Regression tests

Fixture-driven CLI tests assert, for each outcome, exit code, JSON outcome fields, and that `plan_only` ≠ `blocked`; a failing project test must never yield exit 3 or 7.

---

## 15. Artifact comparison and diagnosis design

### 15.1 Layers

Each layer emits typed `Difference` records of kind `observed`, `probable_cause` or `not_established`.

1. **Manifest:** selected paths, sizes, sha256, membership (exists). Empty, missing or unreadable ⇒ `not_comparable`, never equal.
2. **Additions/removals** (exists for trees).
3. **Content hash** — authoritative for equality.
4. **Text diff** (exists: ≤64 KiB/file, 256 KiB total, redacted, 50 entries).
5. **JSON path diff** (exists).
6. **Archive entries** (exists: ZIP/TAR listing, no extraction). ⊕ **Wheel/sdist semantics:** `RECORD` vs actual hashes, `METADATA` fields, `WHEEL` tag, entry order, per-entry timestamp/mode/uid/gid/compression, gzip header mtime for sdists; targeted hints (`SOURCE_DATE_EPOCH`, sorted file lists, backend options).
7. **Binary diagnostics:** size/hash/section hints only; defer to diffoscope.
8. **Metadata:** permissions and timestamps are excluded from today's aggregate digest. Proposal: record them in a separate `metadata_digest` so "bytes equal, mode differs" is visible without changing equality semantics.
9. **Optional diffoscope** (exists; bounded, discloses host processing).

### 15.2 Safety limits

| Limit | Current | Proposal |
|---|---|---|
| Collection | 10,000 entries / 256 MiB / 30 s | keep; report as `incomplete` when hit |
| Text preview | 64 KiB per file / 256 KiB total | keep |
| Archive | 8 MiB in / 16 MiB expanded / 1,000 entries / 5 s / ratio 100× / xz 32 MiB | keep; configurable up to a hard cap |
| Nested archives | not opened | stay disabled in core |
| Retention | full artifacts discarded; redacted previews kept | opt-in `--keep-artifacts DIR` (local only) so `diff --deep` can run later |

### 15.3 Facts versus explanations

Output vocabulary is fixed: **Observed** (reproducible from retained bytes), **Probable cause** (rule-based; names the rule), **Not established**. ReproCheck never edits user files automatically.

### 15.4 Investigate → fix → recheck

`experiment` (receipt A) → `diff A` → user edits source or adds a declared env variable such as `SOURCE_DATE_EPOCH` → `plan` (new digest; changes listed) → `experiment` (receipt B) → `receipt compare A B`, reporting changed inputs and "comparable: yes/no; causation not established".

### 15.5 Controlled variations

Worth doing **after** v1: a `--vary` mode that changes one variable per extra run (fixed `SOURCE_DATE_EPOCH`, locale, timezone, build path, file order) and reports a matrix distinct from the two-run baseline. reprotest's variation list is the reference set; until then, docs point to reprotest. A variation result is a different claim from "two identical runs" and must be labelled so.

---

## 16. Receipt schema and evidence integrity

- **Current:** v1 (timestamp-named keys excluded from the hash, recursively); v2 (full-payload hash, strict model, semantic invariants). `integrity.verified` is hard-set `True` when built (`receipts/builder.py:228,249`).
- **Proposed v2.1 (additive):** `integrity.kind = "self-hash"`; rename `verified` → `self_consistent` (keep the old key one minor release); add `tools` (in-run versions), `source_policy` (exclusions applied), `limits` (real values), `metadata_digest`, `completeness` reasons, `artifact_retention`.
- **Invariants to add:** `details.outcome` ↔ run results; `evidence[].command` ↔ `run.commands`; contract backend/image ↔ experiment environment; `plan_only` ⇒ zero runs.
- **Evolution rules:** loaders reject unknown major versions; unknown optional fields only inside an `extensions` object; `schemas/` validated against the model in CI.
- **Three different guarantees, never conflated:** (1) **integrity** — receipt unchanged since writing by anyone who did not recompute the hash (self-hash); (2) **authenticity** — a known signer produced it (needs signatures; absent); (3) **provenance** — how the artifact was built by what trusted builder (SLSA-style; absent). SLSA v1 provenance itself dropped a `reproducible` field in favour of builder identity — a reminder these are separate facts. Future option: emit an in-toto/SLSA-shaped statement derived from the receipt and sign it with the user's own tooling; do not invent a parallel format.

---

## 17. Python support and compatibility matrix

Labels: **S** Supported & tested · **P** Partial · **D** Detected, not executable · **U** Unsupported · **N** Not verified. "Today" reflects the working tree (and the engineering report's claims where I did not re-run); "Target" is the v0.2 proposal.

| Capability | Today | Target v0.2 | Minimum conditions | Failure response |
|---|---|---|---|---|
| uv project, `uv.lock`, pytest tests in root `tests/` | **S** per engineering report (Docker uv drift run; not re-run here) | S | `pyproject.toml`, `uv.lock`, installed image | `blocked` + hint |
| uv project, tests elsewhere / unittest | **P** (prepared only, F-12) | S | configured test paths | `prepared_only` + limitation |
| `uv build` wheel + sdist | **U** (no build profile) | **S** for pure-Python | `[build-system]`, supported backend | blocked with reason |
| pip + `pyproject` editable | P (explicit opt-in) | P (Docker only) | `--profile python-pip-editable` | warn |
| `python -m build` frontend | U | P → S | `build` available in image | blocked |
| Backends: hatchling, setuptools, flit-core | U | **S** | PEP 517 backend declared | – |
| Backends: uv_build, pdm-backend, poetry-core | U | **N** | – | unknown backend ⇒ D |
| `setup.py`-only | D | D | – | explain arbitrary-code risk |
| Dynamic versions needing `.git` | U (`.git` excluded, F-05) | P | VCS policy or version override | warn in plan |
| Native extensions / platform wheels | U | P (image-pinned; expect drift) | compiler in image | limitation |
| Python 3.12 | S | S | – | – |
| Python 3.13+ | U (`requires-python <3.13`) | N → S after CI | image tag | – |
| Windows host + Docker; Linux | S (CI matrix) | S | – | – |
| macOS | N | N | – | – |
| Docker backend | S | S | daemon, image present | blocked |
| Host backend | P (not isolated) | P | acknowledgement | – |
| Monorepo / multiple roots | U (root only; nested ⇒ error) | D, per-root `plan PATH` | – | list candidates |
| No reliable test command | P | P (build-only mode) | – | build-only |
| Node/npm root | P (no experiment acceptance evidence) | **N / experimental** | `package-lock.json` | label experimental |

Delivery order: uv + hatchling/setuptools/flit first, then the `build` frontend, then 3.13, then macOS. A cell moves up only when the acceptance suite (§18) passes on it. "Detected" is never rendered as "supported": the scan summary prints the label beside each ecosystem.

---

## 18. Testing, validation, and release acceptance

### 18.1 Test layers

| Layer | Examples | Kind |
|---|---|---|
| Models/state | status-axis mapping; exit-code table (§14); digest changes on every covered field | unit |
| Plan/approval | stale plan on source/mode/limits change; executor refuses mismatched digest (F-02/F-03) | unit |
| Snapshot | nested `build/` package preserved (F-05); `.reprocheck` excluded; `.git` policy | unit |
| Discovery | root vs nested manifests; monorepo error lists candidates | unit |
| Failure classification | project output containing "Error response from daemon" stays `verified_*` (F-04); acquisition failure ⇒ `blocked` | unit + Docker |
| Real fixtures | pure-Python wheel/sdist (hatchling, setuptools, flit) built twice | integration |
| Explanations | timestamp-only wheel drift names `RECORD`/mtime; reordered sdist; content change | integration |
| Archive safety | zip-slip names, symlink members, ratio bombs, >20 archives | unit |
| Receipts | tamper with/without rehash, unknown fields, duplicate keys, v1 compat | unit |
| CLI output | plain, `NO_COLOR`, `TERM=dumb`, widths 20/40/80/140, non-UTF-8 stdout, empty-repo `shell` banner (F-07) | behavioural, not whitespace snapshots |
| JSON/Markdown | schema-validate every format; exactly one JSON document on stdout | contract |
| Interactive | virtual input; Ctrl+C semantics | unit |
| Platform | PowerShell + POSIX; junction/symlink cases | CI matrix |
| Docker | real daemon: image identity, network-off verification, timeout/cancel cleanup | opt-in CI job |
| Packaging | build wheel+sdist, install in fresh venv, entry point and schemas present | CI |
| Flake control | repeat the full suite 20× nightly (F-22) | CI nightly |

### 18.2 Public acceptance suite

| Fixture | Expected verdict | Proves |
|---|---|---|
| `pure-hatch` | MATCH | happy path, wheel + sdist |
| `setuptools-timestamps` | DRIFT, mtime explanation | flagship diagnosis |
| `sdist-unordered` | DRIFT, ordering explanation | tar layer |
| `tests-pass-artifact-drift` | DRIFT while both runs pass | status axes |
| `one-run-fails` | disagreement, not drift | classification |
| `dep-install-fails` | BLOCKED, no verdict | prepared ≠ verified |
| `monorepo` | NOT SUPPORTED + candidates | honesty |
| `timeout` / `cancel` | exit 8 / 130; cleanup verified | lifecycle |
| `tampered-receipt` | `receipt validate` exit 1 | integrity |
| `secret-in-output` | redacted in terminal and receipt | F-09 |

### 18.3 Release evidence

- **Local:** unit suite on Windows and Linux (3.12; 3.13 if declared); lint; strict mypy; schema validation; acceptance suite via host uv; packaging smoke; self-scan; 20× repeat with zero flakes.
- **Needs external infrastructure:** real Docker daemon (acceptance + integration); macOS runner (if claimed); registry access for fixtures installing real dependencies; ≥10 real-project pilots.

### 18.4 Quality measures

| Measure | Definition | Release target |
|---|---|---|
| Time to first useful result | `reprocheck` → first verdict on a fixture | report median of 10 runs |
| Clear-verdict rate | % of supported-label projects ending matched/drift/fail/blocked (not `incomplete`) | ≥ 80 % on pilots |
| Failure-vs-drift correctness | misclassified outcomes on the acceptance suite | 0 |
| Diagnostic usefulness | pilot maintainers rate named cause/next step: yes / partly / no | report distribution |
| Compatibility rate | pass rate on declared matrix cells | 100 % of S cells |
| Repeated-run correctness | fixture verdict stable across 20 runs | 100 % |
| CI usability | copy-paste workflow works unmodified | yes |
| Regression rate | acceptance failures per release | 0 |

Pilots: ≥10 real open-source Python packages across backends, commit list fixed before running, each explanation reviewed manually; unsupported and infrastructure-failure rates reported. No comparison with other tools unless input scope is equivalent.

---

## 19. Prioritised implementation roadmap

Priorities: **P0** correctness/hygiene · **P1** core product · **P2** UX/CI · **P3** optional. Complexity: S (≤2 d) · M (3–7 d) · L (1–3 wks). Estimates are planning guesses.

### M0 — Secure and correct (P0)

| Item | Subsystem | Change | Acceptance | Cx |
|---|---|---|---|---|
| M0.1 Preserve work | git | Owner reviews and commits the working tree on a branch; back up `.reprocheck/` evidence | tree clean; CI green | S |
| M0.2 Flaky test (F-22) | `test_verification.py` | loop to capture failure; fix shared state | 20× suite green | S |
| M0.3 Docker error gating (F-04) | `executor.py:945` | require client exit 125–127 ∧ pattern | noisy passing/failing project tests | S |
| M0.4 Single `Limits` (F-03) | `contracts.py`, `executor.py` | dataclass in digest | digest changes with each limit | S |
| M0.5 Executor-side digest (F-02) | `executor.py`, `application/` | `ApprovedContract`; re-derive pre-phase | mutation-after-review refused | M |
| M0.6 Redaction (F-09) | `redaction.py` | key-suffix rules; URL-aware path rule | corpus test | S |
| M0.7 Banner crash (F-07) | `terminal/session.py` | initialise `is_utf8` | empty-repo test | S |
| M0.8 Source policy (F-05) | `discovery.py`, `workspace.py`, `fingerprint.py` | root-only ignores; record exclusions; `.git` policy | nested `build/` kept; receipt lists exclusions | M |
| M0.9 Env disclosure & tool capture (F-06, F-18) | executor, `docker_identity.py` | hide env names; capture versions; same env for inspect | receipt has `tools` | M |
| M0.10 Output head+tail (F-11) | executor | tail buffer | pytest summary visible | S |
| M0.11 Zero-artifact guard (F-13); plan-only code (F-01) | `cli.py`, `outcomes.py` | early reject; code 9 in stable mode | CLI tests | S |
| M0.12 Cleanup (F-08, F-10, F-19) | workspace/IO | ownership flag; `rmtree onerror`; safe mount | Windows read-only + Linux root-owned tests | S |

Compatibility: fingerprint algorithm bumps (`filesystem-v3`) keep v2 receipts validating. Risk: M0.8 changes digests — document in changelog.

### M1 — Python build reproducibility (P1, flagship)

| Item | Change | Acceptance | Cx |
|---|---|---|---|
| M1.1 `python_build` profile | `uv build` / `python -m build`; wheel + sdist default artifacts; record resolved build requirements; `--mode build` | fixtures hatch/setuptools/flit give expected verdicts | L |
| M1.2 Wheel/sdist layer | RECORD, METADATA, order, timestamps, modes, gzip header; hint rules | `setuptools-timestamps` yields mtime explanation; no unsupported "cause" statements | L |
| M1.3 Explicit command classes | replace `_phase_class` substring logic (F-12) | unit tests | M |
| M1.4 Test detection | pytest/unittest config → test paths | non-`tests/` layouts verify | M |
| M1.5 Acceptance suite + pilots | fixtures + pilot protocol | §18.2 green; ≥10 pilots reported | L |

Fallback: if wheel semantic rules prove brittle, ship manifest + entry-level facts without "probable cause" text.

### M2 — CLI/UX consolidation (P2)

Break the `cli.py` cycle (F-15); shared severity ordering (F-16); help text for `plan/run/shell`; screens per §11; `--events jsonl`; `doctor` exit semantics; `--exit-code-mode`. Acceptance: §18.1 CLI/contract tests at 80×24, 40-col and monochrome. Cx L.

### M3 — CI integration (P2)

Policy section in config (fail on drift/incomplete); Markdown step summary; optional SARIF; example GitHub workflow in `docs/`; baseline receipt compare job. Acceptance: example runs unmodified in a fork. Cx M.

### M4 — Security hardening (P1/P2, parallel with M1–M3)

Docker `--user`/`--read-only`; SHA-pinned Actions (F-21); hostile-fixture suite; receipt cross-checks (F-14); design note for consuming signatures/attestations. Cx M–L.

### M5 — Cross-platform validation

3.12/3.13 matrix (F-20), macOS runner, PowerShell tests, nightly repeat run, real-Docker job. Cx M.

### M6 — Packaging and docs

Publish decision; README rewrite around the build-twice story (explicitly outside this task); changelog; exit-code migration notes. Cx M.

### Future (P3, evidence-gated)

Variation matrix (reprotest adapter), monorepo roots, Dagger/Nix backends, second ecosystem (§8 triggers), signing/attestations.

**Dependencies:** M0 → M1 → (M2 ∥ M3) → M5 → M6; M4 alongside. **Minimum coherent release:** M0 + M1 + M2-lite (severity ordering, exit-code mode, screens 11.2–11.5). **Longer-term target:** the CI baseline workflow with receipts from M3 and variation testing.

---

## 20. Key decisions, alternatives, risks, open questions

| Decision | Alternatives | Rationale | Revisit when |
|---|---|---|---|
| Python-first | multi-language; general analyzer | §8 | pilots meet expansion triggers |
| `experiment --mode build`, no new verb | `build-compare` command | one contract, receipt and exit-code path | users confuse modes |
| Wrap uv/build | reimplement PEP 517 | never | – |
| Optional diffoscope | bundle/reimplement | GPL tool, broad format coverage | packaging story changes |
| reprotest coexistence first | embed a variation engine | mature tool; documented sudo/fuse/faketime constraints | users request an in-tool matrix |
| Self-hash receipts now, signatures later | sign immediately | a signature authenticates a signer, not the observations | consumers require it |
| Keep stdlib renderer | Rich everywhere | deterministic output, zero deps | maintenance cost grows |
| Interactive shell optional | full-screen TUI default | scripts must never block | – |
| Exit-code mode flag | change defaults now | existing scripts | 0.3 |
| Docker = "isolated", not "hermetic" | claim hermetic | image/daemon trust, networked acquisition | a hermetic backend ships |

**Risks:** uncommitted work lost (M0.1); wheel rules emit a wrong "probable cause" (mitigate: rule IDs, "probable" label, fixtures from real backends); backends change behaviour (pin versions in fixtures, nightly run); Docker unavailable to contributors (host + uv path for unit-level fixtures); scope creep back to Node/AI features.

**Open questions with recommended decisions**
1. *Include `.git` in snapshots?* Off by default; opt-in with recorded HEAD and clean-tree check; plan warns for VCS-versioned backends.
2. *Should the build profile run tests?* Separate phases; default build-only for `--mode build`; tests via `--with-tests`.
3. *Default `SOURCE_DATE_EPOCH`?* Never inject silently; offer it as an explicit, reviewed plan variation so the baseline reflects the project as shipped.
4. *Do maintainers prefer a CI-baseline workflow or local diagnosis first?* Unknown — 5–8 pilot interviews.
5. *Python 3.13 support?* Unknown until CI; no assumption made.

---

## 21. Source register (all accessed 2026-10-26)

| # | Title | URL | Date information | Relevance |
|---|---|---|---|---|
| 1 | reprotest(1) manual | https://manpages.debian.org/testing/reprotest/reprotest.1.en.html | documents 0.7.33; source updated 2026-09-21; HTML generated 2026-10-13 | variations, servers, comparison, limits |
| 2 | diffoscope | https://diffoscope.org/ | v335 published 2026-10-23 (per site) | formats, outputs, maintenance |
| 3 | rebuilderd | https://github.com/kpcyrd/rebuilderd | no release/commit date in fetched page → unknown | distro verification scope |
| 4 | Reproducible Builds documentation | https://reproducible-builds.org/docs/ | undated index | SOURCE_DATE_EPOCH, timestamps, ordering |
| 5 | Reproducible Builds – Timestamps | https://reproducible-builds.org/docs/timestamps/ | surfaced by search; not read in full | timestamp guidance (read before publishing) |
| 6 | Debian ReproducibleBuilds wiki | https://wiki.debian.org/ReproducibleBuilds | **not fetched** | follow-up |
| 7 | pypa/build | https://github.com/pypa/build | no version on fetched page | isolation, sdist→wheel, `--installer uv` |
| 8 | uv: building distributions | https://docs.astral.sh/uv/concepts/projects/build/ | undated | build frontend, build-constraint hashes |
| 9 | uv documentation | https://docs.astral.sh/uv/ | – | project/lock/env model |
| 10 | Hatch build configuration | https://hatch.pypa.io/latest/config/build/ | undated | reproducible by default, SOURCE_DATE_EPOCH |
| 11 | Flit – Reproducible builds | https://flit.pypa.io/en/stable/reproducible.html | Flit 3.12.0 docs; seen in search results only | SOURCE_DATE_EPOCH |
| 12 | setuptools user guide: miscellaneous | https://setuptools.pypa.io/en/latest/userguide/miscellaneous.html | undated | no reproducibility guidance on that page |
| 13 | PEP 427 – Wheel binary package format | https://peps.python.org/pep-0427/ | – | RECORD, dist-info ordering |
| 14 | Python Packaging User Guide | https://packaging.python.org/ | – | background; specific pages not fetched |
| 15 | tox | https://tox.wiki/en/latest/ | – | test-matrix orchestration |
| 16 | nox | https://nox.thea.codes/en/stable/ | – | Python-file sessions |
| 17 | pytest; pip; Poetry; PDM | https://github.com/pytest-dev/pytest ; https://github.com/pypa/pip | **not fetched** | follow-up |
| 18 | Bazel – Hermeticity | https://bazel.build/basics/hermeticity | undated | definition, non-hermetic sources |
| 19 | Nix.dev | https://nix.dev/ | undated | repeatable environments (no bit-for-bit claim on page) |
| 20 | Dagger documentation | https://docs.dagger.io/ | undated | sandboxed-function DAG, local/remote engine |
| 21 | Docker documentation | https://docs.docker.com/ | **not fetched** | security options verified from repo code instead |
| 22 | SLSA Build Provenance v1.2 | https://slsa.dev/spec/v1.2/build-provenance | v1.2 | provenance vs reproducibility |
| 23 | Command Line Interface Guidelines | https://clig.dev/ | undated | CLI contracts |
| 24 | GitHub CLI primer | https://github.com/cli/cli/tree/trunk/docs/primer | undated | symbols, colour, scriptability |
| 25 | Claude Code – interactive mode | https://code.claude.com/docs/en/interactive-mode | – | composer, shortcuts, Ctrl+C |
| 26 | Rich introduction | https://rich.readthedocs.io/en/stable/introduction.html | – | features; Windows support |
| 27 | prompt_toolkit documentation | https://python-prompt-toolkit.readthedocs.io/en/stable/ | – | completion, history, key bindings |
| 28 | OpenSRE | https://github.com/Tracer-Cloud/opensre | – | REPL + headless pattern; not a reproducibility tool |
| 29 | Python-SIP PR #70; runspecimen PR #20 | https://github.com/Python-SIP/sip/pull/70 ; https://github.com/darashkevich/runspecimen/pull/20 | search results only | anecdotal wheel-timestamp drift; to be re-verified |
| 30 | ripgrep; uv CLI reference | https://github.com/BurntSushi/ripgrep | **not fetched** | follow-up |

Repository evidence: the working tree at `C:\Users\satya\PROJECTS\reprocheck` (cited by file/function throughout), `docs/engineering-report.md`, `docs/professional-tool-plan.md`, `docs/competitive-landscape.md`, `docs/terminal-reference-matrix.md`.

**Known research gaps:** items marked "not fetched"; rebuilderd maintenance cadence; macOS and Python 3.13 behaviour; Docker integration results are taken from the engineering report and were not re-run; the setuptools timestamp-drift claim rests on community reports and must be reproduced with the acceptance fixtures before being repeated as fact. The concept prototype is at [`docs/design/reprocheck-cli-concept.html`](design/reprocheck-cli-concept.html).
