# What it explains

When a step fails, WorksThere compares the error with what it knows about the project: which
files git leaves out, what the dependency lists say, what the README tells people, and what
exists on PyPI and npm. If something fits, it names the cause, the place and the fix.

Then it **tries the fix** on its copy in the clean room, repeats the step and goes on. So one
run finds several causes, and a fix it shows has been tried. Your own files are not touched
until you run `worksthere fix`.

If nothing fits, you get the real error lines. There is no guessing.

## Three kinds of reasons

| Kind | Meaning | Verdict |
| --- | --- | --- |
| The project | Somebody who gets the project cannot run it, and nothing tells them why | **BROKEN** |
| A known step | The README or an example file already explains it | A note; the check does the step itself |
| The clean room | It has no camera, no graphics card, or the internet was down | **COULDN'T TELL** |

The second row matters: a project that needs an API key and says so in its README is not broken.

## The project is the reason

| Cause | What you see | The fix |
| --- | --- | --- |
| `not-committed` | app.py:1 imports helper, but helper.py is not in git. | `git add helper.py` |
| `undeclared` | app.py:2 imports cv2, but the project does not declare it. | Add opencv-python to requirements.txt. |
| `missing-file` | app.py:1 imports utils, which is not in the project. | Add the file, or say in the README where it comes from. |
| `run-first` | app.py:2 needs model.pkl, which train.py creates. | Say in the README that people start train.py first. |
| `generator` | It uses C++20, and CMake 3.28 and newer can build that with Ninja only, not with make. | `cmake -S . -B build -G Ninja` |
| `build-needs` | mmyolo needs torch while it is built, but does not say so, and pip builds it without. | `pip install torch` first, then `pip install --no-build-isolation ...` |
| `letter-case` | src/App.js uses ./components/Button, but the file is named button.js. | Write the name exactly as the file has it. |
| `own-path` | app.py:2 uses C:\Users\bob\data.csv, a folder on one person's computer. | Use a path that starts in the project's own folder. |
| `own-address` | launchSettings.json:17 listens on 192.168.1.20, an address in one person's network. | Listen on 0.0.0.0. |
| `windows-path` | LoadTests.cs:14 uses the path TestDocs\menu.xls, which only Windows understands. | Write / in paths. |
| `encoding` | Main.java is saved in an old Windows encoding, and Java reads UTF-8. | Save it as UTF-8 in your editor. |
| `own-computer-line` | requirements.txt:1 points to a file on the computer that wrote it. | `pip list --format=freeze > requirements.txt` |
| `variable` | app.py:2 needs the variable API_KEY, and nothing tells people to set it. | Add `API_KEY=` to .env.example. |
| `login` | app.py:9 needs a login at Google Cloud, and nothing tells people about it. | Say in the README which account people need. |
| `name-clash` | random.py has the same name as Python's own module, so Python loads the file instead. | `git mv random.py my_random.py` |
| `runtime-version` | app.py:4 uses cgi, which Python 3.13 removed. | `echo 3.12 > .python-version` |
| `system-package` | app.py:3 needs the program ffmpeg, and nothing tells people to install it. | Mention `sudo apt install ffmpeg` in the README. |
| `service` | It needs PostgreSQL on port 5432, and nothing tells people to start it. | Mention it, or add a compose.yml that starts it. |
| `language-data` | app.py:3 needs the spaCy model en_core_web_sm, and nothing tells people to download it. | Mention the download command in the README. |
| `lockfile` | go.sum does not match go.mod. | `go mod tidy` |
| `audit` | The script "build" in package.json runs npm audit, and that now fails because of axios. | `npm audit fix`, and run the audit in a workflow |
| `git-hooks` | web/package.json runs husky install, which fails in every folder that is not the top of the repository. | A newer husky, or a script that goes to the top first |
| `no-script` | package.json has no script named build:css. | Add it, or change the command that calls it. |
| `conflict` | old-table needs react ^16.8.0, but the project uses another. | Update the packages, or allow the difference in .npmrc. |
| `no-such-version` | requirements.txt:3 asks for numpy==1.16, which cannot be installed with Python 3.12. | Ask for a version that exists. |
| `old-cmake` | pyopenjtalk 0.3.4 is written for CMake 3.4 or older, and pip now builds it with CMake 4. | A newer version, or a setting that the README names |
| `http-repository` | pom.xml:12 downloads from http://…, and Maven 3.8.1 and newer refuse http. | Write https |
| `private-package` | It downloads git@github.com:shop/tools through SSH, which only works with your key. | Use the public address. |
| `dependency-changed` | NumPy 1.24 removed names such as np.float. | Add `numpy<1.24` to requirements.txt. |
| `compiler-messages` | 7 of 136 tests expect other words from the Rust compiler than Rust stable uses. | `TRYBUILD=overwrite cargo test`, or one fixed version of Rust |
| `wrong-name` | requirements.txt:2 asks for cv2, but the package is called opencv-python. | Write opencv-python instead of cv2. |
| `windows-only` | requirements.txt:2 asks for pywin32, which only exists for Windows. | `pywin32==306 ; sys_platform == "win32"` |
| `python-two` | app.py:4 is written for Python 2, which has been retired since 2020. | Convert the code, or say so in the README. |
| `compile-error` | main.go:7 does not compile: undefined: greet | |
| `crash` | A test ends the whole program: stack overflow. | |
| `secret-file` | app.py:4 needs credentials.json, which holds secrets and is rightly not in git. | Describe it in the README. |
| `outside` | app.py:4 needs ../shared/data.csv, which is outside the project. | Move it into the project. |
| `submodule` | vendor/json is a git submodule, which a plain git clone leaves empty. | Tell people to clone with `--recurse-submodules`. |
| `line-endings` | run.sh has Windows line endings, so Linux and macOS cannot run it. | A line in .gitattributes |
| `not-executable` | run.sh is not marked as a program, so Linux and macOS refuse to run it. | `git update-index --chmod=+x run.sh` |

