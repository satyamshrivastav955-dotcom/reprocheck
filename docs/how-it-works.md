# How it works

```text
   your folder, a zip or a link
              │
   1  take   only the files that other people get
              │
   2  plan   image, version, commands: from a workflow, the project's files or the README
              │
   3  run    in an empty container: install, build, test or start
              │         │
              │         └── it fails ──▶ 4  explain ──▶ 5  repair the copy ──▶ run it again
              │
   6  say    WORKS, BROKEN or COULDN'T TELL
```

**1. Take.** In a git repository these are the files git tracks. The check knows about the others
too: that is how it can say "helper.py is there, but it is not in git". Those files stay outside.

**2. Plan.** See [which commands run](languages.md#which-commands-run). Every command in the plan
has a source, which `--dry-run` shows.

**3. Run.** The files go into a fresh container as an ordinary user with an empty home folder.
Downloads are cached between checks, installed packages are not.

**4. Explain.** The output is compared with facts, not with patterns alone. For
`No module named 'helper'` the check looks whether `helper.py` exists, which `.gitignore` line
excludes it, whether a file has the same name in capital letters, whether PyPI has such a package
and whether the project declares it. Only then does it name [a cause](causes.md).

**5. Repair.** The suggested change is made to the copy in the container, and the step runs again.
So a suggestion that you see has been tried, and one check finds several problems, not only the
first one. Your own files are not touched.

If nothing explains a failure, the check goes back in time: it installs the packages as they were on
the day of the last commit. If the project works then, a newer package broke it, and you see which
packages changed.

**6. Say.**

| Answer | When |
| --- | --- |
| **WORKS** | Everything that was tried passed, and the project did not need a repair that nobody tells people about |
| **BROKEN** | People who follow the README will see this fail. If the repairs helped, the answer says so. |
| **COULDN'T TELL** | The reason lies in the container, in the internet, or in something only you have, such as an API key |

The last answer is important. A tool that calls a project broken because a download failed would
soon be ignored.

## What it cannot see

- **It is as good as your tests.** Without tests, WORKS means that the project installs and starts.
- **It runs Linux.** A mistake that only Windows shows is found only if it can be seen in the files,
  such as two names that differ in capital letters.
- **The images have common libraries.** The images are the official ones for each language. They
  come with a compiler and libraries such as libssl, so the check may not notice that a project
  forgets to mention one of those.
- **It cannot judge a data set, a model or a paid service** that only you have.

## The code

| Module in `src/worksthere/trial/` | Task |
| --- | --- |
| `targets`, `tree`, `remote`, `archive`, `gitcopy` | Take the files |
| `planner`, `workflow`, `readme`, `languages/`, `notebooks` | Make the plan |
| `rooms`, `localtools` | Containers and the empty folder of `--local` |
| `runner` | Run, repair, repeat, judge |
| `causes`, `packages`, `changes`, `cells`, `missing`, `facts`, `system` | Explain |
| `review` | Look for problems without running anything |
| `past`, `twice` | Packages of another day, and two builds |
| `screen`, `report`, `store` | Show and keep the result |
| `command`, `fix`, `extras` | The commands |

The rest of `src/worksthere/` belongs to the tools that
[compare two builds in detail](compare/README.md). Decisions are in [DECISIONS.md](DECISIONS.md).
