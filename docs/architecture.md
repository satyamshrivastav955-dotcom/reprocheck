# Architecture

WorksThere is a local-first Python CLI with a deliberately separated scan,
verification, experiment, and receipt pipeline.

```text
repository path
      |
      v
discovery + fingerprint + static checks  --->  report renderers
      |
      v
explicit verification plan
      |
      +--> approval gate --> clean workspace --> Docker, Podman or local
      |                                           |
      |                                           v
      |                                    run outcomes + evidence
      |
      +--> two independent workspaces --> artifact manifests --> experiment classification
                                                               |
                                                               v
                                                        canonical receipt
```

## Main packages

- `src/worksthere/cli.py` owns command parsing, exit policy, plan display, and
  report orchestration.
- `src/worksthere/application/` owns shared static assessment, captured plans,
  reviewed execution contracts, lifecycle events, and atomic local evidence writes.
- `src/worksthere/terminal/` provides compact summaries, plan review, optional
  prompt_toolkit sessions, Rich progress, and safe display text.
- `src/worksthere/comparisons.py` explains selected artifact differences with
  bounded redacted text diffs and JSON field paths. Raw manifests decide equality.
- `src/worksthere/source.py` is the only place that decides which files belong to the
  project: what git tracks, or the folder minus junk and secrets. Scanning,
  fingerprinting and the clean workspace all use its answer.
- `src/worksthere/discovery.py` and `fingerprint.py` inspect those files
  without executing repository-controlled commands.
- `src/worksthere/checks/` contains the static check registry and bounded
  ecosystem checks.
- `src/worksthere/verification/` contains profile planning, approval-gated
  execution, workspace materialization, experiments, and artifact manifests.
  `runtimes.py` picks the container image from the project's version files;
  `engine.py` picks Docker or Podman and builds the empty home for local runs.
- `src/worksthere/receipts/` builds canonical JSON receipts, validates their
  integrity metadata, and compares receipts.
- `src/worksthere/reporting/` renders terminal, JSON, and Markdown reports.

## Trust boundaries

`scan` is read-only and does not invoke package managers, test commands, CI
steps, or Dockerfiles. `verify` and `experiment` execute only an explicit plan
after approval. Docker provides backend isolation and disabled verification
networking, but the Docker daemon, host kernel, image, and package-install hooks
remain part of the trust boundary. Host execution is explicitly selected local execution without filesystem or
network isolation.

The receipt records what was observed. It does not provide a signature or an
external provenance attestation.

Guided execution captures a source snapshot once before review, hashes commands
and execution settings, and validates source/contract again before execution.
The same captured snapshot supplies each independent workspace. CLI execution
also uses this capture boundary without requiring the optional terminal packages.
Root `.worksthere` tool state is excluded by versioned `filesystem-v3` selection;
historical v1 and v2 receipt validation retains its original selection.

See [the terminal guide](terminal-guide.md) for events, cancellation, storage,
artifact budgets, and the distinction between implemented workflow and roadmap.

## Evidence workbench boundaries

`application/outcomes.py` defines workflow conclusions and compatible/detailed exit
codes. `investigation.py` shares read-only receipt/live-directory diff use cases;
`archives.py` inspects bounded ZIP/TAR bytes without extraction. `integrations.py`
is the optional host diffoscope boundary. `receipts/invariants.py` validates the
semantic experiment contract beyond canonical hashing. `docker_identity.py`
reads installed immutable image identity before approval; image acquisition is
an explicit user operation.

```mermaid
flowchart LR
  CLI[CLI and prompt_toolkit] --> Application[Capture and review contract]
  Application --> Snapshot[Source snapshot]
  Snapshot --> A[Independent run A]
  Snapshot --> B[Independent run B]
  A --> Evidence[Run outcomes and artifact manifests]
  B --> Evidence
  Evidence --> Classify[Shared pair classification]
  Evidence --> Explain[Bounded text JSON archive explanations]
  Classify --> Receipt[Receipt v2 and invariants]
  Explain --> Receipt
  Receipt --> Present[Terminal JSON Markdown and recheck]
```
