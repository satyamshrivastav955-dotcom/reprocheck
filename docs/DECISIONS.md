# Decisions

Format: decision, date, why, alternatives rejected. Newest last.

## D-001 Lift the Python upper bound (2026-11-02)

`requires-python` changed from `>=3.12,<3.13` to `>=3.12`.

Why: Python 3.15 is stable (3.15.2 as of 2026-10-25), and an upper bound of 3.13 made the package uninstallable with current interpreters, which blocks a PyPI release. The unit suite passes unchanged on 3.12, 3.13 and 3.15.

Rejected: keeping the pin for "supported = tested" simplicity. The test evidence now exists, and CI will carry the matrix (Phase 7).

## D-002 Do not compete with diffoscope or reprotest (2026-11-02)

diffoscope (v336, 2026-10-30) stays an optional deep-diff backend. reprotest (v0.7.33) already varies time, locale, hostname, file order, CPU count and path. WorksThere's contribution is a uniform profile contract across ecosystems, versioned machine-readable evidence (JSON, SARIF, provenance) and an agent interface. Any README claim must be backed by the drift study or a test.

## D-003 Emit SLSA provenance, never claim a SLSA level (2026-11-02)

Provenance uses predicate type `https://slsa.dev/provenance/v1` (spec v1.2). WorksThere verifies reproducibility; it is not a trusted builder, so claiming a Build level would be wrong. Signing, if added, is delegated to Sigstore/cosign rather than implemented here.

## D-004 Generic profile goes through the approval gate (2026-11-02, assumed)

User-declared commands are executed only after the same plan review and `--approve` as built-in profiles, in the Docker sandbox by default. Host backend stays explicitly marked unsafe. Awaiting confirmation.

## D-005 A run sees what git tracks, never `.env` (2026-12-24)

The clean workspace holds the files git tracks with their current content, so uncommitted edits count but unknown files do not. `.env` stays out even when it is committed.

Why: the tool's question is whether the project works for someone else, and a copied `.env` was readable by install steps that have network access.

Rejected: copying `HEAD` only, because people check their work before committing it. Rejected for now: allowing a committed `.env`. Some frameworks commit one on purpose, so this can cause a false alarm; phase 4 will show how often.

## D-006 `--local` is explicit and labelled, never a fallback (2026-12-24)

Without Docker or Podman the plan offers `--local`; nothing switches to it silently. Local runs use an empty home and a throwaway Python, and the result says what they cannot catch.

Why: many students have no container engine, but a silent switch would run unreviewed code on their computer and present a weaker check as the full one.