If the project's own tests fail and none of these is the reason, the verdict is BROKEN too, and
you see which tests failed.

### Notebooks

| Cause | What you see | The fix |
| --- | --- | --- |
| `cell-order` | analysis.ipynb cell [3] uses df, which is only made later, in cell [7]. | Move the cell up, then restart and run all cells. |
| `missing-file` | analysis.ipynb cell [2] needs /content/drive/data.csv, which exists only in one person's Google Drive. | Add the file, or say where to get it. |
| `notebook-error` | analysis.ipynb cell [5] stops with ValueError: … | |

### Comparing two builds

| Cause | What you see |
| --- | --- |
| `not-reproducible` | It works, but every build gives different files. Only with `--twice`. |

## Known steps

- `variable`: the README or `.env.example` names the variable. Give it a value with
  `worksthere --env API_KEY=...`.
- `service`: a compose file or the README names the database. The check starts one itself.
- `not-installed`: only the README says which package to install. The check installs it.
- `other-list`: another requirements file of the project lists the package. The check installs it.
- `run-first` and `language-data`: the README tells people to do it first. The check does it.
- `browser`: Playwright downloads its browsers with a command of its own. The check runs it.
- `system-package`: a library such as libGL.so.1, which every Linux desktop has and a server does
  not. The check installs it and says so.
- `login`: the README says which account people need.
- `secret-file`: the README explains how to create the file.

If the check cannot do the step itself, for example because the tests need a real API key, the
verdict is COULDN'T TELL. When only the start of the program needs it, and everything installs,
the verdict is WORKS, with a note that says what was missing.

## The clean room is the reason

| Cause | Meaning |
| --- | --- |
| `network` | A download failed three times. |
| `memory`, `disk` | The container ran out of it. |
| `timeout` | A step took longer than 20 minutes. `--timeout` allows more. |
| `gpu`, `device`, `browser` | It needs hardware or a program that a container does not have. |
| `display` | It opens a window, and even a pretended screen did not help. |
| `docker` | It starts Docker containers itself. |
| `room-version` | The clean room has an older version of a system library than the project needs. |
| `large-files` | Some files are in Git LFS, and their content is not in this folder. For a link, the check downloads up to 300 MB of them. |
| `apple` | It uses MLX, which is made for Macs. The check tries it with the package for Linux. |
| `android`, `visual-studio`, `unsupported` | The tools for this kind of project are not available here. |
| `room` | The container could not be started. |
| `other-program` | It belongs to another program, such as Blender, ROS or a game. |
| `library` | CMake looks for a library that this check cannot install by its name. |
| `own-server` | The tests talk to a program on this computer that has to be started first. |
| `generated` | A step of the project makes a file, and the check did not run that step. |
| `missing-file` | The README tells people to download it first, such as a data set. |

These never count against the project.

## Problems it can see without running anything

Even when everything works, WorksThere points out things that fail for others. It does this
for your own projects, not for links:

- a path that exists on one person's computer only
- a variable that the code needs and nothing explains
- a file name that differs from the real one in capital letters
- two names that differ only in capital letters, which Windows and macOS cannot keep apart
- names that Windows does not allow, so that `git clone` fails there
- commands in the README or a workflow that do not exist, such as `npm run biuld`
- files that need Git LFS
- a committed `.env` that seems to hold real secrets

## Making the changes

```
worksthere fix
```

shows every change as a diff and asks before it writes. Changes that need a decision from you,
such as where a missing file is, stay as text.
