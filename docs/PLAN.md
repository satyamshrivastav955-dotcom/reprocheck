# Plan: finish and publish

Written 2026-12-24, on branch `worksthere-v1`. This replaces `archive/ROADMAP.md`. The plan stays as it was
written; this table says what became of it.

| Phase | State |
|---|---|
| 0 Protect the work | Done |
| 1 Honest clean room | Done, on Docker and Podman |
| 2 One command and the new look | Done |
| 3 Languages and diagnosis | Done; every language and cause is tried in real containers for every change |
| 4 Prove it | Done, with one goal missed: in the last of three rounds no WORKS was wrong, but 72 of 100 got an answer and not 80. See [the study](../study/README.md). |
| 5 Publish | Prepared as version 1.0.0. The first release needs the owner's accounts, see [releasing](releasing.md). |
| 6 Later | Done: zip files, MCP server, badge, `worksthere fix` |

The measurements in section 2 describe the version before phase 1.

## 1. The decision

Change the main question the tool answers.

| | Question | Who cares |
|---|---|---|
| Today | Do two builds produce byte-identical files? | Distro and supply-chain specialists, who already have reprotest and diffoscope |
| Proposed | **Will this repo work on someone else's machine? If not, what exactly is missing?** | Anyone who shares code: students, maintainers, teams, coding agents |

One command, any repo, no config:

```
worksthere                      # check the project in this folder
worksthere github.com/user/repo # check someone else's
```

It takes only what a stranger would receive, installs, builds and tests it in an empty
environment, then says **works**, **broken** (with the cause and the fix) or **couldn't tell**.

The two-build comparison stays as `--twice`. The existing engine is reused, not thrown away.

## 2. Evidence

### The problem is common

