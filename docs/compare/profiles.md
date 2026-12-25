# Build tools it can compare

`worksthere profiles` lists them. Every plan can be seen before it runs.

## P0 support

| Area | Supported | Boundary |
|---|---|---|
| Python | Python 3.12 projects with `pyproject.toml`/`setup.py`; uv lockfile static checks | Other Python package managers are detected conservatively; only the explicit profiles are executable |
| Node.js/TypeScript | `package.json`, npm lockfile, TypeScript markers | pnpm and Yarn are detected but are not silently treated as npm verification |
| Operating system | Linux and Windows are supported and tested platforms | Windows/macOS execution behavior uses native path handling and cross-platform process adapters |
| Container | Docker, else Podman; the image follows the project's own version files (see below) | Podman is unit-tested only. The Docker daemon, kernel, image availability, resource flags, and image user are external prerequisites |
| Experiment | Supported Python and npm profiles with a two-run workflow with explicit artifact comparison | Docker is required for the isolated experiment; `--local` runs on this computer instead and is labelled as weaker. Drift keeps passing per-run results separate from the pair-level result |
| Other ecosystems | Reported as unsupported/partial markers | WorksThere does not guess commands or package-manager behavior |

### Cross-platform compatibility

The unit and verification test suite supports native Windows execution without requiring WSL. Process execution harnesses and stub launchers adapt to Windows batch/cmd conventions while enforcing POSIX path safety inside Docker containers.

The static engine is designed to remain useful without Docker, Node.js, or a
package registry. Verification is narrower and reports blocked or unsupported
phases explicitly.

## Which version runs

In a container the version comes from the project. The plan shows it and where it was found.

| Language | Read from | Without any of them |
|---|---|---|
| Python | `.python-version`, `.tool-versions`, `runtime.txt`, `requires-python` and similar | 3.12 |
| Node.js | `.nvmrc`, `.node-version`, `.tool-versions`, `engines` and similar | 22 |
| Go | `go.mod` | 1.27 |
| Java | the Maven or Gradle build's own Java setting, `.java-version` and similar | 21 |
| Rust | `rust-toolchain` files, applied by rustup itself | the image's stable |

With `--local` the installed version is used, and the plan says which one the project asked for.

## Python verification layouts

`python-uv` requires regular root-level `pyproject.toml` and `uv.lock`. It keeps
the locked `uv sync --locked` acquisition step and the existing pytest-based
verification when a `tests/` tree is discovered. It does not generate a lockfile
or silently use editable pip when the lockfile is absent. A project using another
dependency manager should review the explicit `python-pip-editable` profile.

`python-build` (explicit opt-in, never auto-selected) requires a regular root
`pyproject.toml` with a `[build-system]` table and plans a single
`uv build --out-dir dist` command with network enabled, because build requirements
are fetched at build time and `uv.lock` does not pin them. Wheel and sdist
comparison is covered by unit tests with a stand-in `uv`; it has **not** been
validated against a real Docker daemon or real build backends, and `setup.py`-only
projects are detected but not executable.

The editable-pip profile constructs its acquisition command from bounded static
metadata, without importing `setup.py` or executing any repository code:

- Root `requirements-dev.txt` and `requirements-test.txt` are installed with
  `-r` in the same command as `pip install -e .`.
- Declared `project.optional-dependencies` or legacy `setup.cfg` extras named
  `dev`, `development`, `test`, `tests`, or `testing` are selected as actual
  extras. Multiple selected extras and requirement files are combined into one
  pip invocation so the resolver can handle overlaps together.
- Local requirements `-r`/`-c` includes are bounded, acyclic, contained, and
  symlink-free. Constraints alone do not install pytest. URLs, local editable
  requirements, installer options, conditional-only runner declarations, and
  dynamic dependency metadata cannot establish a reliable test environment.
- PEP 735 `[dependency-groups]` are not distribution extras. Test/dev groups
  currently stop editable-pip planning with an actionable unsupported message;
  use supported requirements/extras, or the uv profile with a real lockfile.
  The profile does not assume that every image's pip supports `--group`.
- An unconditional declared pytest dependency establishes the conservative
  pytest default. Recognized pytest configuration without installable pytest
  stops planning instead of running a known-incomplete command.
- A literal `tox.ini` `[testenv]` command of
  `python -m unittest discover -s tests` selects the standard-library runner.
  Only allowlisted pytest/unittest command forms are interpreted; arbitrary tox
  commands are never executed by the planner. Tox dependencies can repeat
  already-acquired literal requirements/includes; unknown or unselected tox
  dependencies, extras, substitutions, or groups stop planning.
- Missing or conflicting test-environment evidence is a `ProfileError` (CLI
  input error, exit `2`) before any execution, even if `--approve` was supplied.
  A target without a discovered test directory has no test command planned,
  which is recorded as a limitation rather than proof of test success.

Successful acquisition without a verification command returns `prepared` and
`not_verified`. Root npm execution requires a regular root `package-lock.json`;
a nested lockfile cannot authorize root `npm ci`.

The optional terminal extra uses Rich and prompt_toolkit on Python 3.12. Shell
dispatch and real prompt input are exercised by virtual terminal tests. Interactive screen appearance still requires practical platform validation.
Real Docker Python/uv and editable-pip checks ran in this session; see the
[engineering report](../archive/reprocheck/engineering-report.md) for precise scope. macOS is untested.

For example, a supported target containing `requirements-dev.txt` with pytest
has this plan:

```text
phase=acquisition network=true argv=python -m pip install -e . -r requirements-dev.txt
phase=verification network=false argv=python -m pytest
```

All acquisition remains network-required. Verification networking remains
disabled by the Docker backend. Each Docker phase starts a fresh container, so
editable pip uses a trusted workspace-local Python user base: `PIP_USER=1` and
`PYTHONUSERBASE` points to `.worksthere-python` beneath the container workspace.
This preserves installed packages and editable metadata. Its `bin` directory is
first in a profile-controlled Linux `PATH`, so
installed console scripts are also available in verification. These controls
appear in the recorded command environment and environment fingerprint; host
paths and arbitrary installer environment overrides are not forwarded. This
depends on the image supporting Python user-site packages and does not promise
compatibility with arbitrary custom images.

Local runs (`--local`) neither isolate the process nor enforce network isolation. Pip
installs there go into a throwaway virtual environment instead of a user base. Installing unpinned
requirements can work, but it does not establish locked dependency resolution or
universal reproducibility.

## Your own commands

The `generic` profile takes its commands from a `worksthere.toml`:

```toml
[generic]
image = "gcc:14"              # has to be installed already; it is never downloaded
memory = "1g"                 # optional
artifacts = ["out/app"]       # files or folders to compare

[[generic.commands]]
argv = ["make", "all"]
phase = "verification"        # or "acquisition"
network = false               # acquisition: true, verification: false, if left out
purpose = "Build the project"
timeout_seconds = 600
env = { CC = "gcc" }
```

Use it with `worksthere plan . --profile generic`.
