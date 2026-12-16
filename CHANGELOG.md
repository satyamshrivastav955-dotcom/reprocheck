# Changelog

## Unreleased

- Renamed: the package, command, config file (`worksthere.toml`) and evidence folder (`.worksthere/`) are now `worksthere`. PyPI does not accept `reprocheck` because `repro-check` exists.
- Fixed: the clean workspace copied git-ignored files, including `.env`. It now holds only the files git tracks, or, outside git, the folder minus junk and secrets. `.env` is never copied. The plan names what was left out.
- Added: symlinks that stay inside the project are supported; ones that leave it stop the run.
- Added: container images follow the project's own version files instead of one fixed version per language.
- Added: Podman is used when Docker is not installed. Covered by unit tests only so far.
- Added: `--local` runs on this computer from a temporary folder with an empty home, for people without Docker or Podman.
- Fixed: `pip` in a local run no longer installs into your own Python.
- Fixed: on Windows, a program placed in the current folder (such as `docker.exe`) could run instead of the installed one.
- Fixed: suggested commands now repeat the project path and a profile chosen by hand, and a missing tool is named on the result screen.
- Changed: source fingerprints use `filesystem-v3`; older receipts still validate.
- Changed: the CPU-time stop for local runs on Linux and macOS is 3600 s (was 120 s), so slow builds are not reported as failures. The time limit per command is unchanged.
- Changed: `requires-python` is now `>=3.12` (was `>=3.12,<3.13`); `uv.lock` regenerated.
- Added: `docs/archive/ROADMAP.md`, `docs/DECISIONS.md`, `BENCHMARKS.md`.
