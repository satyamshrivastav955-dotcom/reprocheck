# How it protects you

Checking a project means running its code, and the code of every package it installs. This page says
what stands between that code and you, and what does not.

## Your files

- Your project is only read. The check works on a copy inside a container; your folders are not
  mounted. Only `worksthere fix` writes to your project, after showing you the change.
- A `.env` that git does not track is **never** copied, so your keys stay where they are. The check
  tells you that it left it out. A committed `.env` is copied, because other people get it too,
  unless it looks like it holds real secrets. Then the check leaves it out and warns you.
- In a folder without git, files that usually hold secrets are left out as well: `.env`,
  SSH keys, `.netrc`, `.pypirc`, `.git-credentials` and `credentials.json`.
- Results stay on your computer. There is no account, no telemetry and no server of ours.
- The log holds what the project's commands printed, word for word. If they print a key, it is in the
  log. Look at a log before you publish it.

## The container

| What | How |
| --- | --- |
| User | The project's commands run as an ordinary user. Only installing Debian packages runs as root inside the container. |
| Rights | All Linux capabilities are removed, except the few that installing packages needs, and `no-new-privileges` is set |
| Limits | Memory, number of processes and time |
| Your folders | None. A cache volume for downloaded packages is shared between checks. |
| Your Docker | The container cannot reach the Docker socket |
| Afterwards | The container is removed, also after Ctrl+C. `worksthere clean` finds forgotten ones. |

**The project can use the internet**, because installing packages needs it. It could also talk to
other devices in your network.

**Containers share the kernel of your computer** (on Windows and macOS: of a small virtual machine).
A container keeps honest mistakes and most bad code away from you. It is not made for malware. If you
do not trust a project at all, check it on a computer or virtual machine that you can throw away, or
on GitHub with [the action](github-action.md).

**The package cache is shared between checks.** A bad project could put a changed package there. After
checking a project that you do not trust, use `worksthere clean`, or check it with `--no-cache`.

## Somebody else's project

For a link the tool asks before it runs anything. It never runs a link on your
computer directly: without Docker or Podman it refuses.

`--yes` skips the question. Use it in scripts and on computers without anything to lose.

## Without a container

`--local` is for your own projects. The commands run as you, in an empty temporary folder with an
empty home folder and few variables. They can still read and change everything you can. The tool never
starts a program or a notebook this way; it installs, builds, runs tests and checks imports.

## Found a problem?

Please do not open a public issue for a security problem. Use
[a private report](https://github.com/satyamshrivastav955-dotcom/worksthere/security/advisories/new).
