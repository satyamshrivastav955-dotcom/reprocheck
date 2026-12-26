"""Every cause is recognised from real messages, and healthy projects stay silent."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from worksthere.trial.causes import essence, failed_tests, respelled
from worksthere.trial.facts import Facts
from worksthere.trial.system import linker_package, pkg_config_package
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


# A program with neither tests nor a list of its packages.
LOOSE = {"main.py": "import numpy as np\nimport cv2\nfrom google.cloud import storage\n"}
TRACE = 'Traceback (most recent call last):\n  File "$PROJECT/{file}", line {line}, in <module>\n'
FLASK = {"app.py": "import flask\n"}
FASTAPI = {
    "requirements.txt": "fastapi\n",
    "main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
}
MODEL = {
    "requirements.txt": "joblib\n",
    "app.py": "import joblib\nmodel = joblib.load('model.pkl')\n",
}
SERVER = {
    "pyproject.toml": '[project]\nname = "app"\ndependencies = ["mcp[cli]>=1.3.0"]\n',
    "server.py": "import json\n\nfrom mcp.server.fastmcp import Context, FastMCP\n",
}
LINES = 'Traceback (most recent call last):\n  File "<string>", line 1, in <module>\n'
NO_MODEL = (
    TRACE.format(file="app.py", line=2)
    + "FileNotFoundError: [Errno 2] No such file or directory: 'model.pkl'"
)
TRAINING = (
    "import joblib\n\nif __name__ == '__main__':\n    joblib.dump([1], open('model.pkl', 'wb'))\n"
)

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
    "words of a newer compiler": Case(
        {"Cargo.toml": '[package]\nname = "a"\n', "src/lib.rs": "", "tests/ui/a.rs": ""},
        "ACTUAL OUTPUT:\nnote: use TRYBUILD=overwrite\n"
        "thread 'compile_fail' (1529) panicked at /usr/local/cargo/registry/src/"
        "index.crates.io-1949cf8c6b5b557f/trybuild-1.0.128/src/run.rs:104:13:\n"
        "7 of 136 tests failed\n",
        "compiler-messages",
        "7 of 136 tests expect other words from the Rust compiler than Rust stable uses.",
        "Store the new messages with: TRYBUILD=overwrite cargo test",
    ),
    "default export gone": Case(
        {
            "package.json": '{"scripts": {"test": "ava"}, "dependencies": {"cheerio": "^1.0.0"}}',
            "src/read.js": "import cheerio from 'cheerio';\n\nexport const parse = (x) => {\n"
            "  return cheerio\n    .load(x)\n    .root();\n};\n",
        },
        "  Error thrown in test:\n\n  TypeError {\n    message: 'Cannot read properties of "
        "undefined (reading \\'load\\')',\n  }\n\n  › Object.parse (src/read.js:5:8)\n",
        "dependency-changed",
        "src/read.js:5 uses the default export of cheerio, which the installed version does not "
        "have.",
        "Write: import * as cheerio from 'cheerio'",
    ),
    "java for a part of the build": Case(
        {"build.gradle": "plugins { id 'java' }", "src/main/java/A.java": ""},
        "> Cannot find a Java installation on your machine (Linux 6.8 amd64) matching: "
        "{languageVersion=8, vendor=any vendor, implementation=vendor-specific}. Toolchain "
        "download repositories have not been configured.\n",
        "runtime-version",
        "A part of the build needs Java 8, and the build itself says so.",
        step="build",
        fault="known",
    ),
    "java that the readme names": Case(
        {
            "build.gradle": "plugins { id 'java' }",
            "src/main/java/A.java": "",
            "README.md": "- Java 21 requirement\n\n3. Install a Java 25 JDK\n",
        },
        "> Gradle requires JVM 25 or later to run. Your build is currently configured to use 21.\n",
        "runtime-version",
        "The project's build needs Java 25, not Java 21, as README.md says.",
        step="build",
        fault="known",
    ),
    "laravel without a key": Case(
        {"composer.json": '{"require": {"laravel/framework": "^12"}}', "artisan": ""},
        "FAILED  Tests\\Feature\\ExampleTest > it returns a…  MissingAppKeyException\n",
        "run-first",
        "It needs an application key, and nothing tells people to make one.",
        "Mention it in the README: php artisan key:generate",
    ),
    "file of another build script": Case(
        {
            "package.json": '{"scripts": {"dev": "node electron-build.mjs && vite", "test": "x"}}',
            "electron-build.mjs": "build({ outdir: 'dist-electron' })\n",
            ".gitignore": "dist-electron\n",
            "electron/a.test.ts": "",
            "README.md": "npm test\n",
        },
        "Error: Cannot find module '$PROJECT/dist-electron/worker.cjs'\n"
        " ❯ electron/a.test.ts:110:25\n",
        "run-first",
        "electron/a.test.ts:110 needs dist-electron/worker.cjs, which electron-build.mjs creates.",
        "Say in the README that people start this first: node electron-build.mjs",
    ),
    "library in the list of dependencies": Case(
        {
            "meson.build": "project('a', 'c')\ndependency('wayland-client')\n",
            "main.c": "",
            "README.md": "# a\n\nFor wayland.\n\n## Dependencies\n\n- [`wayland`](https://x.org)\n",
        },
        'meson.build:2:0: ERROR: Dependency "wayland-client" not found, tried pkgconfig\n',
        "system-package",
        "It needs the library wayland-client, as README.md says.",
        step="build",
        fault="known",
    ),
    "needed for a part only": Case(
        {
            "requirements.txt": "numpy\n",
            "requirements_demo.txt": "gradio==5.1\n"
            "git+https://github.com/x/LightGlue.git#egg=lightglue\n",
            "demo.py": "import lightglue\n",
        },
        "ModuleNotFoundError: No module named 'lightglue'\n",
        "not-installed",
        "demo.py:1 needs lightglue, which only requirements_demo.txt installs.",
        step="imports",
        fault="known",
    ),
    "mlx on linux": Case(
        {"requirements.txt": "mlx\n", "tests/test_a.py": "import mlx.core as mx\n"},
        "E   ImportError: libmlx.so: cannot open shared object file: No such file or directory\n",
        "apple",
        "It uses MLX, which is made for Macs. On Linux, MLX needs the package mlx-cpu too.",
        fault="room",
    ),
    "warning about security stops the build": Case(
        {"a.csproj": "<Project />"},
        "$PROJECT/a.csproj : error NU1903: Warning As Error: Package 'YamlDotNet' 16.3.0 has a "
        "known high severity vulnerability, https://github.com/advisories/GHSA-1\n",
        "dependency-changed",
        "NuGet now warns about a security problem in YamlDotNet 16.3.0, and the project treats "
        "warnings as errors.",
        "Update YamlDotNet, or let the project build with the warning NU1903.",
        step="install",
    ),
    "type error of next": Case(
        {"package.json": '{"scripts": {"build": "next build"}}', "src/app/page.tsx": ""},
        "Failed to compile.\n\n./src/app/page.tsx:27:8\n"
        "Type error: Property 'onSend' is missing in type '{}'.\n\n  25 |   <Autumn />\n",
        "compile-error",
        "src/app/page.tsx:27 does not compile: "
        "Type error: Property 'onSend' is missing in type '{}'.",
        step="build",
    ),
    "go program that crashes": Case(
        {"go.mod": "module a\n", "a_test.go": "package a\n"},
        "=== RUN   TestIncludes\n    a_test.go:8: include(class://non.existent.Class): Failed to "
        "open stream: No such file or directory\nruntime: goroutine stack exceeds "
        "1000000000-byte limit\nfatal error: stack overflow\n\ngoroutine 18 [running]:\n",
        "crash",
        "A test ends the whole program: stack overflow.",
        details=("The last test that started is TestIncludes.",),
    ),
    "folder beside the project": Case(
        {"Makefile": "# numbers\nDIR_NUM := ../HPGnumlib\n", "src/main.c": ""},
        "make: *** No rule to make target 'obj/HPGmatrix.o', needed by 'frame3dd'.  Stop.\n",
        "outside",
        "Makefile:2 needs ../HPGnumlib, which is outside the project.",
        "Move what is needed from ../HPGnumlib into the project.",
        step="build",
    ),
    "tests without their files": Case(
        {
            "tests/test_a.py": "import pytest\n\ndef test_a(): pass\n",
            "requirements.txt": "pytest\n",
        },
        "E       FileNotFoundError: [Errno 2] No such file or directory: "
        "'$PROJECT/results/one.json'\n"
        "E       FileNotFoundError: [Errno 2] No such file or directory: "
        "'$PROJECT/results/two.json'\n"
        "========= 3 failed, 253 passed in 15.38s =========\n",
        "missing-file",
        "2 of 3 failing tests need files that are not in the project.",
        "Add the files, or skip these tests where the files are absent.",
    ),
    "apex of nvidia": Case(
        {"requirements.txt": "torch\napex==0.1\n", "main.py": ""},
        "ERROR: Could not find a version that satisfies the requirement apex==0.1 "
        "(from versions: 0.9.8.dev0, 0.9.10.dev0)\n",
        "private-package",
        "requirements.txt:2 asks for apex==0.1, which is NVIDIA's apex. The apex on PyPI is "
        "another program.",
        step="install",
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
    "nothing declares any package": Case(
        LOOSE,
        "ModuleNotFoundError: No module named 'numpy'\nModuleNotFoundError: No module named 'cv2'\n"
        "ModuleNotFoundError: No module named 'google'\n",
        "undeclared",
        "Nothing says which packages the project needs: "
        "numpy, opencv-python and google-cloud-storage.",
        "Write them into a file named requirements.txt, one per line.",
        step="imports",
        details=("main.py imports them.",),
    ),
    "several packages undeclared": Case(
        {"requirements.txt": "flask\n", "a.py": "import numpy\n", "main.py": "import yaml\n"},
        "ModuleNotFoundError: No module named 'numpy'\n"
        "ModuleNotFoundError: No module named 'yaml'\n",
        "undeclared",
        "The project imports numpy and PyYAML, but does not declare them.",
        "Add numpy and PyYAML to requirements.txt.",
        step="imports",
        details=("a.py imports numpy.", "main.py imports PyYAML."),
    ),
    "several packages undeclared in pyproject.toml": Case(
        {
            "pyproject.toml": '[project]\nname = "a"\nversion = "1"\ndependencies = ["rich"]\n'
            '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n',
            "a/__init__.py": "import numpy\nimport yaml\n",
        },
        "ModuleNotFoundError: No module named 'numpy'\n"
        "ModuleNotFoundError: No module named 'yaml'\n",
        "undeclared",
        "The project imports numpy and PyYAML, but does not declare them.",
        'Add "numpy" and "PyYAML" to dependencies in pyproject.toml.',
        step="imports",
    ),
    "one of several google packages": Case(
        {**PY, "app.py": "from google.cloud import storage\n"},
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'google'",
        "undeclared",
        "app.py:1 imports google.cloud.storage, but the project does not declare it.",
        "Add google-cloud-storage to requirements.txt.",
    ),
    "own file that nobody else has": Case(
        {**PY, "app.py": "import utils\n"},
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'utils'",
        "missing-file",
        "app.py:1 imports utils, which is not in the project.",
        "Add utils.py to the project, or say in the README where it comes from.",
        details=("It may be a file that only its author has.",),
    ),
    "name without a package": Case(
        {**PY, "app.py": "import frobnicate\n"},
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'frobnicate'",
        "missing-file",
        "app.py:1 imports frobnicate, which is neither in the project nor on PyPI.",
        "Add frobnicate.py to the project, or say in the README where it comes from.",
        options={"unknown": ("frobnicate",)},
    ),
    "another package with the same name": Case(
        {**PY, "app.py": "from plotter.lines import draw\n"},
        TRACE.format(file="app.py", line=1)
        + "ModuleNotFoundError: No module named 'plotter.lines'",
        "missing-file",
        "app.py:1 imports plotter.lines, but the package plotter on PyPI has no lines.",
        options={"added": ("plotter",)},
    ),
    "another package without the function": Case(
        {**PY, "app.py": "from plotter import draw\n"},
        TRACE.format(file="app.py", line=1)
        + "ImportError: cannot import name 'draw' from 'plotter' "
        "(/home/dev/venv/lib/python3.12/site-packages/plotter/__init__.py)",
        "missing-file",
        "app.py:1 imports plotter.draw, but the package plotter on PyPI has no draw.",
        options={"added": ("plotter",)},
    ),
    "language model that comes separately": Case(
        {**PY, "requirements.txt": "spacy\npytest\n"},
        TRACE.format(file="app.py", line=3)
        + "OSError: [E050] Can't find model 'en_core_web_sm'. It doesn't seem to be a Python "
        "package or a valid path to a data directory.\n",
        "language-data",
        "app.py:3 needs the spaCy model en_core_web_sm, and nothing tells people to download it.",
        "Mention it in the README: python -m spacy download en_core_web_sm",
    ),
    "word list that the README explains": Case(
        {**PY, "README.md": "First run `nltk.download('punkt')`.\n"},
        TRACE.format(file="app.py", line=3)
        + "LookupError: \n"
        + "*" * 70
        + "\n  Resource punkt not found.\n"
        "  Please use the NLTK Downloader to obtain the resource:\n\n  >>> import nltk\n"
        "  >>> nltk.download('punkt')\n",
        "language-data",
        "app.py:3 needs the NLTK data punkt, as README.md says.",
        fault="known",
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
        "It needs libGL.so.1. A Linux desktop has it, a server needs: sudo apt install libgl1",
        fault="known",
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
    "variable that the project's own commands set": Case(
        {
            **PY,
            ".railway/railway.py": "'migrate --url $DATABASE_URL'\n",
            "app/db.py": "import os\n\nurl = os.environ['DATABASE_URL']\n",
            "Taskfile.yml": "tasks:\n  test:\n    env:\n      DATABASE_URL: 'sqlite://'\n",
        },
        "E       ValueError: DATABASE_URL is not set\n==== 1 error in 0.10s ====\n",
        "variable",
        "app/db.py:3 needs the variable DATABASE_URL, as Taskfile.yml says.",
        fault="known",
    ),
    "database as Java says it": Case(
        {"pom.xml": "<project/>", "src/main/java/A.java": ""},
        "Caused by: org.postgresql.util.PSQLException: Connection to localhost:5432 refused. "
        "Check that the hostname and port are correct.\n"
        + "Caused by: java.net.ConnectException: Connection refused\n"
        * 3,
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
    "windows line endings, since bash 5.2": Case(
        {**PY, "run.sh": "#!/bin/bash\r\necho\r\n"},
        "bash: line 2: ./run.sh: cannot execute: required file not found\n",
        "line-endings",
        "run.sh has Windows line endings, so Linux and macOS cannot run it.",
        "git add --renormalize .",
        command="./run.sh",
        executable=("run.sh",),
    ),
    "script for a shell that is not there": Case(
        {**PY, "run.sh": "#!/bin/zsh\necho\n"},
        "bash: line 2: ./run.sh: cannot execute: required file not found\n",
        "system-package",
        "run.sh needs the program zsh, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install zsh",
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
        # In somebody else's project, git is the only place to change it.
        options={"own": False},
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
        {**PY, "requirements.txt": "numpy\npytest\n", ".python-version": "3.11\n"},
        TRACE.format(file="app.py", line=9)
        + "AttributeError: module 'numpy' has no attribute 'float'.\n",
        "dependency-changed",
        "NumPy 1.24 removed names such as np.float.",
        "Add numpy<1.24 to requirements.txt.",
        details=("requirements.txt does not say which version of numpy it needs.",),
    ),
    "older package that needs an older python": Case(
        {**PY, "requirements.txt": "pandas\npytest\n", "app.py": "import pandas as pd\n"},
        TRACE.format(file="app.py", line=9)
        + "AttributeError: 'DataFrame' object has no attribute 'append'\n",
        "runtime-version",
        "The project needs pandas<2, which is not made for Python 3.12.",
        "echo 3.11 > .python-version",
        details=(
            "pandas 2 removed functions that the project still uses.",
            "requirements.txt does not say which version of pandas it needs.",
        ),
    ),
    "older package for which there is no python": Case(
        {"main.py": "import tensorflow as tf\n"},
        TRACE.format(file="main.py", line=2)
        + "AttributeError: module 'tensorflow' has no attribute 'placeholder'\n",
        "runtime-version",
        "The project needs tensorflow<2, which is not made for Python 3.12.",
        "Change the code, or say in the README: Python 3.7, tensorflow<2",
        step="start",
    ),
    "python two": Case(
        PY,
        '  File "$PROJECT/app.py", line 4\n    print "hello"\n    ^^^^^^^^^^^^^\n'
        "SyntaxError: Missing parentheses in call to 'print'. Did you mean print(...)?\n",
        "python-two",
        "app.py:4 is written for Python 2, which has been retired since 2020.",
    ),
    "python two as the README says": Case(
        {**PY, "README.md": "    python2 app.py\n"},
        '  File "$PROJECT/app.py", line 4\n    print "hello"\n    ^^^^^^^^^^^^^\n'
        "SyntaxError: Missing parentheses in call to 'print'. Did you mean print(...)?\n",
        "python-two",
        "It needs Python 2, as README.md says. This check has Python 3 only.",
        fault="room",
    ),
    "library from GitHub": Case(
        {
            "main.py": "import lavis\n",
            "eval/README.md": "git clone https://github.com/salesforce/LAVIS.git\ncd LAVIS\n",
        },
        TRACE.format(file="main.py", line=1) + "ModuleNotFoundError: No module named 'lavis'\n",
        "not-installed",
        "main.py:1 imports lavis, which people get from https://github.com/salesforce/LAVIS, as "
        "eval/README.md says.",
        step="start",
        fault="known",
    ),
    "Minecraft": Case(
        {"build.gradle": "", "src/main/java/A.java": "import net.minecraft.world.phys.B;\n"},
        "$PROJECT/src/main/java/A.java:1: error: package net.minecraft.world.phys does not exist\n",
        "other-program",
        "src/main/java/A.java:1 uses net.minecraft.world.phys, which another step of its build "
        "makes from Minecraft. This check did not run that step.",
        step="build",
        fault="room",
    ),
    "library explained in a chapter": Case(
        {"main.py": "import pyhanlp\n", "chapter/1.md": "\n   $ pip install pyhanlp\n"},
        TRACE.format(file="main.py", line=1) + "ModuleNotFoundError: No module named 'pyhanlp'\n",
        "not-installed",
        "main.py:1 imports pyhanlp, and only chapter/1.md tells people to install it.",
        step="start",
        fault="known",
    ),
    "packages that only the container has": Case(
        {
            "main.py": "import pyflink\n",
            "Dockerfile": "FROM apache/flink\n",
            "README.md": "Start it with `docker compose up`.\n",
        },
        TRACE.format(file="main.py", line=1) + "ModuleNotFoundError: No module named 'pyflink'\n",
        "not-installed",
        "The project runs in the container of Dockerfile. Installed here: apache-flink.",
        step="start",
        fault="known",
    ),
    "CMake warns about one library and stops at another one": Case(
        {"CMakeLists.txt": "project(a)\nfind_package(Eigen3)\nfind_package(PNG REQUIRED)\n"},
        "CMake Warning at CMakeLists.txt:2 (find_package):\n  By not providing\n\n  Could not find "
        'a package configuration file provided by "Eigen3" with\n  any of the names\n\n\n'
        "CMake Error at /usr/share/cmake/FindPackageHandleStandardArgs.cmake:230 (message):\n"
        "  Could NOT find PNG (missing: PNG_LIBRARY PNG_PNG_INCLUDE_DIR)\n",
        "system-package",
        "It needs the library PNG, and nothing tells people to install it.",
        step="build",
    ),
    "a library that CMake reports without stopping": Case(
        {"CMakeLists.txt": "project(a CXX)\n", "a.cpp": ""},
        "-- Could NOT find Eigen3 (missing: Eigen3_DIR)\n-- Using in-tree Eigen\n"
        "CMake Error at /usr/share/cmake/FindPackageHandleStandardArgs.cmake:230 (message):\n"
        "  Could NOT find PNG (missing: PNG_LIBRARY PNG_PNG_INCLUDE_DIR)\n",
        "system-package",
        "It needs the library PNG, and nothing tells people to install it.",
        step="build",
    ),
    "ESLint stops Next.js": Case(
        {"package.json": '{"scripts": {"build": "next build"}}', "src/a.tsx": "", "src/b.ts": ""},
        "> next build\n\n ✓ Compiled successfully\n\nFailed to compile.\n\n./src/b.ts\n"
        "7:7  Warning: 'A' is never used.  @typescript-eslint/no-unused-vars\n\n./src/a.tsx\n"
        "46:7  Error: Expected a `for-of` loop.  @typescript-eslint/prefer-for-of\n\n",
        "compile-error",
        "src/a.tsx:46 breaks the ESLint rule @typescript-eslint/prefer-for-of, and next build "
        "stops there.",
        "Change that line. To see all of them: npx next lint",
        step="build",
        details=("Expected a `for-of` loop.",),
    ),
    "package written for an old CMake": Case(
        {"requirements.txt": "pyopenjtalk==0.3.4\n", "a.py": "import pyopenjtalk\n"},
        "  CMake Error at CMakeLists.txt:5 (cmake_minimum_required):\n"
        "    Compatibility with CMake < 3.5 has been removed from CMake.\n"
        "  x Failed to build `pyopenjtalk==0.3.4`\n",
        "old-cmake",
        "pyopenjtalk 0.3.4 is written for CMake 3.4 or older, and pip now builds it with CMake 4.",
        "Ask for a newer pyopenjtalk.",
        step="install",
    ),
    "project written for an old CMake": Case(
        {"CMakeLists.txt": "cmake_minimum_required(VERSION 2.8)\n", "a.c": ""},
        "CMake Error at CMakeLists.txt:1 (cmake_minimum_required):\n"
        "  Compatibility with CMake < 3.5 has been removed from CMake.\n",
        "old-cmake",
        "CMakeLists.txt is written for CMake 3.4 or older, and CMake 4 refuses that.",
        step="build",
    ),
    "Maven refuses http": Case(
        {"pom.xml": "<project>\n<url>http://maven.example.org/public/</url>\n</project>"},
        "[ERROR] Could not transfer artifact a:b:pom:2.8.6 from/to maven-default-http-blocker "
        "(http://0.0.0.0/): Blocked mirror for repositories: [central "
        "(http://maven.example.org/public/, default, releases)]\n",
        "http-repository",
        "pom.xml:2 downloads from http://maven.example.org/public/, and Maven 3.8.1 and newer "
        "refuse http.",
        "Write https instead of http there.",
        step="build",
    ),
    "today's package needs a newer numpy": Case(
        {"requirements.txt": "numpy==1.26.3\npyarrow\n", "a.py": "import pyarrow\n"},
        "ImportError: pyarrow requires NumPy 2.0 or newer, found 1.26.3\n",
        "conflict",
        "requirements.txt asks for numpy 1.26.3, and today's pyarrow needs 2.0 or newer.",
        step="imports",
    ),
    "a second repository beside this one": Case(
        {
            **PY,
            "app.py": "import util\n",
            "README.md": "git clone <this-repo>.git\ngit clone https://github.com/m/OmniParser.git\n",
        },
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'util'\n",
        "other-program",
        "app.py:1 imports util. README.md tells people to clone OmniParser too, and this check "
        "does not have it.",
        fault="room",
        step="start",
    ),
    "a smaller project with its own list": Case(
        {
            **PY,
            "mail/pyproject.toml": "[project]\nname='m'\n[project.optional-dependencies]\n"
            "api = ['fastapi']\n",
            "mail/api/server.py": "import fastapi\n",
        },
        TRACE.format(file="mail/api/server.py", line=1)
        + "ModuleNotFoundError: No module named 'fastapi'\n",
        "not-installed",
        "mail/api/server.py:1 needs fastapi, which the api extra in mail installs.",
        fault="known",
        step="imports",
    ),
    "a build that is explained in a wiki": Case(
        {
            "pom.xml": "<project/>",
            "README.md": "[Build](https://github.com/a/b/wiki/Build-from-sources)\n",
        },
        "[FATAL] Non-resolvable parent POM: Could not find artifact com.a:common:pom:2-SNAPSHOT\n",
        "library",
        "com.a:common:pom:2-SNAPSHOT is not in the public package registry. README.md sends people "
        "to https://github.com/a/b/wiki/Build-from-sources, which this check does not read.",
        fault="room",
        step="build",
    ),
    "header of an unknown library": Case(
        {"CMakeLists.txt": "project(a C)\n", "a.c": "#include <bpf_helpers.h>\n"},
        "a.c:1:10: fatal error: 'bpf_helpers.h' file not found\n",
        "library",
        "a.c:1 includes bpf_helpers.h, which comes from another library. This check does not know "
        "from which one.",
        fault="room",
        step="build",
    ),
    "npm audit in a build": Case(
        {"package.json": '{"scripts": {"build": "npm audit --omit=dev && tsc"}}'},
        "# npm audit report\n\naxios  1.0.0 - 1.21.1\nSeverity: high\n\n"
        "4 vulnerabilities (3 moderate, 1 high)\n",
        "audit",
        'The script "build" in package.json runs npm audit, and that now fails because of axios.',
        "npm audit fix",
        step="build",
    ),
    "husky below the top of the repository": Case(
        {
            "web/package.json": '{"scripts": {"prepare": "husky install", "test": "x"}}',
            "api/a.md": "",
        },
        "> husky install\n\n.git can't be found (see https://git.io/Jc3F9)\nnpm error code 1\n",
        "git-hooks",
        "web/package.json runs husky install, which fails in every folder that is not the top of "
        "the repository.",
        "npm install --save-dev husky@latest",
        step="install",
    ),
    "requirements that the README warns about": Case(
        {
            "requirements.txt": "numpy @ file:///tmp/build/numpy/work\n",
            "README.md": "There is also a `requirements.txt`. Please **don't** configure your "
            "environment with this file.\n",
        },
        "ERROR: Could not install packages due to an OSError\n",
        "own-computer-line",
        "README.md tells people not to install from requirements.txt, and to follow its own steps.",
        step="install",
        fault="room",
    ),
    "C++ library that is a part of others": Case(
        {
            "implot.h": "",
            "implot.cpp": "int main() {}\n",
            "README.md": "An extension of Dear ImGui.\n",
        },
        "implot.h:37:10: fatal error: imgui.h: No such file or directory\n",
        "library",
        "implot.h:37 includes imgui.h, which comes from another library, as README.md says. This "
        "check does not have it.",
        step="build",
        command="g++ -fsyntax-only implot.cpp",
        fault="room",
    ),
    "library that bindgen loads": Case(
        {"Cargo.toml": "[package]\nname = 'a'\n"},
        "Unable to find libclang: set the `LIBCLANG_PATH` environment variable to a path\n",
        "system-package",
        "It needs the library libclang, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install libclang-dev",
        step="build",
    ),
    "version that the workflow of the project names": Case(
        {
            "pom.xml": "",
            ".github/workflows/ci.yml": "      java-version: '25'\n",
        },
        "Dependency requires at least JVM runtime version 25.\n",
        "runtime-version",
        "The project's build needs Java 25, not Java 21, as .github/workflows/ci.yml says.",
        step="build",
        fault="known",
    ),
    "code that a script of the package makes": Case(
        {
            "package.json": '{"scripts": {"build": "x", "sdk": "openapi generate -o ./sdk/"}}',
            ".gitignore": "sdk\n",
            "pages/a.vue": "",
        },
        "Could not resolve '../sdk' in pages/a.vue?vue&type=script&lang.ts\n",
        "generated",
        "pages/a.vue needs sdk, which a step of the project makes, as sdk in package.json shows. "
        "This check did not run that step.",
        step="build",
        fault="room",
    ),
    "file that a script of the workflow makes": Case(
        {
            "scripts/plan.ts": "await Bun.write('ci-plan.json', text);\n",
            "scripts/run.ts": "readFileSync('ci-plan.json')\n",
            "package.json": '{"scripts": {"test": "x"}}',
            ".gitignore": "ci-plan.json\n",
        },
        "Error: ENOENT: no such file or directory, open 'ci-plan.json'\n",
        "generated",
        "It needs ci-plan.json, which a step of the project makes, as scripts/plan.ts shows. This "
        "check did not run that step.",
        fault="room",
    ),
    "Go that is too old for a library": Case(
        {"go.mod": "module a\n\ngo 1.24\n"},
        "go: github.com/labstack/echo/v4 in ../vendor/modules.txt requires go >= 1.26.0 (running "
        "go 1.24.13)\n",
        "runtime-version",
        "github.com/labstack/echo/v4 needs Go 1.26 or newer.",
    ),
    "damaged yarn.lock": Case(
        {"package.json": '{"dependencies": {"left-pad": "1.0.0"}}', "yarn.lock": ""},
        "error SyntaxError: Invalid value type 3293:0 in $PROJECT/yarn.lock\n",
        "lockfile",
        "yarn.lock is damaged, so Yarn cannot read it.",
        step="install",
    ),
    "Gradle that is too new": Case(
        {"build.gradle": ""},
        "Found Gradle version Gradle 9.9.4. Versions Gradle 9.0 and newer are not supported yet.\n",
        "room-version",
        "Its build works only with Gradle 8 and older, and it brings no Gradle wrapper with the "
        "right version.",
        "Add the wrapper: gradle wrapper --gradle-version 8",
        step="build",
    ),
    "uv that is too old": Case(
        {"pyproject.toml": "[tool.uv]\nrequired-version = '>=0.13.5'\n"},
        "error: Required uv version `>=0.13.5` does not match the running version `0.9.30`\n",
        "room-version",
        "It needs uv 0.13.5 or newer, and the clean room has an older one.",
        step="install",
        fault="room",
    ),
    "program that Java starts": Case(
        {"pom.xml": ""},
        'java.io.IOException: Cannot run program "ffmpeg": Exec failed, error: 2\n',
        "system-package",
        "It needs the program ffmpeg, and nothing tells people to install it.",
    ),
    "Minecraft and a class inside another one": Case(
        {"build.gradle": "", "src/main/java/A.java": "import net.minecraft.world.Mob;\n"},
        "$PROJECT/src/main/java/A.java:9: error: package Mob does not exist\n"
        "$PROJECT/src/main/java/A.java:2: error: package javax.annotation does not exist\n"
        "$PROJECT/src/main/java/A.java:1: error: package net.minecraft.world does not exist\n",
        "other-program",
        "src/main/java/A.java:1 uses net.minecraft.world, which another step of its build "
        "makes from Minecraft. This check did not run that step.",
        step="build",
        fault="room",
    ),
    "python two in an import": Case(
        {"main.py": "import os\nimport urllib2\n", "a.py": ""},
        "ModuleNotFoundError: No module named 'urllib2'\n",
        "python-two",
        "main.py:2 is written for Python 2, which has been retired since 2020.",
        step="imports",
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
    # a package that is there, without what the code takes from it
    "name that a newer package no longer has": Case(
        SERVER,
        f">>> from mcp.server.fastmcp import Context, FastMCP\n{LINES}"
        "ImportError: cannot import name 'FastMCP' from 'mcp.server.fastmcp' "
        "($HOME/.venv/lib/python3.12/site-packages/mcp/server/fastmcp/__init__.py)\n",
        "dependency-changed",
        "server.py:3 uses FastMCP from mcp.server.fastmcp, which the installed mcp does not have.",
        "See which version works for you with: pip show mcp",
        step="imports",
        details=("pyproject.toml asks for mcp>=1.3.0.",),
    ),
    "module that a newer package no longer has": Case(
        {"requirements.txt": "keras\n", "net.py": "from keras.utils.np_utils import *\n"},
        f">>> from keras.utils.np_utils import *\n{LINES}"
        "ModuleNotFoundError: No module named 'keras.utils.np_utils'\n",
        "dependency-changed",
        "net.py:1 uses np_utils from keras.utils, which the installed keras does not have.",
        "See which version works for you with: pip show keras",
        step="imports",
        details=("requirements.txt does not say which version of keras it needs.",),
    ),
    "two packages that no longer fit together": Case(
        {"requirements.txt": "diffusers==0.20\n", "app.py": "import diffusers\n"},
        f">>> import diffusers\n{LINES}"
        '  File "/home/dev/venv/lib/python3.12/site-packages/diffusers/utils.py", line 9, in x'
        "\nImportError: cannot import name 'FLAX_WEIGHTS_NAME' from 'transformers' "
        "(/home/dev/venv/lib/python3.12/site-packages/transformers/__init__.py)\n",
        "dependency-changed",
        "diffusers uses FLAX_WEIGHTS_NAME from transformers, which the installed transformers "
        "does not have.",
        step="imports",
        details=("Nothing in the project says which version of transformers it needs.",),
    ),
    "file with the name of a package": Case(
        {"requirements.txt": "openai\n", "openai.py": "from openai import OpenAI\n"},
        TRACE.format(file="openai.py", line=1)
        + "ImportError: cannot import name 'OpenAI' from partially initialized module 'openai' "
        "(most likely due to a circular import) ($PROJECT/openai.py)\n",
        "name-clash",
        "openai.py has the same name as the package openai, so Python loads the file instead.",
        "git mv openai.py my_openai.py",
    ),
    "file with the name of a standard module": Case(
        {"random.py": "import random\nprint(random.randint(1, 6))\n"},
        TRACE.format(file="random.py", line=2)
        + "AttributeError: module 'random' has no attribute 'randint' (consider renaming "
        "'$PROJECT/random.py' since it has the same name as the standard library module named "
        "'random' and prevents importing that standard library module)\n",
        "name-clash",
        "random.py has the same name as Python's own module random, so Python loads the file "
        "instead.",
        "git mv random.py my_random.py",
    ),
    "name that the project's own file does not have": Case(
        PY | {"helper.py": "x = 1\n"},
        TRACE.format(file="app.py", line=1)
        + "ImportError: cannot import name 'total' from 'helper' ($PROJECT/helper.py)\n",
        "compile-error",
        "app.py:1 takes total from helper.py, which has nothing of that name.",
    ),
    "two files that import each other": Case(
        PY | {"helper.py": "from app import run\n"},
        TRACE.format(file="helper.py", line=1)
        + "ImportError: cannot import name 'run' from 'app' (consider renaming '$PROJECT/app.py' "
        "if it has the same name as a library you intended to import)\n",
        "compile-error",
        "helper.py:1 takes run from app.py, and the two files import each other.",
        "Move what both need into a third file.",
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
    "module of another program": Case(
        {**PY, "app.py": "import bpy\n"},
        TRACE.format(file="app.py", line=1) + "ModuleNotFoundError: No module named 'bpy'",
        "other-program",
        "app.py:1 imports bpy, which only Blender has.",
        fault="room",
    ),
    "camera": Case(
        PY,
        "[ WARN:0@0.012] global cap_v4l.cpp:999 open VIDEOIO(V4L2:/dev/video0): "
        "can't open camera by index\ncv2.error: OpenCV(4.12.0) (-215:Assertion failed)\n",
        "device",
        "It needs a camera, which the clean room does not have.",
        fault="room",
    ),
    "raspberry pi": Case(
        PY,
        "RuntimeError: This module can only be run on a Raspberry Pi!\n",
        "device",
        "It needs a Raspberry Pi, which the clean room does not have.",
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
        "Error: No binary for Chrome browser on your platform.\n",
        "browser",
        "It needs a web browser, which the clean room does not have.",
        fault="room",
    ),
}

OPENAI = {
    "requirements.txt": "openai\n",
    "app.py": "import openai\nclient = openai.OpenAI()\n",
}
NO_KEY = (
    TRACE.format(file="app.py", line=2) + "openai.OpenAIError: Missing credentials. Please pass an "
    "`api_key`, `admin_api_key`, or set the `OPENAI_ADMIN_KEY` or `OPENAI_API_KEY` environment "
    "variable.\n"
)
LOGIN = {"requirements.txt": "google-genai\n", "app.py": "from google import genai\n"}
NO_LOGIN = (
    TRACE.format(file="app.py", line=1) + "google.auth.exceptions.DefaultCredentialsError: Your "
    "default credentials were not found.\n"
)
DATA = {"requirements.txt": "torch\n", "app.py": "FOLDER = '/data/ann/sets/MSRS'\n"}
NO_DATA = (
    TRACE.format(file="app.py", line=1)
    + "FileNotFoundError: [Errno 2] No such file or directory: '/data/ann/sets/MSRS/IR'\n"
)
CPP = {"main.cpp": "#include <windows.h>\nint main() { return 0; }\n"}
NO_HEADER = "main.cpp:1:10: fatal error: windows.h: No such file or directory\n"
GRADLE = {"build.gradle": "plugins { id 'java' }\n", "src/main/java/A.java": "class A {}\n"}
HANDHELD = {"Makefile": "CXX = /opt/miyoo/bin/arm-linux-g++\nall:\n\t$(CXX) main.cpp\n"}
NO_COMPILER = "make: /opt/miyoo/bin/arm-linux-g++: No such file or directory\n"
EXCEL = {
    "composer.json": '{"require": {"maatwebsite/excel": "*"}}',
    "phpunit.xml": "<phpunit/>",
}

CASES |= {
    # what the 60 projects of the first trial needed
    "browsers of Playwright": Case(
        JS,
        "browserType.launch: Executable doesn't exist at /home/dev/.cache/ms-playwright/firefox-1/"
        "firefox\n",
        "browser",
        "It needs the browsers of Playwright, which come with: npx playwright install",
        fault="known",
    ),
    "project for Visual Studio": Case(
        {"app.sln": "", "app.csproj": "<TargetFramework>net8.0</TargetFramework>"},
        '/home/dev/app/a/a.vcxproj(20,3): error MSB4278: The imported file "$(VCTargetsPath)/'
        'Microsoft.Cpp.Default.props" does not exist.\n',
        "visual-studio",
        "It needs Visual Studio on Windows, and the clean room runs Linux.",
        step="build",
        fault="room",
    ),
    "Meson of the room is too old": Case(
        {"meson.build": "project('a')\n"},
        "meson.build:1:0: ERROR: Meson version is 1.0.1 but project requires >=1.1\n",
        "room-version",
        "The clean room has Meson 1.0.1, and the project needs >=1.1.",
        step="build",
        fault="room",
    ),
    "one of several variables, with a README": Case(
        {**OPENAI, "README.md": "Set `OPENAI_API_KEY` to your key.\n"},
        NO_KEY,
        "variable",
        "app.py:2 needs the variable OPENAI_API_KEY, as README.md says.",
        step="start",
        fault="known",
    ),
    "one of several variables, without a README": Case(
        OPENAI,
        NO_KEY.replace("`OPENAI_ADMIN_KEY` or `OPENAI_API_KEY`", "`OPENAI_API_KEY` or `OPENAI_ID`"),
        "variable",
        "app.py:2 needs the variable OPENAI_API_KEY, and nothing tells people to set it.",
        step="start",
    ),
    "login that nobody mentions": Case(
        LOGIN,
        NO_LOGIN,
        "login",
        "app.py:1 needs a login at Google Cloud, and nothing tells people about it.",
        step="start",
    ),
    "login that the README mentions": Case(
        {**LOGIN, "README.md": "Run `gcloud auth application-default login` first.\n"},
        NO_LOGIN,
        "login",
        "app.py:1 needs a login at Google Cloud, as README.md says.",
        step="start",
        fault="known",
    ),
    "folder of one computer": Case(
        DATA,
        NO_DATA,
        "own-path",
        "app.py:1 uses /data/ann/sets/MSRS, a folder on one person's computer.",
        step="start",
    ),
    "folder that people have to change": Case(
        {**DATA, "README.md": "Please change the path of the data in `app.py`.\n"},
        NO_DATA,
        "missing-file",
        "app.py:1 uses /data/ann/sets/MSRS, which README.md tells people to prepare.",
        step="start",
        fault="known",
    ),
    "Windows header, and nothing says so": Case(
        CPP,
        NO_HEADER,
        "windows-only",
        "main.cpp:1 includes windows.h, which only exists on Windows.",
        step="build",
    ),
    "Windows header in a program for Windows": Case(
        {**CPP, "README.md": "A small tool for Windows 10.\n"},
        NO_HEADER,
        "windows-only",
        "main.cpp:1 includes windows.h. The project is made for Windows, and the clean room runs "
        "Linux.",
        step="build",
        fault="known",
    ),
    "Windows header in a program for every system": Case(
        {**CPP, "README.md": "Works on Windows and Linux.\n"},
        NO_HEADER,
        "windows-only",
        "main.cpp:1 includes windows.h, which only exists on Windows.",
        step="build",
    ),
    "Gradle plugin for a newer Java": Case(
        GRADLE,
        "> Dependency requires at least JVM runtime version 25. This build uses a Java 21 JVM.\n"
        "* Try:\n> Run this build using a Java 25 or newer JVM.\n",
        "runtime-version",
        "The project's build needs Java 25, not Java 21.",
        step="build",
    ),
    "range of versions for a newer Python": Case(
        {"requirements.txt": "thinc<8.4.0,>=8.3.12\n", ".python-version": "3.9\n"},
        "ERROR: Ignored the following versions that require a different python version: 10.0.0 "
        "Requires-Python >=3.11; 8.3.10 Requires-Python >=3.10,<3.15; 8.3.12 Requires-Python "
        ">=3.10,<3.15\nERROR: Could not find a version that satisfies the requirement "
        "thinc<8.4.0,>=8.3.12 (from versions: 1.0, 9.1.1)\n",
        "runtime-version",
        "thinc<8.4.0,>=8.3.12 does not support Python 3.9.",
        step="install",
    ),
    "range of versions that nothing fits": Case(
        {"requirements.txt": "thinc<8.4.0,>=8.3.12\n"},
        "ERROR: Could not find a version that satisfies the requirement "
        "thinc<8.4.0,>=8.3.12 (from versions: 1.0, 9.1.1)\n",
        "no-such-version",
        "requirements.txt:1 asks for thinc<8.4.0,>=8.3.12, which cannot be installed with Python "
        "3.12.",
        "Ask for a version that exists, for example thinc==9.1.1",
        step="install",
    ),
    "compiler of one computer": Case(
        HANDHELD,
        NO_COMPILER,
        "own-path",
        "Makefile:1 uses /opt/miyoo/bin/arm-linux-g++, and nothing tells people how to get it.",
        step="build",
    ),
    "compiler that the README explains": Case(
        {**HANDHELD, "README.md": "Install the miyoo toolchain first.\n"},
        NO_COMPILER,
        "own-path",
        "Makefile:1 uses /opt/miyoo/bin/arm-linux-g++, as README.md says.",
        step="build",
        fault="known",
    ),
    "extension of PHP": Case(
        EXCEL,
        "    - phpoffice/phpspreadsheet[1.30.7, ..., 1.30.9] require ext-gd * -> it is missing "
        "from your system. Install or enable PHP's gd extension.\n",
        "system-package",
        "phpoffice/phpspreadsheet needs gd, which PHP has as an extension.",
        step="install",
        fault="known",
    ),
    "unusual program that the README explains": Case(
        {**JS, "README.md": "Run `gem install compass` first.\n"},
        "Warning: not found: compass Use --force to continue.\n",
        "system-package",
        "It needs the program compass, as README.md says.",
        fault="known",
    ),
    "npm option that the README names": Case(
        {**JS, "README.md": "Run `npm install --legacy-peer-deps`.\n"},
        "npm error Could not resolve dependency:\n"
        'npm error peer react@"^17" from old-table@1.0.0\n',
        "conflict",
        "It installs only with: npm install --legacy-peer-deps, as README.md says.",
        step="install",
        fault="known",
    ),
    "package that the README lists with a version": Case(
        {**FLASK, "README.md": "## Requirements\n\n- python 3.8\n- flask 2.0.1\n"},
        "ModuleNotFoundError: No module named 'flask'",
        "not-installed",
        "app.py:1 imports flask, and only README.md tells people to install it.",
        step="imports",
        fault="known",
    ),
}


CASES |= {
    # packages that only a document names, or that a library asks for
    "package that only the README names": Case(
        {**FLASK, "README.md": "1. `pip install flask`\n2. `python app.py`\n"},
        "ModuleNotFoundError: No module named 'flask'",
        "not-installed",
        "app.py:1 imports flask, and only README.md tells people to install it.",
        step="imports",
        fault="known",
    ),
    "package with another name in the README": Case(
        {
            "bot.py": "import telegram\n",
            "README.md": "```\npip install python-telegram-bot==21\n```",
        },
        "ModuleNotFoundError: No module named 'telegram'",
        "not-installed",
        "bot.py:1 imports telegram, and only README.md tells people to install it.",
        step="imports",
        fault="known",
    ),
    "list of packages left out": Case(
        FLASK,
        "ModuleNotFoundError: No module named 'flask'",
        "not-committed",
        "requirements.txt is not in git.",
        "git add requirements.txt",
        step="imports",
        left_out=("requirements.txt",),
    ),
    "wrong name in a list": Case(
        {"requirements.txt": "numpy\ncv2\n", "app.py": "import cv2\n"},
        "ERROR: Could not find a version that satisfies the requirement cv2 (from versions: none)",
        "wrong-name",
        "requirements.txt:2 asks for cv2, but the package is called opencv-python.",
        "Write opencv-python instead of cv2.",
        step="install",
    ),
    "wrong name in the README": Case(
        {"app.py": "import cv2\n", "README.md": "Install it:\n\n    pip install cv2\n"},
        "ERROR: Could not find a version that satisfies the requirement cv2 (from versions: none)",
        "wrong-name",
        "README.md:3 asks for cv2, but the package is called opencv-python.",
        step="install",
    ),
    "Java file in an old encoding": Case(
        {"A.java": b"// caf\xe9\nclass A {}", "B.java": "class B {}"},
        "./A.java:1: error: unmappable character (0xE9) for encoding UTF-8\n// caf\n      ^",
        "encoding",
        "A.java is saved in an old Windows encoding, and Java reads UTF-8.",
        "Save it as UTF-8 in your editor.",
        step="build",
    ),
    "Python file in an old encoding": Case(
        {"a.py": b"# caf\xe9\nprint(1)", "b.py": b"# \xe9"},
        '  File "/home/dev/app/a.py", line 1\nSyntaxError: Non-UTF-8 code starting with '
        "'\\xe9' on line 1, but no encoding declared",
        "encoding",
        "a.py and b.py are saved in an old Windows encoding, and Python reads UTF-8.",
        "Save them as UTF-8 in your editor.",
        step="start",
    ),
    "file that Git LFS holds": Case(
        {
            ".gitattributes": "*.wav filter=lfs diff=lfs merge=lfs -text\n",
            "a.test.js": "",
            "long.wav": "version https://git-lfs.github.com/spec/v1\noid sha256:"
            + "a" * 64
            + "\nsize 2398244\n",
        },
        "KEY_A is not set; accepting calls will fail\n"
        "Error: expected mono test audio, got 11891 channels",
        "large-files",
        "long.wav is in Git LFS, and this check does not have the content.",
        "Run git lfs pull in the project and check that folder.",
        fault="room",
    ),
    "key that is copied while it is empty": Case(
        {
            "a.py": 'import os\nos.environ["KEY_A"] = os.getenv("KEY_A")\n',
            ".env.example": "KEY_A=your-key\n",
        },
        'Traceback (most recent call last):\n  File "/home/dev/app/a.py", line 2, in <module>\n'
        '    os.environ["KEY_A"] = os.getenv("KEY_A")\nTypeError: str expected, not NoneType',
        "variable",
        "a.py:2 needs the variable KEY_A, as .env.example says.",
        "worksthere --env KEY_A=...",
        step="start",
        fault="known",
    ),
    "server on the author's own address": Case(
        {
            "api.csproj": "<Project />",
            "Properties/launchSettings.json": '{"a": 1,\n "applicationUrl": "http://192.168.19.111:4466"}',
        },
        "Hosting failed to start\nSystem.Net.Sockets.SocketException (99): Cannot assign requested "
        "address",
        "own-address",
        "Properties/launchSettings.json:2 listens on 192.168.19.111, an address in one person's "
        "network.",
        "Listen on 0.0.0.0, which every computer has.",
        step="start",
    ),
    "library that needs Java": Case(
        {"app.py": "from konlpy.tag import Okt\n", "requirements.txt": "konlpy\n"},
        "JVMNotFoundException: No JVM shared library file (libjvm.so) found. Try setting up the "
        "JAVA_HOME environment variable properly.",
        "system-package",
        "It needs the program java, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install default-jre-headless",
        step="start",
    ),
    "library that needs Graphviz": Case(
        {"app.py": "import graphviz\n", "requirements.txt": "graphviz\n"},
        "ExecutableNotFound: failed to execute PosixPath('dot'), make sure the Graphviz "
        "executables are on your systems' PATH",
        "system-package",
        "It needs the program dot, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install graphviz",
        step="start",
    ),
    "server that nobody declares": Case(
        FASTAPI,
        "bash: line 2: uvicorn: command not found",
        "undeclared",
        "The program is started with uvicorn, but the project does not declare it.",
        "Add uvicorn to requirements.txt.",
        step="start",
    ),
    "server that the README names": Case(
        {**FASTAPI, "README.md": "`pip install fastapi uvicorn`, then `uvicorn main:app`"},
        "bash: line 2: uvicorn: command not found",
        "not-installed",
        "The program is started with uvicorn, and only README.md tells people to install it.",
        step="start",
        fault="known",
    ),
    "program of a make target": Case(
        {**FASTAPI, "Makefile": "test:\n\tpytest\n"},
        "make: pytest: No such file or directory\nmake: *** [Makefile:2: test] Error 127",
        "undeclared",
        "Makefile runs pytest, but the project does not declare it.",
        "Add pytest to requirements.txt.",
    ),
    "program of a package.json script": Case(
        {"package.json": '{"scripts": {"start": "nodemon app.js"}, "dependencies": {"a": "1"}}'},
        "> nodemon app.js\n\nsh: 1: nodemon: not found\nnpm error code 127",
        "undeclared",
        "package.json runs nodemon, but does not list it.",
        "npm install --save-dev nodemon",
        step="start",
    ),
    "compiler that is installed globally": Case(
        {
            "package.json": '{"scripts": {"build": "tsc"}, "dependencies": {"a": "1"}}',
            "README.md": "Once: `npm install -g typescript`",
        },
        "sh: 1: tsc: not found",
        "not-installed",
        "package.json runs tsc, and only README.md tells people to install it.",
        step="build",
        fault="known",
    ),
    "optional package of pandas": Case(
        {"requirements.txt": "pandas\n", "app.py": "import pandas\npandas.read_excel('a.xlsx')\n"},
        TRACE.format(file="app.py", line=2)
        + "ImportError: Missing optional dependency 'openpyxl'.  "
        "Use pip or conda to install openpyxl.",
        "undeclared",
        "app.py:2 needs openpyxl, but the project does not declare it.",
        "Add openpyxl to requirements.txt.",
        step="start",
    ),
    "optional package of FastAPI": Case(
        FASTAPI,
        TRACE.format(file="main.py", line=2)
        + 'RuntimeError: Form data requires "python-multipart" to be installed. \n'
        'You can install "python-multipart" with: \n\npip install python-multipart\n',
        "undeclared",
        "main.py:2 needs python-multipart, but the project does not declare it.",
        step="start",
    ),
    "optional package of a test client": Case(
        PY,
        "E   RuntimeError: The starlette.testclient module requires the httpx package to be "
        "installed.\nE   You can install this with:\nE       $ pip install httpx\n",
        "undeclared",
        "A dependency needs httpx, but the project does not declare it.",
    ),
    "optional package of Django": Case(
        PY,
        "django.core.management.base.SystemCheckError: SystemCheckError: System check identified "
        "some issues:\n\nERRORS:\nblog.Post.image: (fields.E210) Cannot use ImageField because "
        "Pillow is not installed.\n\tHINT: Get Pillow at https://pypi.org/project/Pillow/ or run "
        'command "python -m pip install Pillow".\n',
        "undeclared",
        "A dependency needs Pillow, but the project does not declare it.",
    ),
    "database driver of Django": Case(
        PY,
        "django.core.exceptions.ImproperlyConfigured: Error loading MySQLdb module.\n"
        "Did you install mysqlclient?",
        "undeclared",
        "A dependency needs mysqlclient, but the project does not declare it.",
    ),
    "extra of pydantic": Case(
        PY,
        "ImportError: email-validator is not installed, run `pip install 'pydantic[email]'`",
        "undeclared",
        "A dependency needs pydantic[email], but the project does not declare it.",
        "Add pydantic[email] to requirements.txt.",
    ),
    "extra of gymnasium": Case(
        PY,
        "gymnasium.error.DependencyNotInstalled: pygame is not installed, run "
        '`pip install "gymnasium[classic-control]"`',
        "undeclared",
        "A dependency needs gymnasium[classic-control], but the project does not declare it.",
    ),
    "optional package of plotly": Case(
        PY,
        "ValueError: Mime type rendering requires nbformat>=4.2.0 but it is not installed",
        "undeclared",
        "A dependency needs nbformat, but the project does not declare it.",
    ),
    # files that something else makes, or that people download
    "model that another program creates": Case(
        {**MODEL, "train.py": TRAINING},
        NO_MODEL,
        "run-first",
        "app.py:2 needs model.pkl, which train.py creates.",
        "Say in the README that people start train.py first, or add model.pkl.",
        step="start",
        details=("Nothing tells people to start train.py first.",),
    ),
    "model that the README tells people to create": Case(
        {**MODEL, "train.py": TRAINING, "README.md": "First `python train.py`."},
        NO_MODEL,
        "run-first",
        "app.py:2 needs model.pkl, which train.py creates.",
        step="start",
        fault="known",
    ),
    "path of the model in another file": Case(
        {
            **MODEL,
            "config.py": "MODEL = 'model.pkl'\n",
            "train.py": "import config, joblib\njoblib.dump([1], config.MODEL)\n",
        },
        NO_MODEL,
        "run-first",
        "app.py:2 needs model.pkl, which train.py creates.",
        step="start",
    ),
    "model that only a function would create": Case(
        {**MODEL, "store.py": "import joblib\ndef save(m):\n    joblib.dump(m, 'model.pkl')\n"},
        NO_MODEL,
        "missing-file",
        "app.py:2 needs model.pkl, which is not in the project.",
        step="start",
    ),
    "model to download": Case(
        {**MODEL, "README.md": "Download model.pkl from https://example.com/m and put it here."},
        NO_MODEL,
        "missing-file",
        "app.py:2 needs model.pkl, which README.md tells people to get first.",
        step="start",
        fault="room",
    ),
    "data set to download, excluded by git": Case(
        {
            **MODEL,
            ".gitignore": "*.pkl\n",
            "README.md": "Download the weights:\nhttps://example.com/weights\n",
        },
        NO_MODEL,
        "missing-file",
        "app.py:2 needs model.pkl, which README.md tells people to get first.",
        step="start",
        fault="room",
    ),
    "model that the README only lists": Case(
        {**MODEL, "README.md": "```\n|- app.py\n|- model.pkl\n```\n"},
        NO_MODEL,
        "missing-file",
        "app.py:2 needs model.pkl, which is not in the project.",
        "Add model.pkl, or explain in the README where to get it.",
        step="start",
    ),
    "folder of a data set to download": Case(
        {
            "requirements.txt": "torch\n",
            "train.py": "import torch\nload('./mvtec/bottle/train')\n",
            "README.md": "Download the [data](https://example.com/data) into the folder mvtec/.\n",
        },
        TRACE.format(file="train.py", line=2)
        + "FileNotFoundError: [Errno 2] No such file or directory: './mvtec/bottle/train'",
        "missing-file",
        "train.py:2 needs mvtec/bottle/train, which README.md tells people to get first.",
        step="start",
        fault="room",
    ),
    "file that a build makes from its neighbour": Case(
        {
            **JS,
            ".gitignore": "src/patches/*.js\n",
            "src/App.js": "import x from './patches/x.js'\n",
            "src/patches/src/x.ts": "",
        },
        "error: Cannot find module './patches/x.js' from '$PROJECT/src/App.js'\n",
        "generated",
        "src/App.js needs src/patches/x.js, which a step of the project makes, as "
        "src/patches/src/x.ts shows. This check did not run that step.",
        step="start",
        fault="room",
    ),
    "folder with packages of its own": Case(
        {
            "package.json": '{"scripts": {"test": "npm test --prefix app"}}',
            "app/package.json": '{"dependencies": {"express": "^5"}}',
            "app/server.js": "import express from 'express'\n",
        },
        "Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'express' imported from "
        "$PROJECT/app/server.js\n",
        "not-installed",
        "app has packages of its own, which have to be installed there too.",
        fault="known",
    ),
    "scripts of folders with packages of their own": Case(
        {
            "package.json": '{"scripts": {"test": "npm run build --prefix one/code && '
            'npm run build --prefix two"}, "devDependencies": {"tsx": "1"}}',
            "one/code/package.json": '{"devDependencies": {"typescript": "^7"}}',
            "two/package.json": '{"devDependencies": {"typescript": "^7"}}',
        },
        "> npm run build --prefix one/code && npm run build --prefix two\n\n> build\n> tsc\n\n"
        "sh: 1: tsc: not found\n",
        "not-installed",
        "one/code and two have packages of their own, which have to be installed there too.",
        fault="known",
    ),
    "path for Windows": Case(
        {
            "UnitTests/T.cs": "",
            "UnitTests/T.csproj": "<Project/>",
            "UnitTests/TestDocs/auto_open_test.xls": "",
        },
        "  System.IO.FileNotFoundException : Could not find file "
        "'$PROJECT/UnitTests/bin/Debug/net5.0/TestDocs\\auto_open_test.xls'.\n",
        "windows-path",
        "It uses the path TestDocs\\auto_open_test.xls, which only Windows understands.",
    ),
    "tests for a program that is not running": Case(
        JS,
        ". test:e2e: Error: Timed out waiting for: http://localhost:8080\n",
        "own-server",
        "Its tests talk to a program at localhost:8080, and nothing was running there.",
        fault="room",
    ),
    "tests for a program that is not running, without its address": Case(
        JS,
        "  1) login\n     Error: ECONNREFUSED: Connection refused\n" * 4,
        "own-server",
        "Its tests talk to a program that was not running here.",
        fault="room",
    ),
    "one command of a script installs what is missing": Case(
        {
            "agent.py": "import fastapi\nimport pydantic\n",
            "scripts/setup.sh": '"$VENV/bin/pip" install --quiet \\\n'
            "    'browser-use==0.11.9' \\\n    'fastapi>=0.100.0'\n",
        },
        ">>> import fastapi\n"
        + LINES
        + "ModuleNotFoundError: No module named 'fastapi'\n>>> import pydantic\n"
        + LINES
        + "ModuleNotFoundError: No module named 'pydantic'\n",
        "not-installed",
        "Only scripts/setup.sh tells people to install browser-use and fastapi.",
        step="imports",
        fault="known",
    ),
    "program that a script installs with apt": Case(
        {
            "requirements.txt": "flask\n",
            "agent.py": "import subprocess\nsubprocess.Popen(['x11vnc'])\n",
            "scripts/setup.sh": "sudo apt-get install -y -qq xvfb x11vnc novnc || true\n",
        },
        "FileNotFoundError: [Errno 2] No such file or directory: 'x11vnc'\n",
        "system-package",
        "It needs the program x11vnc, as scripts/setup.sh says.",
        step="start",
        command="python agent.py",
        fault="known",
    ),
    "mocks for an older Java": Case(
        {"pom.xml": "<project/>"},
        "Caused by: java.lang.IllegalArgumentException: Java 21 (65) is not supported by the "
        "current version of Byte Buddy which officially supports Java 20 (64) - update Byte Buddy "
        "or set net.bytebuddy.experimental as a VM property\n",
        "runtime-version",
        "The library that its tests use for mocks is too old for Java 21.",
        "echo 17 > .java-version",
    ),
    "Java version that a badge names": Case(
        {
            "pom.xml": "<project/>",
            "README.md": '<img src="https://img.shields.io/static/v1?label=openjdk&message=8">\n',
        },
        "java.lang.IllegalAccessError: class lombok.javac.apt.LombokProcessor cannot access "
        "class com.sun.tools.javac.processing.JavacProcessingEnvironment\n",
        "runtime-version",
        "The project's Lombok is too old for Java 21, as README.md says.",
        step="build",
        fault="known",
    ),
    "node-sass for an older Node": Case(
        {"package.json": '{"name": "shop", "dependencies": {"node-sass": "4.14.1"}}'},
        "error $PROJECT/node_modules/node-sass: Command failed.\n"
        "gyp verb `which` failed Error: not found: python\n"
        'gyp ERR! stack Error: Can\'t find Python executable "python", you can set the PYTHON env '
        "variable.\n",
        "runtime-version",
        "The project's node-sass 4.14.1 is too old for Node 22.",
        "echo 14 > .nvmrc",
        step="install",
    ),
    "PostgreSQL through a socket": Case(
        {"requirements.txt": "psycopg2\n", "app.py": "import psycopg2\n"},
        "django.db.utils.OperationalError: connection to server on socket "
        '"/var/run/postgresql/.s.PGSQL.5432" failed: No such file or directory\n',
        "service",
        "It needs PostgreSQL on port 5432, and nothing tells people to start it.",
        step="start",
        command="python app.py",
    ),
    "cmake for a crate": Case(
        {"Cargo.toml": "[package]\nname = 'a'\n"},
        "  failed to execute command: No such file or directory (os error 2)\n"
        "  is `cmake` not installed?\n",
        "system-package",
        "It needs the program cmake, which most computers have.",
        fault="known",
    ),
    "C++20 without Ninja": Case(
        {"CMakeLists.txt": "project(a CXX)\n", "a.cpp": ""},
        'CMake Error in CMakeLists.txt:\n  The target named "a" has C++ sources that may use '
        "modules, but\n  modules are not supported by this generator:\n\n    Unix Makefiles\n",
        "generator",
        "It uses C++20, and CMake 3.28 and newer can build that with Ninja only, not with make.",
        "cmake -S . -B build -G Ninja",
        step="build",
    ),
    "program that a script calls by its path": Case(
        {"Makefile": "all:\n\t./scripts/translate.sh\n", "scripts/translate.sh": ""},
        "./scripts/translate.sh: line 9: /usr/bin/msgfmt: No such file or directory\n",
        "system-package",
        "It needs the program msgfmt, and nothing tells people to install it.",
        step="build",
    ),
    "library from a program on the computer": Case(
        {
            "build.gradle": 'def jar = "$home/Hytale/HytaleServer.jar"\n'
            "dependencies { implementation(files(jar)) }\n",
            "src/main/java/Books.java": "import com.hypixel.hytale.component.A;\n",
        },
        "$PROJECT/src/main/java/Books.java:1: error: package com.hypixel.hytale.component does "
        "not exist\n",
        "other-program",
        "src/main/java/Books.java:1 uses com.hypixel.hytale.component, which build.gradle takes "
        "from a program on the computer. This check does not have it.",
        step="build",
        fault="room",
    ),
    "library that only Windows has": Case(
        {"CMakeLists.txt": "project(a CXX)\ntarget_link_libraries(a ws2_32)\n", "a.cpp": ""},
        "/usr/bin/ld: cannot find -lws2_32: No such file or directory\n",
        "windows-only",
        "The program is linked with ws2_32, which only Windows has.",
        step="build",
    ),
    "conda environment from Windows": Case(
        {
            "environment.yml": "dependencies:\n  - python=3.9\n  - vs2015_runtime=14.27=h1\n",
            "a.py": "",
        },
        "error    libmamba Could not solve for environment specs\n    The following package could "
        "not be installed\n    └─ vs2015_runtime 14.27** h1 does not exist (perhaps a typo).\n",
        "own-computer-line",
        "environment.yml lists packages for Windows, such as vs2015_runtime, so only Windows can "
        "use it.",
        "conda env export --from-history > environment.yml",
        step="install",
    ),
    "conda environment with exact builds": Case(
        {
            "environment.yml": "dependencies:\n  - python=3.9.1=h12_0\n  - boltons=23.0=py39_0\n",
            "a.py": "",
        },
        "    ├─ boltons 23.0** py39_0 does not exist (perhaps a typo or a missing channel);\n",
        "own-computer-line",
        "environment.yml names the exact builds of one computer, and conda cannot find boltons.",
        step="install",
    ),
    "conda environment that grew old": Case(
        {
            "environment.yml": "dependencies:\n  - conda=24.5=py312_0\n  - menuinst=2.1=py312_0\n",
            "a.py": "",
        },
        "error    libmamba Could not solve for environment specs\n"
        "    ├─ certifi =2024.6.2 py312_0 is requested and can be installed;\n",
        "own-computer-line",
        "environment.yml names the exact builds of one computer, and they do not fit together any "
        "more.",
        step="install",
    ),
    "conda package that does not exist": Case(
        {"environment.yml": "dependencies:\n  - python=3.9\n  - numpi=1.0\n", "a.py": ""},
        "    └─ numpi 1.0**  does not exist (perhaps a typo or a missing channel).\n",
        "no-such-version",
        "environment.yml:3 asks for numpi=1.0, which conda cannot find.",
        step="install",
    ),
    "package that needs another one while it is built": Case(
        {"requirements.txt": "mmyolo\n", "a.py": ""},
        "Collecting mmyolo@ git+https://github.com/onuralpszr/mmyolo.git\n"
        "  Getting requirements to build wheel: finished with status 'error'\n"
        '        File "/tmp/pip-build-env-2juk/overlay/lib/setuptools/build_meta.py", line 317\n'
        "      ModuleNotFoundError: No module named 'torch'\n",
        "build-needs",
        "mmyolo needs torch while it is built, but does not say so, and pip builds it without.",
        "pip install torch",
        step="install",
    ),
    "GTK without a screen": Case(
        {"Cargo.toml": "[package]\nname = 'a'\n"},
        'init_test failed: BoolError { message: "Failed to initialize GTK" }\n',
        "display",
        "It opens a window, and the clean room has no screen.",
        fault="room",
    ),
    "mod for a game": Case(
        {"Mod.csproj": "<Project/>", "Source/Bill.cs": "using Verse;\nusing UnityEngine;\n"},
        "$PROJECT/Source/Bill.cs(2,7): error CS0246: The type or namespace name 'UnityEngine' "
        "could not be found (are you missing a using directive?)\n",
        "other-program",
        "Source/Bill.cs:2 needs UnityEngine, which comes with Unity. This check does not have it.",
        step="build",
        fault="room",
    ),
    "package from another list": Case(
        {
            "hooks/home.py": "import mkdocs\n",
            "requirements-docs.txt": "mkdocs-material>=9.5\n",
        },
        TRACE.format(file="hooks/home.py", line=1)
        + "ModuleNotFoundError: No module named 'mkdocs'",
        "other-list",
        "requirements-docs.txt lists more packages, and hooks/home.py:1 needs them.",
        step="imports",
        fault="known",
    ),
    "environment of another project": Case(
        {
            **LOOSE,
            "README.md": "The environment of this code is the same as the DCASE 2022 baseline.\n",
        },
        LINES + "ModuleNotFoundError: No module named 'numpy'\n",
        "not-installed",
        "README.md says that the environment is that of another project. Installed here: numpy.",
        step="imports",
        fault="known",
    ),
    "notebooks for Colab": Case(
        {
            "a.ipynb": '{"cells": [{"cell_type": "code", "source": ["import numpy"]}, '
            '{"cell_type": "markdown", "source": ["https://colab.research.google.com/a"]}]}',
        },
        LINES + "ModuleNotFoundError: No module named 'numpy'\n",
        "not-installed",
        "Its notebooks run in Google Colab, which already has numpy.",
        step="imports",
        fault="known",
    ),
    "program beside notebooks for Colab": Case(
        {
            "a.ipynb": '{"cells": [{"cell_type": "code", "source": ["import numpy"]}, '
            '{"cell_type": "markdown", "source": ["https://colab.research.google.com/a"]}]}',
            "plot.py": "import numpy\n",
        },
        TRACE.format(file="plot.py", line=1) + "ModuleNotFoundError: No module named 'numpy'\n",
        "undeclared",
        "plot.py:1 imports numpy, but the project does not declare it.",
        step="imports",
    ),
    "script that installs packages": Case(
        {
            "server.py": "import fastapi\n",
            "setup.sh": 'python3 -m venv "$V"\n"$V/bin/pip" install --quiet fastapi uvicorn\n',
        },
        TRACE.format(file="server.py", line=1) + "ModuleNotFoundError: No module named 'fastapi'",
        "not-installed",
        "server.py:1 imports fastapi, and only setup.sh tells people to install it.",
        step="imports",
        fault="known",
    ),
    "two versions of one package": Case(
        {"requirements.txt": "pillow==9.5.0\nflask\nPillow==10.3.0  # new\n", "app.py": ""},
        "Because you require pillow==9.5.0 and pillow==10.3.0, your requirements cannot fit.\n",
        "conflict",
        "requirements.txt:3 asks for Pillow 10.3.0, but requirements.txt:1 asks for Pillow 9.5.0.",
        step="install",
        command="pip install -r requirements.txt",
    ),
    "ROS": Case(
        {"tracker/CMakeLists.txt": "\n" * 20},
        "CMake Error at CMakeLists.txt:14 (find_package):\n  By not providing\n"
        '  Could not find a package configuration file provided by "ament_cmake" with\n',
        "other-program",
        "tracker/CMakeLists.txt:14 needs ament_cmake, so it is built inside ROS. "
        "This check does not have ROS.",
        step="build",
        fault="room",
    ),
    "unusual library for CMake": Case(
        {"CMakeLists.txt": "\n" * 40, "README.md": "Install OpenFHE first.\n"},
        "CMake Error at CMakeLists.txt:35 (find_package):\n  Could not find a package\n"
        '  configuration file provided by "OpenFHE" with any\n',
        "library",
        "CMakeLists.txt:35 needs the library OpenFHE, as README.md says. "
        "This check does not know how to install it.",
        step="build",
        fault="room",
    ),
    "usual library for CMake": Case(
        {"CMakeLists.txt": "\n" * 40, "README.md": "Needs Eigen3.\n"},
        "CMake Error at CMakeLists.txt:35 (find_package):\n"
        '  Could not find a package configuration file provided by "Eigen3" with any\n',
        "system-package",
        "CMakeLists.txt:35 needs the library Eigen3, as README.md says.",
        step="build",
        fault="known",
    ),
    "OpenCL for a Rust program": Case(
        {"Cargo.toml": "[package]\nname = 'a'\n"},
        "  = note: rust-lld: error: unable to find library -lOpenCL\n",
        "system-package",
        "It needs the library OpenCL, and nothing tells people to install it.",
        "Mention it in the README: sudo apt install ocl-icd-opencl-dev",
        step="build",
    ),
    "PHPUnit that nothing installs": Case(
        {"composer.json": '{"require": {"php": ">=8.4"}}', "phpunit.xml.dist": ""},
        "bash: line 2: vendor/bin/phpunit: No such file or directory\n",
        "not-installed",
        "composer.json does not list PHPUnit, which the project's tests need. "
        "It was installed here to run them.",
        fault="known",
    ),
}


def test_a_path_in_the_name_of_a_test_that_passed_is_no_problem() -> None:
    files = {"tests/test_a.py": "URL = 'whoosh:///home/search/index'\n"}
    output = "tests/test_a.py::test_url[whoosh:///home/search/index] PASSED [ 97%]\n"

    assert explain(files, output, step="test", command="pytest") is None


def test_an_environment_is_not_always_a_variable() -> None:
    output = "  - @ConditionalOnJndi JNDI environment is not available (OnJndiCondition)\n"

    assert explain({"pom.xml": "<project/>"}, output, step="test") is None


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
        **case.options,  # type: ignore[arg-type]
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
    "build output that a test wants": (
        {**JS, ".gitignore": "dist-electron\n"},
        "Error: Cannot find module '../dist-electron/worker.cjs' from 'src/App.js'\n"
        "Tests:       1 failed, 8 passed, 9 total\n",
    ),
    "java message inside a test": (
        {**GRADLE, "src/test/java/T.java": ""},
        "T > a FAILED\n  A compiled by a more recent version of the Java Runtime (class file "
        "version 61.0)\n58 tests completed, 12 failed\n",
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


@pytest.mark.parametrize(
    ("system", "fix"),
    [("linux", "chmod +x run.sh"), ("win32", "git update-index --chmod=+x run.sh")],
)
def test_how_a_script_is_marked_depends_on_the_system(
    monkeypatch: pytest.MonkeyPatch, system: str, fix: str
) -> None:
    monkeypatch.setattr(sys, "platform", system)
    output = "bash: line 2: ./run.sh: Permission denied\n"

    cause = explain({**PY, "run.sh": "#!/bin/sh\n"}, output, command="./run.sh")

    assert cause is not None and cause.fix == (fix,)


def test_a_program_is_installed_as_the_readme_says() -> None:
    files = {
        "package.json": '{"scripts": {"test": "grunt"}}',
        "README.md": "Run `gem update --system && gem install compass` to install Compass.\n",
    }
    output = "/bin/sh: 1: compass: not found\n"

    cause = explain(files, output, step="test")
    here = explain(files, output, step="test", local=True)

    assert cause is not None and here is not None
    assert (cause.id, cause.fault) == ("system-package", "known")
    assert cause.repairs[0].kind == "admin"
    assert cause.repairs[0].values[-1] == "gem install --no-document compass"
    assert here.repairs == ()


def test_libraries_have_the_name_of_their_package() -> None:
    assert pkg_config_package("wayland-client") == "libwayland-dev"
    assert pkg_config_package("libcurl") == linker_package("curl") == "libcurl4-openssl-dev"
    assert pkg_config_package("libpng") == "libpng-dev"


def test_a_library_that_was_installed_can_be_too_old() -> None:
    from worksthere.trial.causes import Evidence, diagnose
    from worksthere.trial.planner import project_folder
    from worksthere.trial.rooms import Outcome

    from .trial_projects import MemoryTree, plan_part

    tree = MemoryTree({"go.mod": "module a\n\ngo 1.25\n", "main.go": "package main\n"})
    part = plan_part(tree)
    output = "./vips.h:592:178: error: unknown type name 'VipsForeignPdfPageBox'; did you mean"
    evidence = Evidence(
        Facts(tree), part, part.steps[-1], Outcome(1, 1.0, output), project_folder(tree)
    )
    before = diagnose(evidence)
    evidence.known = {("system-package", "libvips-dev")}
    cause = diagnose(evidence)

    assert before is None or before.id != "room-version"
    assert cause is not None
    assert (cause.id, cause.fault) == ("room-version", "room")
    assert cause.headline == (
        "The clean room's libvips is too old for the project: it has no VipsForeignPdfPageBox."
    )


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


@pytest.mark.parametrize(
    "output",
    [
        "Failed to download phpunit/phpunit from dist: curl error 7 while downloading "
        "https://api.github.com/repos/a/b/zipball/1: Failed to connect to api.github.com port 443 "
        "after 0 ms: Could not connect to server",
        "curl: (56) Recv failure: Connection reset by peer",
        "error: RPC failed; curl 92 HTTP/2 stream 5 was not closed cleanly",
        "fatal: unable to access 'https://github.com/a/b/': The requested URL returned error: 503",
        "E: Failed to fetch http://deb.debian.org/debian/pool/main/g/git.deb  "
        "Could not connect to deb.debian.org:80 (1.2.3.4), connection timed out",
        "E: Failed to fetch http://deb.debian.org/a.gz  File has unexpected size (1 != 2). "
        "Mirror sync in progress?",
        "ERROR: HTTP error 502 while getting https://files.pythonhosted.org/packages/a.whl",
        "pip._vendor.urllib3.exceptions.ProtocolError: "
        "('Connection broken: IncompleteRead(1 bytes read, 2 more expected)'",
        "  Caused by: error sending request for url (https://pypi.org/simple/six/)",
        "npm error code E503\nnpm error 503 Service Unavailable - GET https://registry.npmjs.org/a",
        "npm error network request to https://registry.npmjs.org/ms failed: read ECONNRESET",
        "ERR_PNPM_META_FETCH_FAIL  GET https://registry.npmjs.org/ms: request failed",
        "info There appears to be trouble with your network connection. Retrying...",
        "warning: spurious network error (3 tries remaining): [28] Timeout was reached\n"
        "  network failure seems to have happened\n",
        "error NU1301: Unable to load the service index for source "
        "https://api.nuget.org/v3/index.json.",
        "Could not reach host index.rubygems.org. Check your network connection and try again.",
        "> Could not GET 'https://repo.maven.apache.org/maven2/a/a.pom'. "
        "Received status code 502 from server: Bad Gateway",
        "Could not transfer artifact a:b:pom:1 from/to central (https://repo.maven.apache.org/"
        "maven2): Connection reset",
        'go: a.b/c@v1: Get "https://proxy.golang.org/a.b/c/@v/v1.mod": dial tcp 1.2.3.4:443: '
        "i/o timeout",
        "Your requirements could not be resolved: GitHub API limit (60 calls/hr) is exhausted, "
        "could not fetch https://api.github.com/repos/a/b.",
    ],
)
def test_a_download_that_failed_is_recognised(output: str) -> None:
    cause = explain(PY, output, step="install")

    assert cause is not None
    assert (cause.id, cause.fault) == ("network", "room")
    assert cause.details and cause.details[0]


@pytest.mark.parametrize(
    "output",
    [
        "requests.exceptions.HTTPError: 404 Client Error for url: https://example.com/a",
        "fatal: unable to access 'https://github.com/a/b/': The requested URL returned error: 404",
        "AssertionError: http://localhost:5000/health: connection refused",
        "npm error code E404\nnpm error 404 Not Found - GET https://registry.npmjs.org/wrthre",
        "curl: (22) The requested URL returned error: 404",
        "error NU1301: The source https://nuget.example.com/v3 wants a password (401)",
    ],
)
def test_an_answer_from_a_server_is_not_a_failed_download(output: str) -> None:
    cause = explain(PY, output, step="install")

    assert cause is None or cause.id != "network"
