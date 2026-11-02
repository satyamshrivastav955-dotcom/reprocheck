# Reproducibility drift demo

This controlled Python fixture demonstrates why two passing test runs are not
the same as reproducible output.

## What the fixture does

`examples/reproducibility-drift-python/tests/test_artifact.py` writes a fresh
random value to `reprocheck-demo-artifact.txt` and then passes its test. The
experiment selects that file from each independent workspace and compares its
bytes and hash.

The expected conclusion is therefore:

- Run A: `pass / verified_pass`
- Run B: `pass / verified_pass`
- selected artifact: different
- experiment: `drift_detected`
- reproducibility: not established
- process exit code: `1`

This is an observed result for this fixture, profile, backend, and source
snapshot. It is not a universal claim about Python or Docker.

## Run it

From the ReproCheck checkout, first install the locked environment and make sure
Docker is running:

```bash
uv python install 3.12
uv sync --locked --dev
docker info
docker pull ghcr.io/astral-sh/uv:python3.12-bookworm-slim
```

POSIX shell:

```bash
set +e
uv run --locked reprocheck experiment \
  examples/reproducibility-drift-python \
  --profile python-uv \
  --backend docker \
  --artifact reprocheck-demo-artifact.txt \
  --receipt .reprocheck/experiment-receipt.json \
  --format terminal \
  --approve
status=$?
set -e
printf 'experiment exit code: %s\n' "$status"
```

PowerShell:

```powershell
uv run --locked reprocheck experiment `
  examples/reproducibility-drift-python `
  --profile python-uv `
  --backend docker `
  --artifact reprocheck-demo-artifact.txt `
  --receipt .reprocheck/experiment-receipt.json `
  --format terminal `
  --approve
$status = $LASTEXITCODE
Write-Output "experiment exit code: $status"
```

The experiment may acquire dependencies during its network-enabled acquisition
phase. Its verification commands are requested with Docker networking disabled.

## Read the result

The current terminal begins with these actual captured lines:

```text
  ARTIFACT DRIFT
  Verification runs: 2/2 passed.
  python-uv-run-1: verified_pass
  python-uv-run-2: verified_pass
  Both runs passed; selected artifact bytes differed.
```

The report then shows the changed file and unified diff. JSON retains
`verification_status=pass`, `experiment_status=drift_detected`, and
`artifact_equal=false` separately. The pair exits nonzero without relabeling either
verification run as failed.

## Validate the receipt

```bash
uv run --locked --offline reprocheck receipt validate \
  .reprocheck/experiment-receipt.json \
  --repository examples/reproducibility-drift-python
```

```powershell
uv run --locked --offline reprocheck receipt validate `
  .reprocheck/experiment-receipt.json `
  --repository examples/reproducibility-drift-python
```

A valid result confirms that the receipt is structurally supported, its
canonical SHA-256 matches the stored integrity metadata, and the optional
repository comparison matches. It does not turn the receipt into a signed
attestation.

If validation reports `invalid`, preserve the original file and inspect the
specific error. Common causes are an edited or truncated receipt, an unsupported
schema, a changed integrity field, or a repository checkout that no longer
matches the recorded source fingerprint.

Current real Docker receipt: [recorded evidence](assets/product-drift-receipt.json).
Its bounded explanation is in [actual command output](assets/product-drift-output.txt).
