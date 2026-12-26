# worksthere

**Does this project work on somebody else's computer?** One command tells you, and says what is missing.

[![CI](https://github.com/satyamshrivastav955-dotcom/worksthere/actions/workflows/ci.yml/badge.svg)](https://github.com/satyamshrivastav955-dotcom/worksthere/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/worksthere)](https://pypi.org/project/worksthere/)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

![worksthere finds a file that was never committed and a package that nobody declared, and repairs both](docs/demo.svg)

"It works on my machine" is true. Your machine has a file you forgot to commit, a package you
installed last year and a variable you set once. The person who clones your project has none of them.

`worksthere` takes only the files other people get. It installs, builds and tests them in an empty
container. Then it says **WORKS**, **BROKEN** or **COULDN'T TELL**. If something is missing, it
names the line, tries the repair on its own copy, and shows you the repair that worked.

There is nothing to configure, no account and no AI. Nothing about your project is sent anywhere.

## Start

You need [Docker](https://docs.docker.com/get-started/get-docker/) or
[Podman](https://podman.io/docs/installation), and git.

```sh
uvx worksthere                      # the project in this folder
uvx worksthere github.com/user/repo # somebody else's project
uvx worksthere homework.zip         # a zip file, or a folder full of them
```

[`uvx`](https://docs.astral.sh/uv/) runs it without installing it. To keep it:

| With | Command |
| --- | --- |
| uv | `uv tool install worksthere` |
| pipx or pip | `pipx install worksthere` or `pip install worksthere` (Python 3.12 or newer) |
| Homebrew | `brew tap satyamshrivastav955-dotcom/worksthere https://github.com/satyamshrivastav955-dotcom/worksthere`, then `brew install worksthere` |
| Scoop | `scoop install https://github.com/satyamshrivastav955-dotcom/worksthere/releases/latest/download/worksthere.json` |
| No Python | One file for Windows, macOS or Linux from the [latest release](https://github.com/satyamshrivastav955-dotcom/worksthere/releases/latest) |

No container engine? `worksthere --local` checks your own project in an empty folder on your
computer. That still finds missing files and undeclared packages, but not differences between systems.

## Who is it for

- **Students.** Check your homework before you hand it in. The grader has only what is in the zip.
- **Teachers.** `worksthere submissions/*.zip` gives one line for each student.
- **Developers.** Find out before the first issue says "cannot install". `worksthere ci` adds the
  check to GitHub, so that every push is tried on an empty computer.
- **Anyone who found a project online.** Learn whether it still runs before you spend an evening on it.
- **Coding agents.** An agent works in a folder full of files that nobody else has. The
  [MCP server](docs/agents.md) lets it check before it says "done".

## What it finds

It knows about 50 reasons why a project fails elsewhere. Some of them:

| What you see | What it suggests |
| --- | --- |
| app.py:3 imports helper, but helper.py is not in git. | `git add helper.py` |
| app.py:1 imports requests, but the project does not declare it. | Add requests to requirements.txt. |
| src/App.js uses ./components/Button, but the file is named button.js. | Write the name exactly as the file has it. |
| app.py:2 needs the variable API_KEY, and nothing tells people to set it. | Add `API_KEY=` to .env.example. |
| It needs PostgreSQL on port 5432, and nothing tells people to start it. | Mention it, or add a compose.yml. |
| analysis.ipynb cell [3] uses df, which is only made later, in cell [7]. | Move the cell up. |
| mcp 2 renamed mcp.server.fastmcp. | Add `mcp<2` to requirements.txt. |

`worksthere fix` makes these changes for you, after showing them. [All reasons](docs/causes.md)

Something your README already explains, such as an API key, does not count against the project.
And when nothing explains a failure, you see the real error, not a guess.

## Which projects

| | |
| --- | --- |
| Install, build and test | Python and notebooks, JavaScript and TypeScript, Go, Rust, Java, Kotlin and Scala, C and C++, C# and F#, PHP, Ruby |
| Also | Elixir, Dart, Swift, Haskell, Julia, Perl, Crystal, plain web pages |
| Anything else | A Dockerfile, or your own command: `worksthere --run "make test"` |

It takes the commands from your GitHub workflow, your project files and your README, in that order,
and always shows where a command came from. It reads the version of the language from your files
too, and starts PostgreSQL, Redis and other services when a project needs them.
[More about languages](docs/languages.md)

Not possible: iOS and Android apps, projects that need a graphics card, and programs for Windows only.

## How often is it right?

<!-- study:start -->
We chose 100 projects from GitHub at random, ran the tool on them once, and checked every answer
by hand:

| Answer | Projects | Right |
| --- | ---: | ---: |
| WORKS | 41 | 41 |
| BROKEN | 31 | 18 |
| COULDN'T TELL | 28 | |

So you can trust a WORKS: with two earlier rounds, 129 of 132 were right. A BROKEN is a strong hint,
so read the reason it gives. We worked on the mistakes afterwards, but these are the numbers from
before that. The method and every mistake are in [the study](study/README.md).
<!-- study:end -->

## Commands

| Command | What it does |
| --- | --- |
| `worksthere [folder, link or zip ...]` | Check projects |
| `worksthere log` | Show everything the last check printed |
| `worksthere fix` | Make the changes that the last check suggested |
| `worksthere ci` | Run the check on GitHub for every push, and get a badge |
| `worksthere doctor` | Show what is installed on this computer |
| `worksthere clean` | Delete what this tool stored |

`--dry-run` shows what would run, and runs nothing. `--json` is for scripts. The exit code is 0 for
WORKS, 1 for BROKEN and 3 for COULDN'T TELL. [All options](docs/commands.md)

## On GitHub

```yaml
- uses: actions/checkout@v7
- uses: satyamshrivastav955-dotcom/worksthere@v1
```

or let `worksthere ci` write the file. [About the action](docs/github-action.md)

## Is it safe?

Checking a project means running its code. That happens in a container that gets a copy of the
files, no access to your folders, and few rights. Your own files are only read. A `.env` that is not
committed never leaves your computer. Somebody else's project never runs outside a container, and
the tool asks you first. A container is a strong fence, but not a perfect one: do not use this to
study malware. [How it protects you](docs/security.md)

## More

[How it works](docs/how-it-works.md) ·
[Compare two builds byte by byte](docs/compare/README.md) ·
[Changes](CHANGELOG.md) ·
[Contributing](CONTRIBUTING.md) ·
[MIT license](LICENSE)
