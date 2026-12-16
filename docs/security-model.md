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

The executor applies:

- `shell=False` and argument arrays;
- a fresh, allow-listed environment with likely credentials omitted;
- bounded stdout/stderr and redaction before receipt persistence;
- process-group termination on timeout;
- cancellation signals and bounded cleanup of owned Docker containers via cidfiles;
- temporary regular-file-only workspaces with symlink rejection;
- best-effort CPU/address-space limits on Unix;
- Docker `--network none` for non-acquisition commands when Docker is available;
- Docker capability dropping, `no-new-privileges`, CPU/memory/process limits, and
  a bounded `/tmp` tmpfs when the daemon supports those options.

Docker is not a complete sandbox. The Docker daemon, host kernel, container
runtime, image, resource configuration, and dependency acquisition phase remain
in the trust boundary. Host execution is blocked unless both `--backend host` and
`--allow-host-exec` are explicit, and its residual risk is recorded in the
receipt. The backend does not force a universal non-root UID because package
acquisition and project workspaces have incompatible ownership requirements
across images; it does not claim non-root isolation. If Docker is unavailable,
WorksThere returns `NOT_VERIFIED` rather than claiming an isolated pass.

Never use WorksThere to run a repository that has access to credentials or a
production Docker socket. Review every proposed command and receipt limitation.

## Independent experiments

The experiment workflow captures the source once before either run and materializes
two separate workspaces from that snapshot. It rejects symlinks and source changes
that make the captured manifest inconsistent. Each run gets separate disposable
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
