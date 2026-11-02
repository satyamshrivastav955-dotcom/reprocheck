# Artifact investigation and recheck

ReproCheck compares explicitly selected workspace-relative files or directories.
Paths are normalized, sorted and deduplicated. Absolute paths, parent traversal,
Windows drives/alternate streams, symlinks, junctions and special entries are
rejected. A manifest records sorted file paths, sizes, SHA-256, directory membership,
missing selections, errors, completeness and aggregate identity.

`artifacts-v2` includes empty subdirectory membership, but entirely empty selections
remain incomplete. File timestamps, permissions and ownership do not affect equality.
Changing directory membership or file bytes does. Unselected files are outside the
conclusion. Historic `artifacts-v1` omits directory membership and cannot silently
be compared as v2. Missing/unreadable/unsafe/partial evidence cannot match.

Collection limits: 10,000 entries, 256 MiB total bytes, 30 seconds checked between
operations. Slow filesystem calls cannot be preempted by these checks. Source
selection has its existing documented exclusions; generated receipts are allowed
only in root `.reprocheck` or outside the source.

## Explanations grounded in captured bytes

Text previews require UTF-8, no NUL, <=64 KiB/file and <=256 KiB total/run, and a
hash that still matches the manifest. Changed text gets up to 60 unified-diff
lines/4,000 characters. Valid JSON gets path-level differences, including array
indices and scalar type changes. Timestamp-related fields suggest a hypothesis,
not a proven cause. Line-ending/final-newline differences stay byte drift even
when the line diff is empty. Added/removed files and directories remain explicit.
Binary/large/missing previews retain hashes and sizes without invented explanations.

ZIP/wheel/JAR and TAR/gzip/bzip2/xz inspection compares member hashes, paths and
bounded text. Archive timestamp/mode/compression changes are labeled metadata;
outer archive bytes remain the comparison authority. No extraction or recursive
archive expansion occurs. Duplicate members, traversal, links, special entries,
encrypted ZIP, malformed formats and resource limits give incomplete explanations.
Archive inputs are <=8 MiB total/run, <=20 archives, <=1,000 entries/archive,
<=16 MiB expanded/archive, <=5 seconds/archive, <=30 seconds/run. ZIP high ratios
are rejected; LZMA dictionary memory is <=32 MiB. Raw archive contents are discarded.

At most 50 file/directory explanations are retained; experiments record total count
and truncation. Hash manifests remain available in JSON. All persisted text diffs
are heuristically redacted. Arbitrary unlabeled secrets cannot reliably be recognized;
select outputs suitable for local evidence or sharing. Full artifacts are not retained.

```sh
reprocheck diff .reprocheck/drift.json --format markdown --output .reprocheck/drift.md
reprocheck diff before-output after-output --artifact dist --format json
reprocheck diff first.bin second.bin --deep
```

`--deep` is an explicit optional host diffoscope operation: <=8 MiB regular files,
30-second timeout, 64 KiB output, conservative argv, shell=False. Missing tools
produce a useful unavailable result. Its parsers/helpers are not isolated by
ReproCheck; use a VM for adversarial material. Deeper external diagnostics do not
become proof that independent verification ran.

## Deliberate fix and recheck

Preserve the initial receipt, inspect the actual changed value, review the writer,
make a deliberate edit yourself, review a fresh plan, and run another experiment.
Then use `receipt compare BEFORE AFTER --format json`. Source changes are disclosed;
criteria, plan, backend, environment and image compatibility are checked. A result
changing from drift to selected match says the observed problem was absent in the
recheck. It does not establish causality or universal reproducibility. No automatic
source editing, repair patch application, or resume mechanism is implemented.

Reprotest is a complementary external tool for controlled environment variation.
ReproCheck currently repeats fixed recorded conditions rather than implementing a
variation matrix. Reproducible-build practices such as SOURCE_DATE_EPOCH and
stable ordering are candidate fixes to review when the captured evidence supports
them. Signing/provenance standards remain external requirements, not implied by
receipt integrity.

## Optional deep-analysis setup

Install diffoscope through your operating system's package manager where available.
A minimal Debian/Python environment needs native `libmagic1` and `libarchive13`
in addition to `pip install diffoscope`; missing native libraries produce an explicit
integration error. A real Linux smoke check used diffoscope 332 on two small text
files and reported the changed line. This does not validate every binary helper.
The adapter retains external diagnostics, including report-size warnings.
