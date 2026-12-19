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

## D-007 A committed `.env` is copied, an uncommitted one never (2026-12-24)

Replaces the last part of D-005. Other people get a committed `.env`, and some frameworks commit one on
purpose, so leaving it out made working projects look broken. If its values look like real secrets, it
stays out and the check warns about it.

## D-008 The check is a new program beside the old one (2026-12-24)

`src/worksthere/trial/` does the check; the commands for comparing builds stay in the old modules. A small
router in `main.py` picks one.

Why: the old engine asks for approval of a frozen plan, runs a fixed set of profiles and keeps evidence. The
check has to try things, repair them and go on. Bending one into the other would have harmed both.

## D-009 A repair is tried before it is shown (2026-12-24)

After finding a cause the runner changes its copy, repeats the step and goes on. So a suggestion has worked at
least once, and one run finds several causes. The person's files are changed only by `worksthere fix`.

## D-010 Three kinds of fault, three answers (2026-12-24)

A cause belongs to the project (BROKEN), to the clean room (COULDN'T TELL), or it is a step that the project's
documents describe (a note, if the check can do the step). A wrong BROKEN costs trust, so a rule needs proof
from the project's files, and silence is allowed.

## D-011 Following the README (2026-12-25)

The question is whether a person who follows the README gets the project to run. So the README counts as an
instruction for versions, packages, files to download and commands to run first.

## D-012 `--local` does not start programs or notebooks (2026-12-24)

It installs, builds, runs tests and checks imports. Starting an unknown program in the person's own session could
open windows, send mail or change data.

## D-013 The imports a project really has (2026-12-25)

Projects without tests are checked with their own import lines, not with `import package`. A package may be there
and lack the name that the project takes from it.

## D-014 The packages of another day (2026-12-25)

When nothing explains a failure, the check repeats it with the packages as they were on the day of the last commit.
If that helps, a newer package is the reason, and the versions that work are named. Requires no database: PyPI,
npm and others publish the dates.

## D-015 Images like GitHub's own computers (2026-12-25)

C, C++ and workflows without a language use Ubuntu 24.04, because `ubuntu-latest` means that too and most projects
are built there. The official images of the languages have compilers and common libraries. So the check can miss
that a project forgets to mention one of those; the alternative, a bare image, called many good projects broken.

## D-016 Chosen before, checked by hand (2026-12-25)

The numbers in the README come from 100 projects that were drawn at random before the tool had seen any of them.
The first run counts. Improvements that follow from its mistakes are reported beside it, never instead of it.

## D-017 One action, one release (2026-12-25)

A tag `v1.2.3` builds the package and the standalone programs, tries the package from TestPyPI, and only then
publishes to PyPI, GitHub, Homebrew and Scoop. Publishing uses short-lived identities (trusted publishing), so there
is no password to lose.
