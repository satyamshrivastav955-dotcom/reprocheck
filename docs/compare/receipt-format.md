# Evidence receipts

New receipts use `receipt-v2` ([schema](../../schemas/receipt-v2.json)). Legacy
`receipt-v1` files remain readable under their historical interpretation. Unknown
versions fail explicitly. The tool never rewrites historical outcomes.

A receipt records tool version, UTC creation time, portable source fingerprint,
required argv plan, reviewed execution contract, backend/image identity when measured,
run and command outcomes, bounded redacted logs, selected artifact manifests,
pair classification, differences, limitations, and integrity metadata.

## Integrity and validation

Version 2 hashes deterministic sorted JSON encoded as UTF-8. Only the adjacent
`integrity.details.canonical_sha256` field is excluded. Timestamps, nested artifact
metadata, and explanations are covered. Version 1 retains its timestamp-insensitive
hash policy; timestamp changes in legacy receipts are outside integrity coverage.
Receipt comparison ignores observation timestamps independently of integrity checking.

`receipt validate` checks structure, supported versions, canonical hash, source
correspondence when requested, duplicate identities, successful command evidence,
required argv/cwd sequence, reviewed contract/source identity, artifact aggregate
hashes and selections, run counts, and experiment outcome consistency. JSON Schema
alone cannot check these cross-field invariants; use the CLI validator.

Loaders reject nonfinite numbers, duplicate JSON keys, malformed types and files
over 16 MiB. Version 2 rejects unknown model fields rather than silently discarding them; extensible evidence/details objects remain integrity-covered. A valid receipt may describe failed verification or artifact drift.
Integrity does not establish producer identity: receipts are unsigned and a party
able to rewrite the data and hash can create another valid receipt. No signing,
SLSA attestation, transparency log, or authenticated provenance is claimed.

## Source and artifacts

`filesystem-v2` excludes root `.worksthere` tool state plus the documented discovery
exclusions. Do not put source there. Historical `filesystem-v1` retains its original
policy. The inherited discovery exclusions apply by directory name at any depth:
`.git`, `.venv`, `node_modules`, `__pycache__`, `.pytest_cache`, `.ruff_cache`,
`.mypy_cache`, `.hypothesis`, `.tox`, `.nox`, and `.pytype`. The generated-output
names `dist`, `build`, `coverage`, and `htmlcov` are excluded only at the repository
root, so a package directory such as `src/pkg/build/` is part of the captured
identity. Source files in excluded directories are outside the captured identity;
empty source directories and special entries are not materialized. Selected
artifacts use their own explicit manifest and can include build outputs.
Receipts/report outputs inside a target must be beneath `.worksthere`;
external destinations are allowed. Outputs cannot overlap selected artifacts or
one another, and cannot traverse symlinks/junctions. Writes are atomic.

`artifacts-v2` hashes sorted relative paths, file sizes/content SHA-256, and
selected directory membership (including empty subdirectories). Timestamps and
permissions are not comparison criteria. Entirely empty, missing, unselected,
unsafe, unreadable or budget-exhausted selections remain incomplete. See
[artifact investigation](artifact-investigation.md) for bounded explanations.

## Recheck compatibility

`receipt compare FIRST SECOND --format json` first validates both receipts,
then reports content, command, outcome, findings, environment, experiment and
contract changes. `comparable` and `compatibility_reasons` state whether a recheck
conclusion is supported. Changed source is disclosed as a deliberate input change;
different selections, policies, plans, environments, backends or inconclusive runs
prevent a positive recheck conclusion. A drift-to-match result means the previously
observed drift was absent in the new pair, not that the edit caused universal
reproducibility. Schemas cannot be silently treated as interchangeable.
