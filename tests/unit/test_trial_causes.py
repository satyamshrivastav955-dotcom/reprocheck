"""Every cause is recognised from real messages, and healthy projects stay silent."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from worksthere.trial.causes import essence, failed_tests, respelled
from worksthere.trial.facts import Facts
from worksthere.trial.tree import FolderTree

from .trial_projects import explain, make_repo

PY = {"requirements.txt": "flask==3.0.0\npytest\n", "app.py": "import helper\n", "test_app.py": ""}
JS = {
    "package.json": '{"name": "shop", "scripts": {"test": "jest"}, "dependencies": {"react": "1"}}',
    "src/App.js": "import Button from './components/Button'\n",
    "src/components/button.js": "",
}


@dataclass
class Case:
    files: dict[str, str]
    output: str
    id: str
    headline: str
    fix: str | None = None
    step: str = "test"
    command: str = ""
    left_out: tuple[str, ...] = ()
    executable: tuple[str, ...] = ()
    submodules: tuple[str, ...] = ()
    fault: str = "project"
    details: tuple[str, ...] | None = None
    options: dict[str, object] = field(default_factory=dict)


TRACE = 'Traceback (most recent call last):\n  File "$PROJECT/{file}", line {line}, in <module>\n'

CASES = {
    # 1. a file that was not committed
    "python module left out": Case(
        PY,
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'helper'",
        "not-committed",
        "app.py:1 imports helper, but helper.py is not in git.",
        "git add helper.py",
        left_out=("helper.py",),
        details=("It exists on this computer only.",),
    ),
    "python package left out": Case(
        PY,
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'helper.text'",
        "not-committed",
        "app.py:1 imports helper.text, but helper is not in git.",
        "git add helper",
        left_out=("helper/",),
    ),
    "data file left out": Case(
        PY,
        TRACE.format(file="app.py", line=3)
        + "FileNotFoundError: [Errno 2] No such file or directory: 'data/input.csv'",
        "not-committed",
        "app.py:3 uses data/input.csv, which is not in git.",
        "git add data/input.csv",
        left_out=("data/input.csv",),
    ),
    "node module left out": Case(
        JS,
        "FAIL src/App.test.js\n  Cannot find module './api' from 'src/App.js'\n",
        "not-committed",
        "src/App.js imports ./api, but src/api.js is not in git.",
        "git add src/api.js",
        left_out=("src/api.js",),
    ),
    "node module in the letter case of Windows": Case(
        {
            "package.json": '{"name": "calc", "scripts": {"test": "node --test"}}',
            "calc.js": "",
            "test/calc.test.js": "",
        },
        "TAP version 13\n# node:internal/modules/cjs/loader:1430\n#   throw err;\n#   ^\n"
        "# Error: Cannot find module '../Calc'\n# Require stack:\n"
        "# - $PROJECT/test/calc.test.js\n"
        "#     at Function._resolveFilename (node:internal/modules/cjs/loader:1430:15)\n"
        "#     at require (node:internal/modules/helpers:147:16)\n"
        "#     at Object.<anonymous> ($PROJECT/test/calc.test.js:3:17)\n"
        "# Subtest: test/calc.test.js\nnot ok 1 - test/calc.test.js\n"
        "# tests 1\n# pass 0\n# fail 1\n",
        "letter-case",
        "test/calc.test.js:3 uses ../Calc, but the file is named calc.js.",
        "Write the name exactly as the file has it: calc.js",
    ),
    "java class left out": Case(
        {"pom.xml": "<project/>", "src/main/java/com/example/Calc.java": ""},
        "[ERROR] COMPILATION ERROR : \n[INFO] ----\n"
        "[ERROR] $PROJECT/src/main/java/com/example/Calc.java:[4,66] cannot find symbol\n"
        "  symbol:   variable Limits\n  location: class com.example.Calc\n[INFO] 1 error\n",
        "not-committed",
        "src/main/java/com/example/Calc.java:4 uses Limits, but "
        "src/main/java/com/example/Limits.java is not in git.",
        "git add src/main/java/com/example/Limits.java",
        step="build",
        left_out=("src/main/java/com/example/Limits.java",),
    ),
    "kotlin class left out": Case(
        {"build.gradle.kts": 'plugins { kotlin("jvm") }', "src/main/kotlin/Calc.kt": ""},
        "> Task :compileKotlin FAILED\n"
        "e: file://$PROJECT/src/main/kotlin/Calc.kt:3:9 Unresolved reference 'Limits'.\n",
        "not-committed",
        "src/main/kotlin/Calc.kt:3 uses Limits, but src/main/kotlin/Limits.kt is not in git.",
        "git add src/main/kotlin/Limits.kt",
        step="build",
        left_out=("src/main/kotlin/Limits.kt",),
    ),
    "scala object left out": Case(
        {"build.sbt": "", "src/main/scala/Calc.scala": ""},
        "[error] -- [E006] Not Found Error: $PROJECT/src/main/scala/Calc.scala:2:21 \n"
        "[error] 2 |  def add(a: Int) = a + Limits.least\n[error]   |                    ^^^^^^\n"
        "[error]   |                    Not found: Limits\n",
        "not-committed",
        "src/main/scala/Calc.scala:2 uses Limits, but src/main/scala/Limits.scala is not in git.",
        "git add src/main/scala/Limits.scala",
        step="build",
        left_out=("src/main/scala/Limits.scala",),
    ),
    "swift type left out": Case(
        {"Package.swift": "", "Sources/Calc/Calc.swift": ""},
        "$PROJECT/Sources/Calc/Calc.swift:2:48: error: cannot find 'Limits' in scope\n",
        "not-committed",
        "Sources/Calc/Calc.swift:2 uses Limits, but Sources/Calc/Limits.swift is not in git.",
        "git add Sources/Calc/Limits.swift",
        step="build",
        left_out=("Sources/Calc/Limits.swift",),
    ),
    "go file left out": Case(
        {"go.mod": "module example.com/calc\n\ngo 1.24\n", "calc.go": "package calc\n"},
        "# example.com/calc\n./calc.go:3:27: undefined: limit\n",
        "not-committed",
        "calc.go:3 uses settings.go, which is not in git.",
        "git add settings.go",
        step="build",
        left_out=("settings.go",),
    ),
    "file of a Dockerfile left out": Case(
        {"Dockerfile": "FROM alpine:3.20\nCOPY settings.txt /settings.txt\n"},
        "#4 [2/2] COPY settings.txt /settings.txt\n"
        '#4 ERROR: failed to calculate checksum of ref p4xfr::sa3q: "/settings.txt": not found\n'
        "ERROR: failed to build: failed to solve: failed to compute cache key: failed to calculate "
        'checksum of ref p4xfr::sa3q: "/settings.txt": not found\n',
        "not-committed",
        "settings.txt is needed, but it is not in git.",
        "git add settings.txt",
        step="build",
        left_out=("settings.txt",),
    ),
    "header left out": Case(
        {"Makefile": "test:\n\t./t\n", "main.c": '#include "config.h"\nint main(){}\n'},
        "main.c:1:10: fatal error: config.h: No such file or directory\n",
        "not-committed",
        "main.c:1 uses config.h, which is not in git.",
        "git add config.h",
        left_out=("config.h",),
    ),
    # 2. a dependency that was not declared
    "python package undeclared": Case(
        PY,
        TRACE.format(file="app.py", line=2) + "ModuleNotFoundError: No module named 'requests'",
        "undeclared",
        "app.py:2 imports requests, but the project does not declare it.",
        "Add requests to requirements.txt.",
    ),
    "python package with another name": Case(
        PY,
        TRACE.format(file="app.py", line=2) + "ModuleNotFoundError: No module named 'cv2'",
        "undeclared",
        "app.py:2 imports cv2, but the project does not declare it.",
        "Add opencv-python to requirements.txt.",
        details=("Its package is opencv-python.",),
    ),
    "node package undeclared": Case(
        JS,
        "  Cannot find module 'lodash' from 'src/App.js'\n",
        "undeclared",
        "src/App.js imports lodash, but package.json does not list it.",
        "npm install lodash",
    ),
    "go module undeclared": Case(
        {"go.mod": "module example.com/a\n\ngo 1.24\n", "main.go": "package main\n"},
        "main.go:5:2: no required module provides package github.com/gin-gonic/gin; to add it:\n"
        "\tgo get github.com/gin-gonic/gin\n",
        "undeclared",
        "main.go:5 imports github.com/gin-gonic/gin, but go.mod does not list it.",
        "go mod tidy",
        step="build",
    ),
    "rust crate undeclared, since Rust 1.90": Case(
        {"Cargo.toml": "[package]\nname = 'calc'\nversion = '0.1.0'\n", "src/lib.rs": ""},
        "   Compiling calc v0.1.0 ($PROJECT)\n"
        "error[E0433]: cannot find module or crate `itoa` in this scope\n --> src/lib.rs:11:5\n"
        "  |\n11 |     itoa::Buffer::new().format(n).to_string()\n",
        "undeclared",
        "src/lib.rs:11 uses itoa, but Cargo.toml does not list it.",
        "cargo add itoa",
        step="build",
    ),
    "rust crate undeclared": Case(
        {"Cargo.toml": '[package]\nname = "a"\nversion = "0.1.0"\n', "src/main.rs": "use rand;\n"},
        "error[E0432]: unresolved import `rand`\n --> src/main.rs:1:5\n",
        "undeclared",
        "src/main.rs:1 uses rand, but Cargo.toml does not list it.",
        "cargo add rand",
        step="build",
    ),
    # 3. an environment variable
    "variable nobody mentions": Case(
        {**PY, "app.py": "import os\nKEY = os.environ['API_KEY']\n"},
        TRACE.format(file="app.py", line=2)
        + "    KEY = os.environ['API_KEY']\n          ~~~~~~~~~~^^^^^^^^^^^\n"
        + "  File \"<frozen os>\", line 685, in __getitem__\nKeyError: 'API_KEY'",
        "variable",
        "app.py:2 needs the variable API_KEY, and nothing tells people to set it.",
        "Add API_KEY= to .env.example and explain it in the README.",
    ),
    "variable that the README explains": Case(
        {
            **PY,
            "app.py": "import os\nKEY = os.environ['API_KEY']\n",
            "README.md": "Set `API_KEY` before you start.\n",
        },
        TRACE.format(file="app.py", line=2)
        + "    KEY = os.environ['API_KEY']\n          ~~~~~~~~~~^^^^^^^^^^^\n"
        + "  File \"<frozen os>\", line 685, in __getitem__\nKeyError: 'API_KEY'",
        "variable",
        "app.py:2 needs the variable API_KEY, as README.md says.",
        "worksthere --env API_KEY=...",
        fault="known",
    ),
    # 4. the wrong runtime version
    "python version by a dependency": Case(
        PY,
        "ERROR: Package 'shop' requires a different Python: 3.12.4 not in '<3.12,>=3.8'",
        "runtime-version",
        "shop does not support Python 3.12 (it needs <3.12,>=3.8).",
        "echo 3.11 > .python-version",
        step="install",
    ),
    "standard module that Python removed": Case(
        {**PY, "requirements.txt": "pytest\n", ".python-version": "3.13\n"},
        TRACE.format(file="app.py", line=4) + "ModuleNotFoundError: No module named 'cgi'",
        "runtime-version",
        "app.py:4 uses cgi, which Python 3.13 removed.",
        "echo 3.12 > .python-version",
    ),
    "old webpack on a new node": Case(
        JS,
        "Error: error:0308010C:digital envelope routines::unsupported\n",
        "runtime-version",
        "The project's build tools are too old for Node 17 and newer.",
        "echo 16 > .nvmrc",
    ),
    "module that this Python does not have yet": Case(
        {**PY, ".python-version": "3.9\n", "app.py": "import tomllib\n"},
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'tomllib'",
        "runtime-version",
        "app.py:1 uses tomllib, which Python 3.9 does not have yet.",
        "echo 3.11 > .python-version",
        details=(".python-version allows Python 3.9.",),
    ),
    "statement that this Python does not know yet": Case(
        {**PY, ".python-version": "3.9\n", "app.py": "match 1:\n    case 1: pass\n"},
        '  File "$PROJECT/app.py", line 1\n    match 1:\n          ^\nSyntaxError: invalid syntax',
        "runtime-version",
        "app.py:1 uses a match statement, which Python 3.9 does not have yet.",
        "echo 3.10 > .python-version",
    ),
    "text that this Python does not understand yet": Case(
        {**PY, ".python-version": "3.11\n", "app.py": 'd = {}\nprint(f"{d.get("a")}")\n'},
        '  File "$PROJECT/app.py", line 2\n    print(f"{d.get("a")}")\n                    ^\n'
        "SyntaxError: f-string: unmatched '('",
        "runtime-version",
        "app.py:2 is written in a way that Python 3.11 does not understand yet.",
        "echo 3.12 > .python-version",
    ),
    "function that this Node does not have yet": Case(
        {**JS, ".nvmrc": "16\n"},
        "$PROJECT/src/App.js:3\nfetch('/')\n^\n\nReferenceError: fetch is not defined\n"
        "    at Object.<anonymous> ($PROJECT/src/App.js:3:1)\n",
        "runtime-version",
        "src/App.js:3 uses fetch, which Node 16 does not have yet.",
        "echo 18 > .nvmrc",
    ),
    "crate that needs a newer Rust": Case(
        {
            "Cargo.toml": '[package]\nname = "a"\nversion = "0.1.0"\n',
            "rust-toolchain": "1.70\n",
            "src/main.rs": "fn main() {}\n",
        },
        "error: package `clap_builder v4.5.0` cannot be built because it requires rustc 1.74 or "
        "newer, while the currently active rustc version is 1.70.0\n",
        "runtime-version",
        "clap_builder needs Rust 1.74 or newer, and the project uses Rust 1.70.",
        "echo 1.74 > rust-toolchain",
        step="build",
    ),
    "code that needs the nightly Rust": Case(
        {
            "Cargo.toml": '[package]\nname = "a"\nversion = "0.1.0"\n',
            "src/main.rs": "#![feature(test)]\nfn main() {}\n",
        },
        "error[E0554]: `#![feature]` may not be used on the stable release channel\n"
        " --> src/main.rs:1:12\n",
        "runtime-version",
        "The project uses features that only the nightly Rust compiler has.",
        "echo nightly > rust-toolchain",
        step="build",
        details=("Nothing in the project says which Rust it needs.",),
    ),
    # 5. letter case
    "letter case in an import": Case(
        JS,
        "  Cannot find module './components/Button' from 'src/App.js'\n",
        "letter-case",
        "src/App.js uses ./components/Button, but the file is named button.js.",
        "Write the name exactly as the file has it: src/components/button.js",
    ),
    "letter case in a file name": Case(
        {**PY, "data/Input.csv": "1\n"},
        TRACE.format(file="app.py", line=3)
        + "FileNotFoundError: [Errno 2] No such file or directory: 'data/input.csv'",
        "letter-case",
        "app.py:3 uses data/input.csv, but the file is named Input.csv.",
        "Write the name exactly as the file has it: data/Input.csv",
    ),
    # 6. a path of one computer
    "path of one person's home": Case(
        {**PY, "app.py": "import csv\nopen(r'C:\\Users\\bob\\data.csv')\n"},
        TRACE.format(file="app.py", line=2)
        + "FileNotFoundError: [Errno 2] No such file or directory: "
        + "'C:\\\\Users\\\\bob\\\\data.csv'",
        "own-path",
        "app.py:2 uses C:\\Users\\bob\\data.csv, a folder on one person's computer.",
        "Use a path that starts in the project's own folder.",
    ),
    # 7. a system library
    "library for a python package": Case(
        PY,
        "ImportError: libGL.so.1: cannot open shared object file: No such file or directory",
        "system-package",
        "It needs libGL.so.1, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install libgl1",
    ),
    "header that a Python package needs": Case(
        {"requirements.txt": "PyAudio==0.2.14\n", "main.py": "import pyaudio\n"},
        "  × Building wheel for PyAudio (pyproject.toml) did not run successfully.\n"
        "      src/pyaudio/device_api.c:9:10: fatal error: portaudio.h: No such file or directory\n"
        '          9 | #include "portaudio.h"\n      compilation terminated.\n'
        "  ERROR: Failed building wheel for PyAudio\n"
        "ERROR: Failed to build installable wheels for some pyproject.toml based projects "
        "(PyAudio)\n",
        "system-package",
        "It needs portaudio.h, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install portaudio19-dev",
        step="install",
    ),
    "header of a system library": Case(
        {"Makefile": "test:\n\t./t\n", "main.c": "#include <curl/curl.h>\n"},
        "main.c:1:10: fatal error: curl/curl.h: No such file or directory\n",
        "system-package",
        "main.c:1 needs curl/curl.h, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install libcurl4-openssl-dev",
    ),
    # 8. a database
    "database that nothing mentions": Case(
        PY,
        TRACE.format(file="app.py", line=7)
        + 'psycopg2.OperationalError: connection to server at "localhost" (127.0.0.1), port 5432 '
        "failed: Connection refused\n",
        "service",
        "It needs PostgreSQL on port 5432, and nothing tells people to start it.",
        "Mention PostgreSQL in the README, or add a compose.yml that starts it.",
    ),
    "database in the compose file": Case(
        {
            **PY,
            "compose.yml": "services:\n  cache:\n    image: redis:7\n    ports: ['6379:6379']\n",
        },
        "redis.exceptions.ConnectionError: Error 111 connecting to localhost:6379. "
        "Connection refused.\n",
        "service",
        "It needs Redis on port 6379, as compose.yml says.",
        fault="known",
    ),
    # 9. a lockfile
    "go.sum out of date": Case(
        {"go.mod": "module example.com/a\n\ngo 1.24\n", "main.go": "package main\n"},
        "main.go:4:2: missing go.sum entry for module providing package golang.org/x/text\n",
        "lockfile",
        "go.sum does not match go.mod.",
        "go mod tidy",
        step="build",
    ),
    # 10. a script that is not defined
    "npm script that is not there": Case(
        JS,
        'npm error Missing script: "build:css"\nnpm error\n',
        "no-script",
        "package.json has no script named build:css.",
        "Add build:css to package.json, or change the command that calls it.",
        command="npm run build:css",
    ),
    "make target that is not there": Case(
        {"Makefile": "all:\n\ttrue\n", "main.c": ""},
        "make: *** No rule to make target 'tests'.  Stop.\n",
        "no-script",
        "Makefile has no target named tests.",
        "Add tests to Makefile, or change the command that calls it.",
        command="make tests",
    ),
    # more reasons
    "submodule": Case(
        {"Makefile": "test:\n\t./t\n", "main.c": ""},
        "main.c:2:10: fatal error: vendor/json/json.h: No such file or directory\n",
        "submodule",
        "vendor/json is a git submodule, which a plain git clone leaves empty.",
        submodules=("vendor/json",),
    ),
    "windows line endings": Case(
        {**PY, "run.sh": "#!/bin/sh\r\necho\r\n"},
        "env: 'sh\\r': No such file or directory\n",
        "line-endings",
        "run.sh has Windows line endings, so Linux and macOS cannot run it.",
        'echo "*.sh text eol=lf" >> .gitattributes',
        command="./run.sh",
        executable=("run.sh",),
    ),
    "script without permission": Case(
        {**PY, "run.sh": "#!/bin/sh\necho\n"},
        "bash: line 2: ./run.sh: Permission denied\n",
        "not-executable",
        "run.sh is not marked as a program, so Linux and macOS refuse to run it.",
        "git update-index --chmod=+x run.sh",
        command="./run.sh",
    ),
    "requirements written by conda": Case(
        {**PY, "requirements.txt": "numpy @ file:///C:/ci/numpy_1/work\npytest\n"},
        "ERROR: Could not install packages due to an OSError: [Errno 2] No such file or "
        "directory: '/C:/ci/numpy_1/work'",
        "own-computer-line",
        "requirements.txt:1 points to a file on the computer that wrote it: "
        "numpy @ file:///C:/ci/numpy_1/work",
        "pip list --format=freeze > requirements.txt",
        step="install",
    ),
    "package only for windows": Case(
        {**PY, "requirements.txt": "flask\npywin32==306\n"},
        "ERROR: Could not find a version that satisfies the requirement pywin32==306 "
        "(from versions: none)\nERROR: No matching distribution found for pywin32==306\n",
        "windows-only",
        "requirements.txt:2 asks for pywin32, which only exists for Windows.",
        'Change the line to: pywin32==306 ; sys_platform == "win32"',
        step="install",
    ),
    "numpy removed np.float": Case(
        {**PY, "requirements.txt": "numpy\npytest\n"},
        TRACE.format(file="app.py", line=9)
        + "AttributeError: module 'numpy' has no attribute 'float'.\n",
        "dependency-changed",
        "NumPy 1.24 removed names such as np.float.",
        "Add numpy<1.24 to requirements.txt.",
        details=("requirements.txt does not say which version of numpy it needs.",),
    ),
    "python two": Case(
        PY,
        '  File "$PROJECT/app.py", line 4\n    print "hello"\n    ^^^^^^^^^^^^^\n'
        "SyntaxError: Missing parentheses in call to 'print'. Did you mean print(...)?\n",
        "python-two",
        "app.py:4 is written for Python 2, which has been retired since 2020.",
    ),
    "peer dependencies": Case(
        JS,
        "npm error code ERESOLVE\nnpm error ERESOLVE unable to resolve dependency tree\n"
        "npm error Could not resolve dependency:\n"
        'npm error peer react@"^16.8.0" from old-table@3.1.0\n',
        "conflict",
        "old-table@3.1.0 needs react ^16.8.0, but the project uses another.",
        step="install",
    ),
    "code that does not compile": Case(
        {"go.mod": "module example.com/a\n\ngo 1.24\n", "main.go": "package main\n"},
        "# example.com/a\n./main.go:7:2: undefined: greet\n",
        "compile-error",
        "main.go:7 does not compile: undefined: greet",
        step="build",
    ),
    # the room's own limits are never the project's fault
    "network": Case(
        PY,
        "ERROR: Could not install: Temporary failure in name resolution\n",
        "network",
        "A download failed, so this says nothing about the project.",
        step="install",
        fault="room",
    ),
    "graphics card": Case(
        PY,
        "RuntimeError: Found no NVIDIA driver on your system.\n",
        "gpu",
        "It needs an NVIDIA graphics card.",
        fault="room",
    ),
    "browser": Case(
        JS,
        "browserType.launch: Executable doesn't exist at /home/dev/.cache/ms-playwright/chromium\n",
        "browser",
        "It needs a web browser, which the clean room does not have.",
        fault="room",
    ),
}


@pytest.mark.parametrize("name", CASES)
def test_the_reason_is_found(name: str) -> None:
    case = CASES[name]
    cause = explain(
        case.files,
        case.output,
        step=case.step,
        command=case.command,
        left_out=case.left_out,
        executable=case.executable,
        submodules=case.submodules,
    )

    assert cause is not None
    assert (cause.id, cause.headline, cause.fault) == (case.id, case.headline, case.fault)
    if case.fix is not None:
        assert case.fix in cause.fix
    if case.details is not None:
        assert cause.details == case.details


# The same files as above, with an ordinary failure that has nothing to do with them.
HEALTHY = {
    "python assertion": (
        PY,
        "    def test_total():\n>       assert total([1]) == 2\nE       assert 1 == 2\n\n"
        "test_app.py:4: AssertionError\n==== 1 failed, 3 passed in 0.12s ====\n",
    ),
    "jest expectation": (
        JS,
        "  ● adds\n\n    expect(received).toBe(expected)\n\n    Expected: 3\n    Received: 2\n\n"
        "Tests:       1 failed, 8 passed, 9 total\n",
    ),
    "python test that expects a missing file": (
        PY,
        "E   FileNotFoundError: [Errno 2] No such file or directory: 'no/such/file.txt'\n"
        "==== 1 failed, 40 passed in 1.12s ====\n",
    ),
    "python test about a refused connection": (
        PY,
        "E   AssertionError: assert 'ok' == 'connection refused'\n"
        "==== 1 failed, 40 passed in 1.12s ====\n",
    ),
}


@pytest.mark.parametrize("name", HEALTHY)
def test_an_ordinary_test_failure_is_not_explained_away(name: str) -> None:
    files, output = HEALTHY[name]

    assert explain(files, output, step="test") is None


def test_a_cause_that_was_repaired_is_not_reported_again() -> None:
    from worksthere.trial.causes import Evidence, diagnose
    from worksthere.trial.planner import project_folder
    from worksthere.trial.rooms import Outcome

    from .trial_projects import MemoryTree, plan_part

    tree = MemoryTree(PY, left_out=("helper.py",))
    part = plan_part(tree)
    output = "ModuleNotFoundError: No module named 'helper'"
    evidence = Evidence(
        Facts(tree), part, part.steps[-1], Outcome(1, 1.0, output), project_folder(tree)
    )
    first = diagnose(evidence)
    assert first is not None

    evidence.known = {first.key}

    assert diagnose(evidence) is None


def test_the_ignore_rule_is_named(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "app",
        {"requirements.txt": "", "app.py": "import helper\n", ".gitignore": "*.log\nhelp*.py\n"},
        {"helper.py": "X = 1\n"},
    )
    tree = FolderTree(root)

    absent = Facts(tree).absent(["helper.py", "src/helper.py"])

    assert absent is not None and absent.reason == "left out"
    assert absent.rule is not None
    assert (absent.rule.file, absent.rule.line, absent.rule.pattern) == (
        ".gitignore",
        2,
        "help*.py",
    )


@pytest.mark.parametrize(
    ("name", "actual", "expected"),
    [
        ("./Helper", "src/helper.js", "./helper"),
        ("../components/Button", "src/components/button.jsx", "../components/button"),
        ("@/lib/API", "src/lib/api.ts", "@/lib/api"),
        ("Style.css", "style.css", "style.css"),
        ("./Helper", "src/other.js", None),
    ],
)
def test_names_are_respelled(name: str, actual: str, expected: str | None) -> None:
    assert respelled(name, actual) == expected


def test_the_end_of_a_traceback_says_most() -> None:
    output = (
        "collecting ...\nTraceback (most recent call last):\n"
        '  File "/home/dev/app/run.py", line 3, in <module>\n    main()\n'
        '  File "/home/dev/app/app/core.py", line 9, in main\n    raise ValueError("bad value")\n'
        "ValueError: bad value\n"
    )

    assert essence(output) == [
        'File "/home/dev/app/run.py", line 3, in <module>',
        'File "/home/dev/app/app/core.py", line 9, in main',
        "ValueError: bad value",
    ]


def test_npm_noise_is_left_out_of_the_error_lines() -> None:
    output = (
        "npm error code 1\nnpm error path /home/dev/app\n"
        "src/index.ts(3,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
        "npm error Lifecycle script `build` failed with error:\n"
    )

    assert essence(output)[0].startswith("src/index.ts(3,7): error TS2322")


def test_names_of_failed_tests() -> None:
    assert failed_tests("FAILED tests/test_a.py::test_x - assert 1 == 2\n") == [
        "tests/test_a.py::test_x: assert 1 == 2"
    ]
    assert failed_tests("--- FAIL: TestSum (0.00s)\n--- FAIL: TestSum (0.00s)\n") == ["TestSum"]
    assert failed_tests("test math::adds ... FAILED\n") == ["math::adds"]
