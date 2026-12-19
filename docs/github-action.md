# The check on GitHub

`worksthere ci` writes this file for you:

```yaml
name: works there

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: satyamshrivastav955-dotcom/worksthere@v1
```

Your other workflows run on a computer that somebody prepared for them, step by step. This one gets
nothing but your repository, like a person who has just cloned it. It fails when that person would be
stuck. The summary of the run says why.

The command also prints a badge for your README:

```markdown
[![works there](https://github.com/you/project/actions/workflows/worksthere.yml/badge.svg)](https://github.com/you/project/actions/workflows/worksthere.yml)
```

## Settings

| Input | Meaning | Default |
| --- | --- | --- |
| `folder` | The project's folder in the repository | `.` |
| `run` | Your own test commands, one per line | what the check finds |
| `options` | More [options](commands.md#options), such as `--timeout 3000 --twice` | |
| `strict` | `true`: fail as well when the check cannot tell | `false` |
| `version` | A version from PyPI, such as `1.0.0` | the one of the action |

| Output | Meaning |
| --- | --- |
| `verdict` | `works`, `broken` or `unknown` |

COULDN'T TELL gives a warning, not a failure, because it often means that a download failed.

The action needs a Linux runner, because the check needs Docker. It needs no secrets. If your tests
need a key, give the project a test key with `options: --env NAME=value`, not a real one: pull requests
from other people run with the same settings.

## Comparing two builds

The action in [`compare/`](../compare/action.yml) answers another question: do two builds of the same
source give the same bytes? See [comparing two builds](compare/README.md).
