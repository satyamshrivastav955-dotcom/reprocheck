# Roadmap

Living document. Last updated: 2026-11-02. Effort figures are estimates in focused engineering days, not measurements.

**Wedge:** language-agnostic verification of "did two clean runs of this project produce the same artifacts?", with evidence that CI and AI agents can consume.

**Proof:** a published drift study over 30-50 open-source repositories, plus CI covering every supported profile.

## Status

| Phase | Scope | Status | Est. days |
|---|---|---|---|
| 0 | Baseline: verify Docker paths, living docs, lift Python pin | In progress (see below) | 2 |
| 1 | Core refactor: `Profile` interface, receipt v3 neutral runtime block, split planner | Not started | 5-7 |
| 2 | Profiles: Node (npm/pnpm/yarn), Rust, Go, Maven, Gradle, generic Dockerfile/Make | Not started | 10-14 |
| 3 | Run variation (time, TZ, locale, hostname, file order, path) and cause taxonomy | Not started | 6-8 |
| 4 | Outputs: SARIF 2.1.0, versioned JSON schema, SLSA v1 provenance, CycloneDX | Not started | 5-6 |
| 5 | GitHub Action (PR comment, badge) and MCP server | Not started | 5-7 |
| 6 | Drift study over 30-50 repos | Not started | 6-10 + compute |
| 7 | Release: PyPI, Docker image, Marketplace, docs site | Not started | 4-5 |
| 8 | Interview pack | Not started | 1-2 |

Cut order if time runs short: CycloneDX, then Go/Gradle, before the study. CUDA/ML nondeterminism is out of scope beyond hints.

## Phase 0 detail

Done (verified by running):
- Quality gate on Python 3.12: ruff clean, strict mypy clean (59 files), 470 passed, 5 skipped.
- Docker integration suite (`REPROCHECK_DOCKER_TESTS=1`, `tests/integration/test_workbench.py`) on Windows with Docker Engine 29.8.2: 7 passed in 107 s.
- `requires-python` relaxed from `>=3.12,<3.13` to `>=3.12`. Unit suite passes on 3.12, 3.13 and 3.15 (470 passed, 5 skipped each). `uv.lock` regenerated.

Still open:
- Docker verification images are referenced by tag, not digest.
- CI actions are pinned by tag, not commit SHA; CI does not yet test on Python 3.13+.
- The 5 skipped tests are all in `tests/integration/test_workbench.py` (Docker-gated) and pass when `REPROCHECK_DOCKER_TESTS=1`. CI runs them on Linux only; the Windows run above was manual.
- Stale plan docs (`professional-tool-plan.md`, `cli-design-implementation-plan.md`, `reprocheck-product-blueprint.md`) overlap and partly describe unbuilt features. Proposal: move to `docs/archive/` with your approval.

## Known Python assumptions to remove (Phase 1)

- `verification/planner.py`: hard-coded profile constants, alias dict, per-ecosystem plan functions, `default_artifacts`.
- `verification/executor.py`: image constants and `docker_image_for_profile`; pip env in generic container code; `_executed_check_id` recognises only pytest/unittest/npm.
- `receipts/io.py` and `schemas/receipt-v2.json`: required `python_version`.
- `verification/experiment.py` and `cli.py`: `"mode": "python-two-run"`; profile names in help text; `doctor` tool list.
- `checks/modules/*`: dependency, runtime, package and command checks are Python/npm specific.

## Open questions

1. User-declared generic profile: it runs user-written commands, so it must go through the same approval gate. Assumed yes unless told otherwise.
2. Archive stale docs (move, not delete)?
3. Compute for the drift study: local machine or a CI runner?