- More than 38% of builds failed across 7,200+ open-source Java projects ([Sulír & Porubän](https://arxiv.org/abs/1712.01024)).
- Only 68.3% of 300 projects written by coding agents ran in a clean environment ([Vangala et al.](https://arxiv.org/abs/2512.22387)).
- About 24% of Jupyter notebooks ran without errors (Pimentel et al. 2019, read via [a later paper](https://arxiv.org/html/2603.22726v1), not the original).

### Nobody owns the answer yet

Stars checked 2026-12-24.

| Tool | Stars | What it does | What it leaves open |
|---|---|---|---|
| [act](https://github.com/nektos/act) | 73,001 | Runs GitHub Actions locally | Needs a workflow to exist; no diagnosis of missing files |
| [Nixpacks](https://github.com/railwayapp/nixpacks) / [Railpack](https://github.com/railwayapp/railpack) | 3,559 / 1,313 | Turn source into a container image | Aimed at deploying, not at checking a clean clone |
| [repo2docker](https://github.com/jupyterhub/repo2docker) | 1,742 | Turns repos into Jupyter images | Notebook and research focus |
| [OSS Rebuild](https://github.com/google/oss-rebuild) | 726 | Rebuilds published packages | Registry packages, not your repo |
| [freshclone](https://github.com/ergishasani/freshclone) | 3 | Runs README setup steps in Docker | Node and Python; needs README markers and a config file |
| [cleanclone](https://github.com/HoneyTyagii/cleanclone) | 0 | Checks Node README instructions | Single npm packages only |
| [repro-check](https://github.com/nelsonjordanme/repro-check) | 0 | Repairs old research scripts | Python, R and notebooks only |

The last three show that others see the same gap. None combines many languages, zero config
and real execution. That combination is the opening, and it will not stay open forever.

### Where the current version stands

Measured on this checkout, 2026-12-24.

| Finding | Detail |
|---|---|
| Code quality is good | Test suite passes (Docker tests skipped), ruff and strict mypy clean |
| **The clean room is not clean** | A git-ignored `helper.py` and `.env` were both copied into the workspace. The tool would pass a project that breaks for everyone else |
| **`.env` exposure** | The same copy is mounted in Docker, where the install step has network access (`executor.py:649`, `:906`) |
| Few repos accepted | 50 of 182 (27%) popular repos: one profile detected and no symlinks. Python: 0 of 14 |
| Symlinks refused | 46 of 182 repos (25%) contain at least one |
| Fixed runtime versions | Always Python 3.12, Node 22, JDK 21, whatever the project asks for |
| Useless without Docker | It suggests `docker pull` even when Docker is not installed |
| Too many steps | plan, pull, approve, run; 12 subcommands |
| Slow start | About 0.6 s for `--version`; Python itself takes 0.13 s |
| Name is blocked | PyPI treats `reprocheck` as identical to the existing `repro-check` |
| Unsaved work | 12 changed and 73 new files are uncommitted since early November |

Method for the repo figures: 14 recently updated repos with 500-5,000 stars in each of 13
languages, read from GitHub file listings. Nothing was cloned or built. It measures
**recognition, not success**. Wider rules (section 4) would recognise 158 of 182 (87%), and
167 (92%) have GitHub workflows to learn commands from.

## 3. What it looks like

Rules: one screen, answer first, one next step. Colour never carries meaning alone. Live
progress only in a real terminal; plain lines in CI. Results go to stdout, progress to stderr.

Broken project:

```
worksthere  my-app                                     Python 3.11 · pip

  ✓ copy       14 committed files                              0.1s
  ✓ install    requirements.txt, 23 packages                   6.2s
  ✗ test       pytest                                          1.4s

  BROKEN  Works here, fails for everyone else.

  app.py:1 imports helper, but helper.py is not in git.
  .gitignore line 1 excludes it.

  Fix     git add -f helper.py
  Log     worksthere log
```

Working project:

```
worksthere  api-server                                 Go 1.25 · modules

  ✓ copy       212 committed files                             0.2s
  ✓ install    go mod download                                 4.8s
  ✓ build      go build ./...                                 11.0s
  ✓ test       go test ./...   148 passed                      9.3s

  WORKS  A fresh clone installs, builds and passes its tests.

  Next    worksthere ci     run this on every push
```

These are mockups, not captured output.

Visible commands: `check` (the default), `log`, `ci`, `doctor`. Existing advanced commands stay
available but leave the main help screen. `--json` serves scripts and agents.

## 4. How it works

1. **Copy what a stranger gets.** Files tracked by git, never `.env`. Outside git, the folder
   minus known junk and secrets. Keep symlinks that stay inside the repo; refuse those that escape.
2. **Work out the commands**, in this order: the project's own config, its GitHub workflow,
   its manifests. Always show where a command came from.
3. **Pick the right version** from `.python-version`, `.nvmrc`, `engines`, `go.mod`,
   `rust-toolchain` and similar.
4. **Run it.**
   - Docker or Podman: the default when present.
   - Neither installed: your own project can run in a temporary folder with an empty home and
     minimal environment. This is labelled as weaker, because it cannot catch OS differences.
   - Someone else's repo: container only, after one confirmation.
5. **Explain the failure** by matching the log against facts we hold, such as the list of
   ignored files. No match means showing the real error, never a guess.

### Causes to diagnose first

File not committed · dependency not declared · environment variable missing · wrong runtime
version · filename case differs (works on Windows, fails on Linux) · absolute path from your
machine · system library missing · database or service needed · lockfile out of date · script
not defined.

### Languages

| Level | Languages | Promise |
|---|---|---|
| 1 | Python, JavaScript/TypeScript, Go, Rust, Java/Kotlin | Install, build, test; covered by our CI |
| 2 | C/C++, C#, PHP, Ruby | Same for standard layouts |
| 3 | Anything else | A Dockerfile, or `worksthere --run "make test"` |

Not promised: iOS, Android SDK, GPU projects. "Every language" is true only through level 3.

## 5. Phases

Each phase ends with something usable.

**0. Protect the work.** Commit the existing changes on a branch. Rename the package and command.
Archive the three overlapping plan docs. *Done when CI is green under the new name.*

**1. Make the clean room honest.** Git-only copy, `.env` never copied, symlinks, version selection,
Podman, no-Docker mode. *Done when a test proves an uncommitted file causes a failure, and another
proves `.env` never enters the workspace.*

**2. One command and the new look.** Default `check`, GitHub URLs, the screens above, start-up
under 0.3 s, download cache. *Done when a new user gets a verdict with one command and no docs.*

**3. Languages and diagnosis.** Level 1 then level 2; the ten causes, each with a broken example
project as its test. *Done when every cause is detected in its example and stays silent on a healthy one.*

**4. Prove it.** Run on 100 real repos chosen before building any. Hand-check the verdicts.
*Done when no hand-checked "works" is wrong and at least 80% get a definite verdict. Publish the misses too.*

**5. Publish.** See below.

**6. Later.** `.zip` input for student submissions, MCP tool for agents (server already exists),
README badge, suggested patches.

## 6. Publishing

| Channel | Why |
|---|---|
| PyPI, via trusted publishing from GitHub Actions; TestPyPI first | `uvx worksthere` runs without installing |
| Standalone Windows, macOS and Linux builds on GitHub Releases | People without Python |
| GitHub Action on the Marketplace | `action.yml` already exists and needs the new name |
| Homebrew and Scoop | After the first stable release |
| One-page site on GitHub Pages, recorded terminal demo in the README | The demo is the pitch |

It is a command-line tool, so there is no server to deploy or pay for.

Name: `worksthere` was free on PyPI and npm with no GitHub repo of that name on 2026-12-24.
Only the first upload actually secures it.

## 7. Risks

- **Setup is hard to automate.** In one 200-repo Python comparison the best agent built 81% and
  Claude Code 71.5% ([paper](https://arxiv.org/html/2609.33429)). "Couldn't tell" must be a
  first-class answer, and must never be reported as "broken".
- **False alarms destroy trust.** Phase 4 comes before publishing for this reason.
- **Running strangers' code is dangerous.** Containers reduce the risk; they do not remove it.
- **Scope.** If time runs short, cut level 2 languages before cutting diagnosis or proof.

## 8. Not doing

A hosted service, accounts, an AI requirement, a readiness score out of 100, or a rewrite in Go
or Rust. Rewriting would discard a tested engine to save under half a second.
