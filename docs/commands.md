# Commands and options

```text
worksthere [TARGET ...] [OPTIONS]
```

A target is a folder, a `.zip` file or a link. Without one, the project in the current folder is
checked. Several targets give one line each and a table at the end.

| Target | What is checked |
| --- | --- |
| `.` or a folder in a git repository | The files that git tracks, with your current changes. New files count after `git add`. |
| A folder without git | The folder, without build output, installed packages and files that usually hold secrets |
| `homework.zip` | The files in the archive |
| `github.com/user/repo` | The newest commit. GitLab, Codeberg, Bitbucket and other git servers work too. |
| `https://github.com/user/repo/tree/v2/server` | One folder of one branch or tag |
| `https://github.com/user/repo/commit/1edf372...` | One commit |
| `https://github.com/user/repo/pull/12` | A pull request |

## Options

| Option | Meaning |
| --- | --- |
| `--run COMMAND` | Run this instead of the project's own tests. Installing still happens first. Can be given several times. |
| `--dry-run` | Show the image, the commands and where each comes from, and run nothing |
| `--local` | Run in an empty folder on this computer, not in a container. For your own projects only. |
| `--twice` | Build twice and say whether both builds gave the same files |
| `--env NAME=VALUE` | Set a variable that the project needs. Can be given several times. |
| `--timeout SECONDS` | Stop a step after this time. The default is 1200, which is 20 minutes. |
| `--yes`, `-y` | Do not ask before running somebody else's code |
| `--json` | Print the result as JSON. The form is described in [check-v1.json](../schemas/check-v1.json). |
| `--verbose`, `-v` | Show everything the commands print, while they run |
| `--plain` | No colors, no moving parts and only simple characters |
| `--no-cache` | Download everything again |
| `--help`, `-h` | Show the help |
| `--version`, `-V` | Show the version |

## Other commands

| Command | Meaning |
| --- | --- |
| `worksthere log [TARGET]` | Everything the last check printed. The logs of the last 30 projects are kept. |
| `worksthere fix [--yes]` | Shows the changes that the last check suggested as a diff, asks, and makes them |
| `worksthere ci` | Writes `.github/workflows/worksthere.yml` and prints a badge for the README |
| `worksthere doctor` | Says which container engine and which languages are installed here |
| `worksthere clean` | Deletes the stored results, the downloads and forgotten containers |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | WORKS: a fresh copy did everything that was tried |
| 1 | BROKEN: other people will see this fail |
| 2 | Wrong use, such as an unknown option or a folder that does not exist |
| 3 | COULDN'T TELL: the check cannot say. Do not read it as broken. |
| 130 | Stopped with Ctrl+C |

With several targets, the worst answer counts.

## Settings of a project

Most projects need none. When the check picks the wrong commands, put a `worksthere.toml` next to
your project files. It wins over everything else.

```toml
[check]
test = "make check"
packages = ["libpq-dev"]
services = ["postgres:16", "redis"]
env = { APP_MODE = "test" }
```

| Setting | Meaning |
| --- | --- |
| `install`, `build`, `test`, `start` | A command or a list of commands. A step that you do not set stays as it was found; if you set only one of `test` and `start`, the other one is not run. `start` passes when the program still runs after 15 seconds. |
| `image` | The container image, such as `ubuntu:24.04` |
| `language` | Which language it is, if a project has several: `python`, `node`, `go`, `rust`, `java`, `dotnet`, `c`, `php`, `ruby` |
| `packages` | Debian packages to install first |
| `prepare` | Commands that run as administrator before everything else |
| `services` | `postgres`, `mysql`, `mariadb`, `redis`, `mongo`, `rabbitmq`, `memcached` or `elasticsearch`, with a version if you like. They answer on `localhost`. |
| `env` | Variables. Do not put secrets here; use `--env`. |
| `timeout` | Seconds for each step |

## Variables

| Variable | Meaning |
| --- | --- |
| `WORKSTHERE_ENGINE` | `docker` or `podman`. Without it, Docker is used if it runs, else Podman. |
| `WORKSTHERE_HOME` | Where results and downloads are kept |
| `NO_COLOR` | No colors |

Without `WORKSTHERE_HOME`, results are in `%LOCALAPPDATA%\worksthere` on Windows,
`~/Library/Application Support/worksthere` on macOS and `~/.local/state/worksthere` on Linux.
Downloaded packages are in a container volume named `worksthere-cache`.
