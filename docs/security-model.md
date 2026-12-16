# Security model

WorksThere has two intentionally different trust boundaries.

The [terminal workspace](terminal-guide.md) uses the same boundaries. Guided
`run` shows a captured plan before confirmation; changed source or reviewed
execution settings require a new review. Scripted execution requires `--approve`.
Host confirmation additionally acknowledges execution on the local machine.

## Static scan

`worksthere scan` is read-only. It does not execute README commands, package
scripts, CI workflows, Dockerfiles, build backends, or dependency installers.
Filesystem traversal does not follow repository symlinks. Files are opened with
bounded reads and path-containment checks where the platform supports them.

Static scanning can still be exposed to malformed files and denial-of-service
inputs. It is not a complete malware, secret, or vulnerability scanner.

## Verification

`worksthere verify` prints an allow-listed argv plan before any command runs. No
command runs unless `--approve` is supplied. The command planner does not turn
arbitrary README text into shell code.

Dependency acquisition is a separate network-enabled phase because package
managers and build backends can execute lifecycle hooks. Later verification
commands are requested with networking disabled when the Docker backend is used.

### What enters the workspace

A run sees what another person would receive, not everything in the folder.

- In a git project: the files git tracks, with their current content. Files that git
  ignores or does not know yet stay out, and the plan names them.
- Outside git: the folder, minus dependency folders, build output, caches and files that
  usually hold secrets (`.env` and its variants except templates, `.envrc`, `.netrc`,
  `.pypirc`, `.git-credentials`, `credentials.json` and SSH private keys).
- `.env` is never copied, even when it is committed. The first install step has network
  access, so a copied `.env` could leave the computer.
- Symlinks that stay inside the project are kept (as copies on Windows). A link that is
  absolute or leaves the project stops the run.

Git is called with its file-monitor hook turned off and `GIT_*` variables removed, so a
repository's own settings cannot start a program.

The executor applies:

- `shell=False` and argument arrays;
- a fresh, allow-listed environment with likely credentials omitted;
- bounded stdout/stderr and redaction before receipt persistence;
- process-group termination on timeout;
- cancellation signals and bounded cleanup of owned Docker containers via cidfiles;
- temporary workspaces built from the selection above;
- on Windows, a setting that stops a program lying in the current folder, such as a
  planted `docker.exe`, from running instead of the installed one;
- best-effort CPU/address-space limits on Unix;
- Docker or Podman `--network none` for non-acquisition commands;
- Docker capability dropping, `no-new-privileges`, CPU/memory/process limits, and
  a bounded `/tmp` tmpfs when the daemon supports those options.

Docker is not a complete sandbox. The Docker daemon, host kernel, container
runtime, image, resource configuration, and dependency acquisition phase remain
in the trust boundary. Host execution is blocked unless `--local` (or both
`--backend host` and `--allow-host-exec`) is explicit, and its residual risk is recorded
in the receipt. The backend does not force a universal non-root UID because package
acquisition and project workspaces have incompatible ownership requirements
across images; it does not claim non-root isolation. If neither Docker nor Podman is
available, WorksThere returns `NOT_VERIFIED` rather than claiming an isolated pass.

Podman follows Docker's rules, with SELinux labelling turned off for the container so
that it can read the workspace. Podman support is covered by unit tests only; it has not
been run against a real Podman yet.

### Local runs

`--local` runs the project's commands on this computer. It is for your own projects:
the commands can read and change anything you can.

Each run gets an empty temporary home folder, the allow-listed environment, and a `PATH`
without the project's own tools or an active virtual environment. `pip` installs go into
a throwaway virtual environment. Installed toolchains (rustup, uv, pyenv, Volta, mise,
asdf) are still used from their normal place, and a tool such as `uv` or `rustup` may add
a language version there if the project asks for one you do not have.

A local run catches missing files and undeclared dependencies. It cannot catch
differences in operating system, installed tools or system libraries, and it says so in
the result and the receipt.

Never use WorksThere to run a repository that has access to credentials or a
production Docker socket. Review every proposed command and receipt limitation.

## Independent experiments

The experiment workflow captures the source once before either run and materializes
two separate workspaces from that snapshot. It rejects source changes that make the
captured manifest inconsistent. Each run gets separate disposable
containers and writable state; dependency caches are not shared.

Artifact comparison accepts only explicit workspace-relative paths. Absolute paths,
parent traversal, symlinks, and non-regular entries are rejected. Artifact hashes
and bounded redacted command evidence are stored in the receipt. A passing test with
a different selected artifact is reported as drift, while missing or incomplete
evidence is reported as incomplete rather than as a pass.

Experiment reports expose Run A and Run B outcomes independently from the
pair-level classification. Therefore `drift_detected` can legitimately contain
two `verified_pass` runs: the verification commands passed, but the selected
artifact evidence did not match. The process exits nonzero for that negative
reproducibility conclusion without relabeling either run as a test failure.

Text artifact previews and JSON changed-field explanations are bounded and
redacted before receipt persistence. Redaction is heuristic, not complete secret
detection. Selected output should be appropriate to retain locally or share.
Collection rejects redirected paths and limits entries, read bytes, and elapsed
time checked between filesystem operations; it cannot interrupt a stalled read.
Terminal display strips control sequences while structured JSON preserves evidence.

Root `.worksthere` stores local run evidence and prompt history. Its safe-path
checks reject symlinks/junctions in tool-owned paths, but hostile concurrent
filesystem mutation is not a complete isolation boundary. Host execution remains
able to modify host state. Evidence history is local and unsigned.

## Archive and evidence boundaries

ZIP/wheel/JAR and TAR/gzip/bzip2/xz inspection never extracts or recursively opens
nested archives. Links, traversal, duplicate members, encryption, oversized inputs
and decompression budgets produce an explicit incomplete explanation. LZMA has a
memory limit. Outer file bytes still determine equality; archive metadata merely
explains drift. Bounds are checked between operations and do not preempt stalled
filesystem calls. Optional diffoscope processes explicit <=8 MiB regular inputs on
the host for <=30 seconds; its helpers remain trusted external programs.

Docker executes an already installed immutable image ID when measured and never
implicitly pulls. Image identity covers bytes/OS/architecture, not authenticated
provenance or runtime behavior. Docker still uses the image user and writable
container root filesystem. Stronger hostile-code isolation requires a separately
managed VM or comparable boundary. Host mode has no disk/network isolation.

Receipt v2 protects timestamps; legacy v1 retains its historical weaker policy.
Redaction handles common credential patterns, bearer tokens and partial private
keys, but cannot identify arbitrary unlabeled secrets. Prompt history omits recognized
credentials and limits reads/writes to 1 MiB; existing history is not rewritten. Input
history and selected artifact paths may contain sensitive input; do not enter credentials or select
sensitive outputs. Raw artifacts are discarded, bounded redacted diffs are retained.
