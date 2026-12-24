# Languages

"Checked" means: our tests run small projects of this kind in real containers for every change,
healthy ones and broken ones.

| Language | Tools | Version from | Without one |
| --- | --- | --- | --- |
| Python | pip, uv, Poetry, PDM, Pipenv, Hatch, tox, conda files, plain scripts, Jupyter notebooks | `.python-version`, `.tool-versions`, `runtime.txt`, `requires-python`, the README | 3.12 |
| JavaScript, TypeScript | npm, pnpm, Yarn, Bun, Deno | `.nvmrc`, `.node-version`, `.tool-versions`, `engines`, the README | 22 |
| Go | modules, workspaces | `go.mod` | 1.27 |
| Rust | Cargo, workspaces | `rust-toolchain`, `rust-toolchain.toml` | stable |
| Java, Kotlin, Scala | Maven, Gradle, sbt, plain `.java` files | `.java-version`, `pom.xml`, the Gradle wrapper and build | 21 |
| C, C++ | CMake, Meson, Autotools, Make, or no build file at all | — | Ubuntu 24.04 |
| C#, F# | `dotnet` | `global.json`, the target framework | 10 |
| PHP | Composer, plain files | `composer.json` | 8.4 |
| Ruby | Bundler, Rake | `.ruby-version`, `Gemfile` | 3.4 |
| Web pages | HTML files and what they load | — | — |

Elixir, Dart, Swift, Haskell, Julia, Perl and Crystal work with the usual command of each language.
They are checked less than the languages above.

If a version turns out to be wrong, for example because a package says that it needs a newer Java,
the check starts again with the right one and tells you.

## Which commands run

The first of these that says something wins:

1. `--run` and the project's [`worksthere.toml`](commands.md#settings-of-a-project)
2. The job in `.github/workflows` that fits best. Steps that publish, upload or deploy are left out.
3. The project's own files, such as `package.json`, `pyproject.toml` or `CMakeLists.txt`
4. The commands in the README

If a workflow's commands fail for a reason that has to do with the workflow, the plan from the
project's files gets a chance too. `worksthere --dry-run` shows the plan without running it:
every command, and the file it came from.

## A project without tests

- A program is started. It passes if it ends well, or still runs after 15 seconds.
- Notebooks are run from the first cell to the last.
- A library is imported, in the way its own files import things.
- If there is nothing to start, all files are checked for errors that keep them from loading.

The answer always says what was done: "A fresh clone installs and starts. It has no tests."

## Several projects in one repository

If the top folder is a project, that project is checked. If not, up to four folders below it are,
such as a `backend` and a `frontend`. Projects that were left out are named, so that you can check
them with `worksthere path/to/part`.

## Services

PostgreSQL, MySQL, MariaDB, Redis, MongoDB, RabbitMQ, Memcached and Elasticsearch are started when
a compose file, a workflow or `worksthere.toml` names them. They answer on `localhost`, like on
your own computer.

## Not possible

| What | Why |
| --- | --- |
| iOS apps, macOS programs | They need a Mac |
| Android and Flutter apps | Their SDK needs a license that only you can accept, and several gigabytes |
| Projects that need a graphics card, a camera or a microphone | A container has none |
| Firmware and MicroPython modules for a board | A container is not a board |
| Python 2, when the README asks for it | It has been retired since 2020, and the images have Python 3 only |
| Programs for Windows only | The container runs Linux. The check says so, and does not call them broken. Console programs of Visual Studio are the exception: they are built with g++. |

All these end with COULDN'T TELL, not with BROKEN.
