# Command reference

Install on Python 3.12 with `pip install .` (base CLI) or
`pip install ".[terminal]"` (interactive workspace). From a checkout,
`uv sync --locked --dev --extra terminal` installs the locked development tools.
Use `worksthere --version`, `worksthere --help`, or any command's `--help`.

| Command | Purpose |
| --- | --- |
| `scan [PATH]` | Read-only static findings; no repository execution |
| `plan [PATH]` | Frozen source/argv contract; no target execution; exit 0 |
| `verify [PATH]` | Preview or approve one verification run |
| `experiment [PATH] --artifact PATH` | Preview or approve two independent runs |
| `run [PATH]` | Guided plan review; persistent local run evidence |
| `shell [PATH]` | Optional prompt_toolkit workspace |
| `diff RECEIPT` | Reopen bounded saved artifact explanations |
| `diff FIRST_DIR SECOND_DIR --artifact PATH` | Compare selected live files/directories |
| `diff FIRST_FILE SECOND_FILE --deep` | Optional host-installed diffoscope |
| `receipt validate FILE [--repository PATH]` | Integrity/invariants and optional source correspondence |
| `receipt compare FIRST SECOND` | Changes and qualified recheck compatibility |
| `pull [PATH]` | Download the image the plan needs, with Docker or Podman |
| `doctor` | Executable capabilities; presence does not prove daemon availability |

Execution options: `--profile python-uv|python-pip-editable|node-npm|python-build`,
`--local`, `--backend docker|host`, `--approve`, `--approve-plan DIGEST`,
`--allow-host-exec`, `--receipt FILE`. `--backend docker` uses Docker, or Podman when
Docker is not installed. Artifacts are repeatable:
`--artifact dist --artifact manifest.json`. `plan` and `run` accept
`--mode verify|experiment`.

Reporting commands accept `--format terminal|json|markdown` and `--output FILE`;
`plan` and `doctor` offer terminal/JSON. Ordinary scan/run commands offer
`--verbose`, `--plain`, `--color auto|always|never`, and `--fail-on SEVERITY`.
Bare `worksthere` prints the welcome and exits 0; `worksthere shell` opens the
prompt, and `--no-interactive` makes `shell` refuse to start. `NO_COLOR`/`TERM=dumb`
override color.
JSON stdout contains one JSON document; execution review/progress uses stderr.
Files are written atomically. Quote paths containing spaces.

## Review and approve the exact operation

PowerShell:

```powershell
docker pull ghcr.io/astral-sh/uv:python3.12-bookworm-slim
worksthere scan examples/reproducibility-drift-python
worksthere plan examples/reproducibility-drift-python --mode experiment --artifact reprocheck-demo-artifact.txt --format json --output .worksthere/plan.json
$plan = Get-Content .worksthere/plan.json -Raw | ConvertFrom-Json
# Review the plan.json argv, source, backend, image identity and limits first.
worksthere experiment examples/reproducibility-drift-python --artifact reprocheck-demo-artifact.txt --approve-plan $plan.digest --receipt .worksthere/drift.json
worksthere diff .worksthere/drift.json
worksthere receipt validate .worksthere/drift.json --repository examples/reproducibility-drift-python
```

POSIX shells can read the digest with Python:

```sh
digest=$(python -c 'import json; print(json.load(open(".worksthere/plan.json"))["digest"])')
worksthere experiment examples/reproducibility-drift-python --artifact reprocheck-demo-artifact.txt --approve-plan "$digest" --receipt .worksthere/drift.json
```

Without Docker or Podman, add `--local` to `plan`, `verify`, `experiment` or `run`. It is
short for `--backend host --allow-host-exec` and runs on this computer from a temporary
folder with an empty home. It has no network or filesystem isolation, so use it only for
projects you trust. `--approve` approves the
fresh operation in the current invocation; it does not bind a prior preview.
Changed source, permissions, argv, environment, criteria or image invalidate a
digest. Missing images require explicit installation and a new plan review.

## CI and exit codes

The compatible default is stable: 0 means the requested outcome passed and no
finding meets the threshold; 1 means policy findings, nonpassing verification,
drift, incomplete/blocked execution, or changed/invalid receipts; 2 means usage,
unsupported profile, malformed input or path error; 3 means internal error;
130 means interruption. `plan` returns 0 for a valid preview. Unapproved
`verify`/`experiment` previews return 1 with `outcome=plan_only` and zero runs.

`--detailed-exit-codes` on scan/verify/experiment/run preserves policy 1,
usage 2, internal 3, interruption 130 and adds verification failure 4, artifact
drift 5, incomplete evidence 6, blocked 7, timeout 8 and awaiting approval 9
(an unapproved preview no longer shares code 7 with infrastructure blocks).
The report includes `outcome`, `operational_exit_code`, and
`detailed_operational_exit_code`; policy findings are separately inspectable.

```sh
worksthere experiment . --artifact dist --approve --format json --output .worksthere/result.json --receipt .worksthere/receipt.json --detailed-exit-codes
worksthere receipt validate .worksthere/receipt.json --format json
```

CI approval should follow review of a trusted job's exact operation. Dependency
acquisition can run project lifecycle/build hooks. No network service, API key,
diffoscope, or interactive dependency is required for static/core usage.

## Troubleshooting

`doctor` shows installed executables. Use `docker info` separately to check the
daemon; `worksthere pull` installs a missing image. "not in git, so nobody else has it"
names files that only exist on this computer: run `git add` on them if others need them.
Local execution is never substituted for a container automatically. A missing root lockfile needs that lockfile or
an explicitly selected supported profile. Ambiguous roots/monorepos need the
actual package directory or a profile; nested lockfiles cannot authorize root
commands. Pip test dependencies must be explicit; uv does not synchronize during
verification. Missing output means select the path the real verification command
creates, or inspect its logs. Changed-source approval needs a fresh plan.

Keep generated evidence under root `.worksthere` or outside the target. Outputs
cannot overlap source, artifacts, redirected paths, or one another. A valid
receipt does not mean tests passed. A matching pair applies only to the recorded
selection and conditions.
