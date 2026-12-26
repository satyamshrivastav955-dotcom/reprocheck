# Changelog

## 1.0.0

The first release. The project was called ReproCheck before and answered another question: whether two
builds give the same bytes. It now answers the one that most people have: **does this project work on
somebody else's computer?**

- One command checks a folder, a zip file or a link in a clean container and says WORKS, BROKEN or
  COULDN'T TELL.
- It takes only what other people get: the files that git tracks. It names what was left out.
- It finds the commands itself, in the GitHub workflow, the project's files or the README, and picks the
  language version that the project asks for.
- Python and notebooks, JavaScript and TypeScript, Go, Rust, Java, Kotlin, Scala, C, C++, C#, F#, PHP,
  Ruby, web pages, and seven more languages with their usual commands. A Dockerfile or `--run` for the
  rest.
- About 50 reasons for a failure, each with the line that causes it and the repair. Repairs are tried on
  the copy before they are shown.
- When a newer package broke a project, it finds out by going back to the packages of the day of the
  last commit.
- `worksthere fix` makes the changes, `log` shows everything that was printed, `ci` writes a GitHub
  workflow, `doctor` shows what is installed, `clean` deletes what was stored.
- `--local` for computers without a container engine. Docker and Podman are both supported.
- An MCP server for coding agents and a GitHub Action.
- `--json` with a [described form](schemas/check-v1.json).
- The older commands for comparing two builds are still there, with
  [their own pages](docs/compare/README.md).
- [A study](study/README.md) on three lists of 100 projects that were chosen at random, with every
  mistake. On the last list, all 41 WORKS and 18 of 31 BROKEN were right, and 28 got no answer.
