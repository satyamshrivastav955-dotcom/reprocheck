# Comparing two builds

`worksthere --twice` builds a project two times and says whether both builds gave the same files. For
most people that is enough.

This page is about the older tools behind it. They answer one question in detail: **do two builds of the
same source give the same bytes, and if not, what changed?** That matters to people who publish
programs and want others to be able to confirm them. A test can pass while the program it built
contains the time of day.

Nothing runs before you approve it. Two copies of one snapshot are built in containers of their own,
and the files that you select are compared.

```sh
worksthere plan .                                    # show the commands, run nothing
worksthere run . --mode experiment --artifact dist   # show, ask, build twice, compare
worksthere diff receipt.json                         # look at the differences again
```

| Command | Use it to | Runs the project's code? |
| --- | --- | --- |
| `scan PATH` | Read the files and list what makes builds differ | No |
| `profiles` | List the build tools it knows | No |
| `plan [PATH]` | See the commands, the image and the limits | No |
| `pull [PATH]` | Download the image of a plan | No |
| `run [PATH]` | See, approve, run and store the evidence in one go | After you agree, or with `--approve` |
| `verify PATH` | One build | Only with `--approve` |
| `experiment PATH --artifact PATH` | Two builds, and compare what you selected | Only with `--approve` |
| `diff RECEIPT` | Explain what differed | No |
| `receipt validate FILE`, `receipt compare FIRST SECOND` | Check or compare stored evidence | No |
| `export RECEIPT` | Write a report for other tools | No |
| `shell [PATH]` | A terminal session for all of this | Only after you agree |

Each has its own `--help`.

- [All commands](commands.md)
- [Which build tools, and your own commands](profiles.md)
- [A walk through an example](drift-demo.md)
- [Looking at differences](artifact-investigation.md)
- [Evidence files](receipt-format.md)
- [The checks of `scan`](checks.md)
- [The terminal session](terminal-guide.md) (needs `pip install "worksthere[terminal]"`)
- [Architecture](architecture.md) and [security](security.md)

## What a result means

Four different claims are kept separate. A positive result in one layer does
not imply a positive result in another:

| Layer | Question answered | Example values |
|---|---|---|
| Static assessment | What does the repository expose or omit? | `looks_correct`, `static_fail`; unsupported checks stay explicit |
| Verification run | Did a verification phase complete successfully? | `pass`, `fail`, `prepared`, `blocked`, `denied`, `timeout`, `canceled` |
| Experiment | Did both runs pass and all selected artifacts match? | Classification below; artifact equality is recorded separately |
| Receipt integrity | Does the supported receipt match its canonical hash? | `valid` or `invalid`—not a signature |

### Experiment classifications

| Result | What it establishes |
|---|---|
| `reproducible` | Both runs passed; every selected artifact matched under the recorded conditions. |
| `drift_detected` | Both runs passed; at least one selected artifact differed. |
| `pass_fail_disagreement` | One run passed and the other failed. |
| `both_failed` | Both runs reached verification and failed. |
| `infrastructure_failure` | Startup, acquisition, backend or timeout failure prevented a meaningful comparison. |
| `comparison_invalid` | The source or frozen comparison contract was inconsistent. |
| `incomplete` | Runs, selected artifacts or other required evidence was missing. |
| `plan_only` | Preview awaiting approval; no experiment executed. |

`comparison_valid: true` means the pair can be meaningfully compared, not that
it is reproducible. `artifacts_match` in the detailed terminal report corresponds to
`artifact_equal` in the experiment comparison data.

### Scores are not reproducibility percentages

- **`score / denominator`** summarizes static readiness, using the least
  optimistic applicable finding in each weighted group. Unsupported and
  not-applicable findings are excluded before weighting.
- **`coverage`** is the fraction of the 100-point model that applies to this
  repository—not test coverage or confidence in reproducibility.
- **`verified_score`** is separate execution evidence. Recognized test/build
  outcomes linked to `RC-CMD-001` can earn the **commands** group's 15 points;
  acquisition alone earns none. Failed, denied, missing or unlinked execution
  evidence earns no positive credit. On a static-only scan it is unavailable.

The verified denominator retains all statically applicable groups; unverified
groups remain zero and appear in limitations. Passing tests do not verify CI,
lockfiles, portability, environment documentation or repository hygiene, and do
not erase static findings. Command-execution credit can coexist with
`drift_detected`. JSON, Markdown, and `--verbose` retain separate scores and
group breakdowns; the default terminal report focuses on outcomes and next actions.
