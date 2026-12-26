"""Small projects for the real clean room: healthy ones, and one for every cause.

Each broken project is also repaired and checked again, so every cause is shown to be
found in its example and to be silent once the project is healthy.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

FILES = Path(__file__).parent / "files"


@dataclass(frozen=True)
class Sample:
    """One project, what it does and what the check has to say about it."""

    group: str
    name: str
    files: Mapping[str, str | bytes]
    verdict: str = "works"
    # The causes, in the order in which they are found, and a part of the first message.
    causes: tuple[str, ...] = ()
    says: str = ""
    # Tests that pass in total; None when the tool cannot know.
    passed: int | None = None
    # Files of this computer that git does not have.
    only_here: Mapping[str, str] = field(default_factory=dict)
    executable: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    # Parts of the expected warnings.  A healthy project has none.
    warns: tuple[str, ...] = ()
    # What a person changes after "worksthere fix", and what the next check says.
    by_hand: Mapping[str, str] = field(default_factory=dict)
    afterwards: str = "works"
    options_afterwards: tuple[str, ...] = ()
    # Programs that "worksthere fix" starts on this computer.
    needs: tuple[str, ...] = ()
    # Other expected parts of the result.
    headline: str = ""
    blocked: str = ""
    notes: tuple[str, ...] = ()
    limit: int = 900

    @property
    def id(self) -> str:
        return f"{self.group}-{self.name}"


def _json(value: object) -> str:
    return json.dumps(value, indent=2) + "\n"


def _notebook(*cells: str) -> str:
    """A notebook as people commit it: never run, or with its output removed."""

    made = [
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": text.splitlines(keepends=True),
        }
        for text in cells
    ]
    title = {"cell_type": "markdown", "metadata": {}, "source": ["# Analysis"]}
    kernel = {"display_name": "myenv", "language": "python", "name": "myenv"}
    return _json(
        {
            "cells": [title, *made],
            "metadata": {"kernelspec": kernel, "language_info": {"name": "python"}},
            "nbformat": 4,
            "nbformat_minor": 4,
        }
    )


# --- Python ----------------------------------------------------------------------------

ADD = "def add(a, b):\n    return a + b\n"
ADD_TESTS = """\
from calc import add


def test_numbers():
    assert add(2, 3) == 5


def test_words():
    assert add("a", "b") == "ab"
"""
CALC = {"calc.py": ADD, "test_calc.py": ADD_TESTS}

PYTHON = [
    Sample(
        "python",
        "pip",
        {**CALC, "requirements.txt": "six==1.17.0\npytest==8.4.2\n"},
        passed=2,
        headline="A fresh clone installs and passes its tests.",
    ),
    Sample(
        "python",
        "standard-library",
        {
            "calc.py": ADD,
            "tests/__init__.py": "",
            "tests/test_calc.py": (
                "import unittest\n\nfrom calc import add\n\n\n"
                "class AddTest(unittest.TestCase):\n"
                "    def test_add(self):\n        self.assertEqual(add(1, 1), 2)\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "python",
        "package",
        {
            "pyproject.toml": (
                '[build-system]\nrequires = ["setuptools>=77"]\n'
                'build-backend = "setuptools.build_meta"\n\n'
                '[project]\nname = "calc"\nversion = "0.1.0"\nrequires-python = ">=3.10"\n\n'
                '[project.optional-dependencies]\ntest = ["pytest"]\n'
            ),
            "src/calc/__init__.py": ADD,
            "tests/test_calc.py": ADD_TESTS,
        },
        passed=2,
    ),
    Sample(
        "python",
        "uv",
        {
            **CALC,
            "pyproject.toml": (
                '[project]\nname = "calc"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
                'dependencies = ["six"]\n\n[dependency-groups]\ndev = ["pytest"]\n\n'
                '[tool.pytest.ini_options]\npythonpath = ["."]\n'
            ),
            "uv.lock": (FILES / "uv.lock").read_text(encoding="utf-8"),
        },
        passed=2,
    ),
    Sample(
        "python",
        "poetry",
        {
            **CALC,
            "pyproject.toml": (
                '[tool.poetry]\nname = "calc"\nversion = "0.1.0"\ndescription = ""\n'
                'authors = ["Someone <someone@example.com>"]\npackage-mode = false\n\n'
                '[tool.poetry.dependencies]\npython = "^3.12"\nsix = "^1.17"\n\n'
                '[tool.poetry.group.dev.dependencies]\npytest = "^8"\n'
            ),
        },
        passed=2,
    ),
    Sample(
        "python",
        "pipenv",
        {
            **CALC,
            "Pipfile": (
                '[[source]]\nurl = "https://pypi.org/simple"\nverify_ssl = true\nname = "pypi"\n\n'
                '[packages]\nsix = "*"\n\n[dev-packages]\npytest = "*"\n\n'
                '[requires]\npython_version = "3.12"\n'
            ),
        },
        passed=2,
    ),
    Sample(
        "python",
        "conda",
        {
            **CALC,
            "environment.yml": (
                "name: calc\nchannels:\n  - conda-forge\ndependencies:\n"
                "  - python=3.12\n  - pytest\n  - six\n"
            ),
        },
        passed=2,
    ),
    Sample(
        "python",
        "tox",
        {
            **CALC,
            "tox.ini": (
                "[tox]\nenvlist = py312\nno_package = true\n\n"
                "[testenv]\ndeps = pytest\ncommands = pytest {posargs}\n"
            ),
        },
        passed=2,
    ),
    Sample(
        "python",
        "hatch",
        {
            "pyproject.toml": (
                '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n'
                '[project]\nname = "calc"\nversion = "0.1.0"\n\n'
                '[tool.hatch.envs.default]\ndependencies = ["pytest"]\n\n'
                '[tool.hatch.envs.default.scripts]\ntest = "pytest {args:tests}"\n'
            ),
            "src/calc/__init__.py": ADD,
            "tests/test_calc.py": ADD_TESTS,
        },
        passed=2,
    ),
    Sample(
        "python",
        "script",
        {
            "main.py": "import six\n\nprint('Python', six.PY3)\n",
            "requirements.txt": "six\n",
        },
        headline="A fresh clone installs and starts. It has no tests.",
    ),
    Sample(
        "python",
        "web-server",
        {
            "app.py": (
                "from flask import Flask\n\napp = Flask(__name__)\n\n\n"
                "@app.route('/')\ndef home():\n    return 'Hello'\n\n\n"
                "if __name__ == '__main__':\n    app.run()\n"
            ),
            "requirements.txt": "flask>=3\n",
        },
        headline="A fresh clone installs and starts. It has no tests.",
    ),
    Sample(
        "python",
        "command",
        {
            "pyproject.toml": (
                '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n'
                '[project]\nname = "todo"\nversion = "1.0"\ndependencies = ["six"]\n\n'
                '[project.scripts]\ntodo = "todo:main"\n'
            ),
            "todo/__init__.py": (
                "import argparse\n\nimport six\n\n\ndef main():\n"
                "    parser = argparse.ArgumentParser()\n    parser.add_argument('name')\n"
                "    print(six.u(parser.parse_args().name))\n"
            ),
        },
        headline="A fresh clone installs and starts. It has no tests.",
    ),
    Sample(
        "python",
        "packages-in-the-readme",
        {
            "app.py": "import six\n\nprint(six.__name__)\n",
            "README.md": "# App\n\n```bash\n$ pip install six\n$ python app.py\n```\n",
        },
        headline="A fresh clone installs and starts. It has no tests.",
        notes=("Only README.md says which packages to install.",),
    ),
    Sample(
        "python",
        "library-without-tests",
        {
            "setup.py": (
                "from setuptools import find_packages, setup\n\n"
                "setup(name='shapes', version='1.0', packages=find_packages(), "
                "install_requires=['six'])\n"
            ),
            "shapes/__init__.py": "from .square import area\n",
            "shapes/square.py": "import six\n\n\ndef area(x):\n    return x * x\n",
            "noxfile.py": "import nox\n\n\n@nox.session\ndef lint(session):\n    pass\n",
        },
        headline="A fresh clone installs, and everything it imports is there.",
    ),
    Sample(
        "python",
        "add-on-of-another-program",
        {"addon.py": "import bpy\n\n\ndef register():\n    print(bpy.app.version)\n"},
        headline="Every file is valid.",
        notes=("addon.py runs only in Blender",),
    ),
    Sample(
        "python",
        "django",
        {
            "manage.py": (
                "import os\nimport sys\n\nif __name__ == '__main__':\n"
                "    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'site_one.settings')\n"
                "    from django.core.management import execute_from_command_line\n\n"
                "    execute_from_command_line(sys.argv)\n"
            ),
            "site_one/__init__.py": "",
            "site_one/settings.py": (
                "SECRET_KEY = 'only for this example'\nINSTALLED_APPS = ['notes']\n"
                "DATABASES = {\n    'default': {\n"
                "        'ENGINE': 'django.db.backends.sqlite3',\n"
                "        'NAME': 'db.sqlite3',\n    }\n}\n"
                "DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'\n"
            ),
            "notes/__init__.py": "",
            "notes/models.py": (
                "from django.db import models\n\n\nclass Note(models.Model):\n"
                "    text = models.CharField(max_length=100)\n"
            ),
            "notes/tests.py": (
                "from django.test import TestCase\n\nfrom .models import Note\n\n\n"
                "class NoteTests(TestCase):\n    def test_note(self):\n"
                "        Note.objects.create(text='hi')\n"
                "        self.assertEqual(Note.objects.count(), 1)\n"
            ),
            "requirements.txt": "Django>=5\n",
        },
        passed=1,
    ),
    Sample(
        "python",
        "workflow-and-database",
        {
            ".github/workflows/tests.yml": """\
name: Tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:17
        env:
          POSTGRES_PASSWORD: secret
        ports: ["5432:5432"]
        options: >-
          --health-cmd pg_isready --health-interval 5s --health-timeout 5s --health-retries 10
    strategy:
      matrix:
        python-version: ["3.11", "3.12"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
      - run: |
          python -m pip install --upgrade pip
          pip install -r requirements.txt
      - name: Test
        run: pytest -q
        env:
          DATABASE_URL: postgresql://postgres:secret@localhost:5432/postgres
""",
            "requirements.txt": "psycopg2-binary\npytest\n",
            "test_database.py": (
                "import os\n\nimport psycopg2\n\n\ndef test_one():\n"
                "    with psycopg2.connect(os.environ['DATABASE_URL']) as connection:\n"
                "        cursor = connection.cursor()\n"
                "        cursor.execute('select 1')\n"
                "        assert cursor.fetchone() == (1,)\n"
            ),
        },
        passed=1,
    ),
]

# --- what the clean room promises ------------------------------------------------------

PRICES = "prices = [float(line) for line in open('data/prices.csv')]"
NOTEBOOKS = [
    Sample(
        "notebooks",
        "run-all",
        {
            "1 load.ipynb": _notebook(
                "%matplotlib inline\nimport matplotlib.pyplot as plt\nimport numpy as np",
                "from tools.maths import double",
                PRICES,
                "plt.plot(np.array(prices) * double(2));\n!echo $HOME",
            ),
            "2 result.ipynb": _notebook("import numpy as np\nnp.arange(3).sum()"),
            "more/deep.ipynb": _notebook("print(open('note.txt').read())"),
            "more/note.txt": "hello\n",
            "data/prices.csv": "1.5\n2.5\n",
            "tools/maths.py": "def double(x):\n    return 2 * x\n",
            "requirements.txt": "matplotlib\nnumpy\n",
        },
        headline="A fresh clone installs and runs its 3 notebooks.",
    ),
    Sample(
        "notebooks",
        "with-uv",
        {
            "pyproject.toml": (
                '[project]\nname = "study"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
                'dependencies = ["numpy"]\n'
            ),
            "study.ipynb": _notebook("import numpy as np", "np.arange(3).sum()"),
        },
        headline="A fresh clone installs and runs its notebook.",
    ),
    Sample(
        "notebooks",
        "data-not-committed",
        {".gitignore": "*.csv\n", "eda.ipynb": _notebook("import math", PRICES)},
        only_here={"data/prices.csv": "1.5\n2.5\n"},
        verdict="broken",
        causes=("not-committed",),
        says="eda.ipynb cell [2] uses data/prices.csv, which is not in git",
        headline="Works here, fails for everyone else.",
    ),
    Sample(
        "notebooks",
        "cells-in-another-order",
        {"eda.ipynb": _notebook("total = sum(prices)", "print(total)", "prices = [1, 2]")},
        verdict="broken",
        causes=("cell-order",),
        says="eda.ipynb cell [1] uses prices, which is only made later, in cell [3]",
        by_hand={"eda.ipynb": _notebook("prices = [1, 2]", "total = sum(prices)", "print(total)")},
    ),
    Sample(
        "notebooks",
        "packages-undeclared",
        {"eda.ipynb": _notebook("import numpy as np\nimport yaml", "yaml.safe_load('a: 1')")},
        verdict="broken",
        causes=("undeclared",),
        says="Nothing says which packages the project needs: numpy and PyYAML",
    ),
    Sample(
        "notebooks",
        "one-of-three-stops",
        {
            "a.ipynb": _notebook("print(1)"),
            "b.ipynb": _notebook("ages = {'ann': 3}", "ages['bob']"),
            "c.ipynb": _notebook("print(3)"),
        },
        verdict="broken",
        causes=("notebook-error",),
        says="b.ipynb cell [2] stops with KeyError: 'bob'",
        headline="A fresh clone cannot run 1 of its 3 notebooks.",
        by_hand={"b.ipynb": _notebook("ages = {'ann': 3}", "ages['ann']")},
    ),
    Sample(
        "notebooks",
        "file-in-google-drive",
        {"eda.ipynb": _notebook("text = open('/content/drive/MyDrive/a.txt').read()")},
        verdict="broken",
        causes=("missing-file",),
        says="which exists only in one person's Google Drive",
        by_hand={"eda.ipynb": _notebook("text = open('a.txt').read()"), "a.txt": "a\n"},
    ),
    Sample(
        "notebooks",
        "asks-for-input",
        {"quiz.ipynb": _notebook("name = input('Your name? ')", "print(name)")},
        headline="A fresh clone runs its notebook.",
        notes=("quiz.ipynb asks for typed input",),
    ),
    Sample(
        "notebooks",
        "language-model",
        {
            "words.ipynb": _notebook("import spacy", "nlp = spacy.load('en_core_web_sm')"),
            "requirements.txt": "spacy\n",
        },
        verdict="broken",
        causes=("language-data",),
        says="words.ipynb cell [2] needs the spaCy model en_core_web_sm",
        by_hand={"README.md": "Run `python -m spacy download en_core_web_sm` first.\n"},
        limit=1500,
    ),
]

ROOM = [
    Sample(
        "room",
        "isolation",
        {
            ".gitignore": ".env\n",
            "requirements.txt": "pytest\n",
            "test_room.py": '''\
"""Run inside the clean room: what can this project see of the computer?"""

import os
import pathlib
import socket


def test_the_secrets_stay_outside():
    assert not pathlib.Path(".env").exists()
    assert "only-here" not in "".join(os.environ.values())
    assert not pathlib.Path("notes.txt").exists()


def test_it_is_not_the_administrator():
    assert os.getuid() != 0
    try:
        pathlib.Path("/etc/passwd").open("a")
    except PermissionError:
        return
    raise AssertionError("could write to /etc/passwd")


def test_the_home_is_empty():
    home = pathlib.Path.home()
    assert not (home / ".ssh").exists()
    assert not (home / ".gitconfig").exists()
    assert not pathlib.Path("/var/run/docker.sock").exists()


def test_the_project_may_write_in_its_own_folder():
    pathlib.Path("made-here.txt").write_text("x")


def test_the_internet_is_there():
    socket.create_connection(("pypi.org", 443), timeout=20).close()
''',
        },
        only_here={".env": "PASSWORD=only-here\n", "notes.txt": "private\n"},
        passed=5,
    ),
    Sample(
        "room",
        "a-program-that-never-ends",
        {
            "requirements.txt": "pytest\n",
            "test_slow.py": "import time\n\n\ndef test_slow():\n    time.sleep(600)\n",
        },
        verdict="unknown",
        blocked="timeout",
        options=("--timeout", "20"),
    ),
    Sample(
        "room",
        "own-command",
        {"Makefile": "check:\n\t@echo all good\n", "data.txt": "1\n"},
        options=("--run", "make check"),
    ),
    Sample(
        "room",
        "failing-test",
        {
            **CALC,
            "calc.py": "def add(a, b):\n    return a + b if a != 2 else 4\n",
            "test_more.py": "import calc\n\n\ndef test_more():\n    assert calc.add(1, 1) == 2\n",
            "requirements.txt": "pytest\n",
        },
        verdict="broken",
        headline="A fresh clone installs, but 1 of 3 tests fails.",
        by_hand={"calc.py": ADD},
    ),
    Sample(
        "room",
        "same-files-twice",
        {
            "go.mod": "module example.com/hello\n\ngo 1.24\n",
            "main.go": 'package main\n\nimport "fmt"\n\nfunc main() { fmt.Println("hi") }\n',
            "main_test.go": (
                'package main\n\nimport "testing"\n\nfunc TestNothing(t *testing.T) {}\n'
            ),
        },
        options=("--twice",),
        passed=1,
        notes=("exactly the same files",),
    ),
    Sample(
        "room",
        "different-files-twice",
        {
            "Makefile": (
                'app: app.c\n\tgcc -DBUILT=\\"$$(date +%s%N)\\" -o app app.c\n\n'
                "test: app\n\t./app\n"
            ),
            "app.c": '#include <stdio.h>\nint main(void) { puts("built " BUILT); return 0; }\n',
        },
        verdict="broken",
        causes=("not-reproducible",),
        options=("--twice",),
        by_hand={"Makefile": 'app: app.c\n\tgcc -DBUILT=\\"once\\" -o app app.c\n'},
        options_afterwards=("--twice",),
    ),
]

# --- JavaScript and TypeScript ---------------------------------------------------------

JS_ADD = "exports.add = (a, b) => a + b;\n"
JS_TESTS = """\
const { test } = require('node:test');
const assert = require('node:assert');
const { add } = require('../calc');

test('numbers', () => assert.equal(add(2, 3), 5));
test('words', () => assert.equal(add('a', 'b'), 'ab'));
"""
JS_LOCK = _json(
    {
        "name": "calc",
        "version": "1.0.0",
        "lockfileVersion": 3,
        "requires": True,
        "packages": {
            "": {"name": "calc", "version": "1.0.0", "dependencies": {"ms": "^2.1.3"}},
            "node_modules/ms": {
                "version": "2.1.3",
                "resolved": "https://registry.npmjs.org/ms/-/ms-2.1.3.tgz",
                "integrity": (
                    "sha512-6FlzubTLZG3J2a/NVCAleEhjzq5oxgHyaCU9yYXvcLsvoVaHJq/"
                    "s5xXI6/XXP6tz7R9xAOtHnSO/tXtF3WRTlA=="
                ),
                "license": "MIT",
            },
        },
    }
)


def _package(**values: object) -> str:
    return _json({"name": "calc", "version": "1.0.0", **values})


JS = {
    "package.json": _package(scripts={"test": "node --test"}, dependencies={"ms": "^2.1.3"}),
    "package-lock.json": JS_LOCK,
    "calc.js": JS_ADD,
    "test/calc.test.js": JS_TESTS,
}

NODE = [
    Sample("node", "npm", JS, passed=2, headline="A fresh clone installs and passes its tests."),
    Sample(
        "node",
        "typescript",
        {
            "package.json": _package(
                scripts={"build": "tsc", "test": "node --test dist/calc.test.js"},
                devDependencies={"typescript": "^5.6.0", "@types/node": "^22.0.0"},
            ),
            "tsconfig.json": _json(
                {
                    "compilerOptions": {
                        "target": "es2022",
                        "module": "commonjs",
                        "outDir": "dist",
                        "strict": True,
                        "types": ["node"],
                    },
                    "include": ["src"],
                }
            ),
            "src/calc.ts": "export const add = (a: number, b: number): number => a + b;\n",
            "src/calc.test.ts": (
                "import { strictEqual } from 'node:assert';\nimport { test } from 'node:test';\n"
                "import { add } from './calc';\n\n"
                "test('numbers', () => strictEqual(add(2, 3), 5));\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "node",
        "jest-with-pnpm",
        {
            "package.json": _package(
                scripts={"test": "jest"},
                devDependencies={"jest": "^29.7.0"},
                packageManager="pnpm@10.18.0",
            ),
            "calc.js": JS_ADD,
            "calc.test.js": (
                "const { add } = require('./calc');\n\n"
                "test('numbers', () => expect(add(2, 3)).toBe(5));\n"
                "test('words', () => expect(add('a', 'b')).toBe('ab'));\n"
            ),
        },
        passed=2,
    ),
    Sample(
        "node",
        "browser-of-playwright",
        {
            "package.json": _package(
                scripts={"test": "node --test"}, devDependencies={"playwright": "^1.55.0"}
            ),
            "test/page.test.js": (
                "const test = require('node:test');\nconst assert = require('node:assert');\n"
                "const { chromium } = require('playwright');\n\n"
                "test('title', async () => {\n  const browser = await chromium.launch();\n"
                "  const page = await browser.newPage();\n"
                "  await page.setContent('<title>Shop</title>');\n"
                "  assert.equal(await page.title(), 'Shop');\n  await browser.close();\n});\n"
            ),
        },
        passed=1,
        notes=("It needs the browsers of Playwright",),
    ),
    Sample(
        "node",
        "yarn",
        {
            "package.json": _package(
                scripts={"test": "node --test"}, dependencies={"ms": "^2.1.3"}
            ),
            "yarn.lock": "# yarn lockfile v1\n",
            "calc.js": JS_ADD,
            "test/calc.test.js": JS_TESTS,
        },
        passed=2,
        warns=("yarn.lock is out of date",),
    ),
    Sample(
        "node",
        "yarn-modern",
        {
            "package.json": _package(
                scripts={"test": "node --test"},
                dependencies={"ms": "^2.1.3"},
                packageManager="yarn@4.9.2",
            ),
            ".yarnrc.yml": "nodeLinker: node-modules\n",
            "calc.js": JS_ADD,
            "test/calc.test.js": JS_TESTS,
        },
        passed=2,
    ),
    Sample(
        "node",
        "bun",
        {
            "package.json": _package(
                scripts={"test": "bun test"},
                dependencies={"ms": "^2.1.3"},
                packageManager="bun@1.2.20",
            ),
            "calc.js": JS_ADD,
            "calc.test.js": (
                "import { expect, test } from 'bun:test';\nimport { add } from './calc';\n\n"
                "test('numbers', () => expect(add(2, 3)).toBe(5));\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "node",
        "bun-program",
        {
            "package.json": _package(
                module="index.ts",
                type="module",
                private=True,
                devDependencies={"@types/bun": "latest"},
            ),
            "index.ts": "const words: string[] = ['hi', Bun.version];\nconsole.log(words);\n",
        },
        headline="A fresh clone installs and starts. It has no tests.",
    ),
    Sample(
        "node",
        "workspace-without-lockfile",
        {
            "package.json": _package(
                private=True, workspaces=["packages/*"], scripts={"test": "npm test -w b"}
            ),
            "packages/a/package.json": _json({"name": "a", "version": "1.0.0"}),
            "packages/a/index.js": JS_ADD,
            "packages/b/package.json": _json(
                {
                    "name": "b",
                    "version": "1.0.0",
                    "scripts": {"test": "node --test"},
                    "dependencies": {"a": "1.0.0", "ms": "^2.1.3"},
                }
            ),
            "packages/b/b.test.js": (
                "const test = require('node:test');\nconst assert = require('node:assert');\n"
                "const ms = require('ms');\nconst { add } = require('a');\n\n"
                "test('numbers', () => assert.equal(add(ms('2ms'), 3), 5));\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "node",
        "command",
        {
            "package.json": _package(bin={"hello": "./cli.js"}, dependencies={"ms": "^2.1.3"}),
            "cli.js": "#!/usr/bin/env node\nconsole.log(require('ms')('1h'));\n",
        },
        headline="A fresh clone installs and starts. It has no tests.",
    ),
    Sample(
        "node",
        "vite",
        {
            "package.json": _package(
                type="module", scripts={"build": "vite build"}, devDependencies={"vite": "^6.0.0"}
            ),
            "index.html": '<div id="app"></div><script type="module" src="/main.js"></script>\n',
            "main.js": "document.querySelector('#app').textContent = 'hi';\n",
        },
        headline="A fresh clone installs and builds. It has no tests.",
    ),
    Sample(
        "node",
        "server",
        {
            "package.json": _package(
                scripts={"start": "node server.js"}, dependencies={"express": "^4.21.0"}
            ),
            "server.js": (
                "const app = require('express')();\n"
                "app.get('/', (request, response) => response.send('hi'));\n"
                "app.listen(3000, () => console.log('ready'));\n"
            ),
        },
        headline="A fresh clone installs and starts. It has no tests.",
    ),
    Sample(
        "node",
        "deno",
        {
            "deno.json": _json({"tasks": {"test": "deno test"}}),
            "calc.ts": "export const add = (a: number, b: number): number => a + b;\n",
            "calc_test.ts": (
                "import { add } from './calc.ts';\n\n"
                "Deno.test('numbers', () => {\n"
                "  if (add(2, 3) !== 5) throw new Error('wrong');\n});\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "node",
        "workflow",
        {
            **JS,
            ".github/workflows/ci.yml": """\
name: CI
on: push
jobs:
  build:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [ubuntu-latest, windows-latest]
        node: [20, 22]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: ${{ matrix.node }}
          cache: npm
      - run: npm ci
      - run: npm run build --if-present
      - run: npm test
""",
        },
        passed=2,
    ),
]

# --- compiled languages ----------------------------------------------------------------

GO_SUM = (
    "github.com/google/uuid v1.6.0 h1:NIvaJDMOsjHA8n1jAhLSgzrAzy1Hgr+hNrb57e+94F0=\n"
    "github.com/google/uuid v1.6.0/go.mod h1:TIyPZe4MgqvfeYDBFedMoGGpEw/LqOeaOT+nhxU+yHo=\n"
)
GO_CODE = """\
package calc

import "github.com/google/uuid"

func Add(a, b int) int { return a + b }

func Name() string { return uuid.NewString() }
"""
GO_TESTS = """\
package calc

import "testing"

func TestAdd(t *testing.T) {
	if Add(2, 3) != 5 {
		t.Fatal("wrong")
	}
}

func TestName(t *testing.T) {
	if len(Name()) != 36 {
		t.Fatal("wrong")
	}
}
"""
GO = [
    Sample(
        "go",
        "modules",
        {
            "go.mod": (
                "module example.com/calc\n\ngo 1.24\n\nrequire github.com/google/uuid v1.6.0\n"
            ),
            "go.sum": GO_SUM,
            "calc.go": GO_CODE,
            "calc_test.go": GO_TESTS,
        },
        # Go names packages, not single tests.
        passed=1,
        headline="A fresh clone installs, builds and passes its tests.",
    ),
    Sample(
        "go",
        "program",
        {
            "go.mod": "module example.com/hello\n\ngo 1.24\n",
            "greet.go": 'package hello\n\nfunc Greet() string { return "hi" }\n',
            "cmd/hello/main.go": (
                'package main\n\nimport (\n\t"fmt"\n\n\t"example.com/hello"\n)\n\n'
                "func main() { fmt.Println(hello.Greet()) }\n"
            ),
        },
        headline="A fresh clone builds and starts. It has no tests.",
    ),
    Sample(
        "go",
        "program-that-needs-a-file",
        {
            "go.mod": "module example.com/hello\n\ngo 1.24\n",
            ".gitignore": "words.txt\n",
            "main.go": (
                'package main\n\nimport (\n\t"fmt"\n\t"os"\n)\n\nfunc main() {\n'
                '\ttext, err := os.ReadFile("words.txt")\n\tif err != nil {\n\t\tpanic(err)\n'
                "\t}\n\tfmt.Println(len(text))\n}\n"
            ),
        },
        only_here={"words.txt": "a b c\n"},
        verdict="broken",
        causes=("not-committed",),
        says="words.txt, which is not in git",
    ),
    Sample(
        "go",
        "undeclared",
        {"go.mod": "module example.com/calc\n\ngo 1.24\n", "calc.go": GO_CODE}
        | {"calc_test.go": GO_TESTS},
        verdict="broken",
        causes=("undeclared",),
        says="github.com/google/uuid, but go.mod does not list it",
        needs=("go",),
    ),
    Sample(
        "go",
        "file-not-committed",
        {
            "go.mod": "module example.com/calc\n\ngo 1.24\n",
            ".gitignore": "settings.go\n",
            "calc.go": "package calc\n\nfunc Limit() int { return limit }\n",
            "calc_test.go": (
                'package calc\n\nimport "testing"\n\n'
                "func TestLimit(t *testing.T) {\n\tif Limit() != 7 {\n"
                '\t\tt.Fatal("wrong")\n\t}\n}\n'
            ),
        },
        only_here={"settings.go": "package calc\n\nconst limit = 7\n"},
        verdict="broken",
        causes=("not-committed",),
        says="calc.go:3 uses settings.go, which is not in git",
    ),
]

RUST_MANIFEST = '[package]\nname = "calc"\nversion = "0.1.0"\nedition = "2021"\n'
RUST_CODE = """\
/// Adds two numbers.
///
/// ```
/// assert_eq!(calc::add(2, 3), 5);
/// ```
pub fn add(a: i32, b: i32) -> i32 {
    a + b
}

pub fn text(n: i32) -> String {
    itoa::Buffer::new().format(n).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers() {
        assert_eq!(add(2, 3), 5);
    }

    #[test]
    fn words() {
        assert_eq!(text(7), "7");
    }
}
"""
RUST = [
    Sample(
        "rust",
        "cargo",
        {
            "Cargo.toml": RUST_MANIFEST + '\n[dependencies]\nitoa = "1"\n',
            "src/lib.rs": RUST_CODE,
        },
        passed=3,
    ),
    Sample(
        "rust",
        "program",
        {
            "Cargo.toml": RUST_MANIFEST,
            "src/main.rs": 'fn main() {\n    println!("{}", [1, 2].iter().sum::<i32>());\n}\n',
        },
        headline="A fresh clone installs, builds and starts. It has no tests.",
    ),
    Sample(
        "rust",
        "feature-to-choose",
        {
            "Cargo.toml": RUST_MANIFEST + "\n[features]\nfast = []\nsmall = []\n",
            "src/lib.rs": (
                '#[cfg(not(any(feature = "fast", feature = "small")))]\n'
                'compile_error!("at least one feature must be enabled");\n\n'
                "#[test]\nfn numbers() {\n    assert_eq!(2 + 3, 5);\n}\n"
            ),
        },
        passed=1,
        warns=("cargo build --all-features",),
    ),
    Sample(
        "rust",
        "undeclared",
        {"Cargo.toml": RUST_MANIFEST, "src/lib.rs": RUST_CODE},
        verdict="broken",
        causes=("undeclared",),
        says="uses itoa, but Cargo.toml does not list it",
        needs=("cargo",),
    ),
    Sample(
        "rust",
        "module-not-committed",
        {
            "Cargo.toml": RUST_MANIFEST,
            ".gitignore": "/target\nsettings.rs\n",
            "src/main.rs": (
                'mod settings;\n\nfn main() {\n    println!("{}", settings::LIMIT);\n}\n'
            ),
        },
        only_here={"src/settings.rs": "pub const LIMIT: i32 = 7;\n"},
        verdict="broken",
        causes=("not-committed",),
        says="src/settings.rs is not in git",
    ),
]

POM = """\
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId>
  <artifactId>calc</artifactId>
  <version>1.0</version>
  <properties>
    <maven.compiler.release>{release}</maven.compiler.release>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.11.4</version>
      <scope>test</scope>
    </dependency>{more}
  </dependencies>
  <build>
    <plugins>
      <plugin>
        <artifactId>maven-surefire-plugin</artifactId>
        <version>3.5.2</version>
      </plugin>
    </plugins>
  </build>
</project>
"""
LANG3 = """
    <dependency>
      <groupId>org.apache.commons</groupId>
      <artifactId>commons-lang3</artifactId>
      <version>3.17.0</version>
    </dependency>"""


def _pom(release: int = 17, more: str = "") -> str:
    return POM.format(release=release, more=more)


JAVA_CODE = "package com.example;\n\npublic class Calc {{\n{body}\n}}\n".format(
    body="    public static int add(int a, int b) { return a + b; }"
)
JAVA_TESTS = """\
package com.example;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class CalcTest {
    @Test
    void numbers() {
        assertEquals(5, Calc.add(2, 3));
    }
}
"""
JAVA_FILES = {
    "src/main/java/com/example/Calc.java": JAVA_CODE,
    "src/test/java/com/example/CalcTest.java": JAVA_TESTS,
}
GRADLE = """\
plugins {
    id 'java'
}

repositories {
    mavenCentral()
}

dependencies {
    testImplementation 'org.junit.jupiter:junit-jupiter:5.11.4'
    testRuntimeOnly 'org.junit.platform:junit-platform-launcher'
}

test {
    useJUnitPlatform()
}
"""
JAVA = [
    Sample(
        "node",
        "default-export-gone",
        {
            "package.json": (
                '{\n  "name": "titles",\n  "type": "module",\n'
                '  "scripts": { "test": "node --test" },\n'
                '  "dependencies": { "cheerio": "^1.0.0-rc.3" }\n}\n'
            ),
            "src/title.js": (
                "import cheerio from 'cheerio';\n\n"
                "export const title = (page) => cheerio.load(page)('h1').text();\n"
            ),
            "test/title.test.js": (
                "import assert from 'node:assert';\nimport test from 'node:test';\n"
                "import { title } from '../src/title.js';\n\n"
                "test('title', () => assert.equal(title('<h1>Hi</h1>'), 'Hi'));\n"
            ),
        },
        verdict="broken",
        causes=("dependency-changed",),
        says="the default export of cheerio",
        by_hand={
            "src/title.js": (
                "import * as cheerio from 'cheerio';\n\n"
                "export const title = (page) => cheerio.load(page)('h1').text();\n"
            )
        },
    ),
    Sample("java", "maven", {"pom.xml": _pom(), **JAVA_FILES}, passed=1),
    Sample(
        "java",
        "gradle",
        {
            "settings.gradle": "rootProject.name = 'calc'\n",
            "build.gradle": GRADLE,
            **JAVA_FILES,
        },
        passed=1,
    ),
    Sample(
        "java",
        "kotlin",
        {
            "settings.gradle.kts": 'rootProject.name = "calc"\n',
            "build.gradle.kts": (
                'plugins {\n    kotlin("jvm") version "2.2.20"\n}\n\n'
                "repositories {\n    mavenCentral()\n}\n\n"
                'dependencies {\n    testImplementation(kotlin("test"))\n}\n\n'
                "tasks.test {\n    useJUnitPlatform()\n}\n"
            ),
            "src/main/kotlin/Calc.kt": "fun add(a: Int, b: Int) = a + b\n",
            "src/test/kotlin/CalcTest.kt": (
                "import kotlin.test.Test\nimport kotlin.test.assertEquals\n\n"
                "class CalcTest {\n    @Test\n    fun numbers() = assertEquals(5, add(2, 3))\n}\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "java",
        "without-a-build-tool",
        {
            "src/Main.java": (
                "public class Main {\n    public static void main(String[] args) {\n"
                "        System.out.println(new Greeter().greet());\n    }\n}\n"
            ),
            "src/Greeter.java": 'class Greeter {\n    String greet() { return "Hello"; }\n}\n',
        },
        headline="A fresh clone builds and starts. It has no tests.",
    ),
    Sample(
        "java",
        "scala",
        {
            "build.sbt": (
                'scalaVersion := "3.3.7"\n\n'
                'libraryDependencies += "org.scalameta" %% "munit" % "1.0.4" % Test\n'
            ),
            "project/build.properties": "sbt.version=1.11.7\n",
            "src/main/scala/Calc.scala": "def add(a: Int, b: Int): Int = a + b\n",
            "src/test/scala/CalcTest.scala": (
                'class CalcTest extends munit.FunSuite:\n  test("numbers") {\n'
                "    assertEquals(add(2, 3), 5)\n  }\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "java",
        "second-java-for-the-build",
        {
            "settings.gradle": "rootProject.name = 'calc'\n",
            "build.gradle": GRADLE
            + "\njava {\n    toolchain { languageVersion = JavaLanguageVersion.of(17) }\n}\n"
            + "\ncompileJava {\n    javaCompiler = javaToolchains.compilerFor {\n"
            + "        languageVersion = JavaLanguageVersion.of(11)\n    }\n}\n",
            **JAVA_FILES,
        },
        passed=1,
        notes=("needs Java 11, and the build itself says so",),
    ),
    Sample(
        "java",
        "class-not-committed",
        {
            "pom.xml": _pom(),
            ".gitignore": "target/\nLimits.java\n",
            **JAVA_FILES,
            "src/main/java/com/example/Calc.java": JAVA_CODE.replace(
                "return a + b;", "return Math.min(a + b, Limits.MOST);"
            ),
        },
        only_here={
            "src/main/java/com/example/Limits.java": (
                "package com.example;\n\nclass Limits {\n    static final int MOST = 100;\n}\n"
            )
        },
        verdict="broken",
        causes=("not-committed",),
        says="Limits.java is not in git",
    ),
    Sample(
        "java",
        "undeclared",
        {
            "pom.xml": _pom(),
            **JAVA_FILES,
            "src/main/java/com/example/Calc.java": JAVA_CODE.replace(
                "public class",
                "import org.apache.commons.lang3.StringUtils;\n\npublic class",
            ).replace("return a + b;", "return a + b + StringUtils.length(null);"),
        },
        verdict="broken",
        causes=("undeclared",),
        says="org.apache.commons.lang3, but pom.xml has no dependency with it",
        by_hand={"pom.xml": _pom(more=LANG3)},
    ),
    Sample(
        "java",
        "wrong-version",
        {"pom.xml": _pom(release=21), ".java-version": "17\n", **JAVA_FILES},
        verdict="broken",
        causes=("runtime-version",),
        says="needs Java 21, not Java 17",
    ),
]

TEST_PROJECT = """\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net{version}.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.14.1" />
    <PackageReference Include="xunit" Version="2.9.3" />
    <PackageReference Include="xunit.runner.visualstudio" Version="3.1.4" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="../../src/Calc/Calc.csproj" />
  </ItemGroup>
</Project>
"""


def _dotnet(version: int) -> dict[str, str]:
    return {
        "src/Calc/Calc.csproj": (
            '<Project Sdk="Microsoft.NET.Sdk">\n  <PropertyGroup>\n'
            f"    <TargetFramework>net{version}.0</TargetFramework>\n"
            "  </PropertyGroup>\n</Project>\n"
        ),
        "src/Calc/Adder.cs": (
            "namespace Calc;\n\npublic static class Adder\n{\n"
            "    public static int Add(int a, int b) => a + b;\n}\n"
        ),
        "tests/Calc.Tests/Calc.Tests.csproj": TEST_PROJECT.format(version=version),
        "tests/Calc.Tests/AdderTests.cs": (
            "using Calc;\nusing Xunit;\n\npublic class AdderTests\n{\n    [Fact]\n"
            "    public void Numbers() => Assert.Equal(5, Adder.Add(2, 3));\n}\n"
        ),
    }


DOTNET = [
    Sample(
        "dotnet",
        "solution",
        {
            "Calc.slnx": (
                '<Solution>\n  <Project Path="src/Calc/Calc.csproj" />\n'
                '  <Project Path="tests/Calc.Tests/Calc.Tests.csproj" />\n</Solution>\n'
            ),
            **_dotnet(10),
        },
        passed=1,
        headline="A fresh clone installs, builds and passes its tests.",
    ),
    Sample("dotnet", "older-without-solution", _dotnet(8), passed=1),
    Sample(
        "dotnet",
        "program",
        {
            "Hello.csproj": (
                '<Project Sdk="Microsoft.NET.Sdk">\n  <PropertyGroup>\n'
                "    <OutputType>Exe</OutputType>\n"
                "    <TargetFramework>net8.0</TargetFramework>\n  </PropertyGroup>\n</Project>\n"
            ),
            "Program.cs": 'System.Console.WriteLine("Hello");\n',
        },
        headline="A fresh clone installs, builds and starts. It has no tests.",
    ),
    Sample(
        "dotnet",
        "file-not-committed",
        {
            ".gitignore": "bin/\nobj/\nLimits.cs\n",
            **_dotnet(10),
            "src/Calc/Adder.cs": (
                "namespace Calc;\n\npublic static class Adder\n{\n"
                "    public static int Add(int a, int b) => a + b + Limits.Least;\n}\n"
            ),
        },
        only_here={
            "src/Calc/Limits.cs": (
                "namespace Calc;\n\nstatic class Limits\n{\n    public const int Least = 0;\n}\n"
            )
        },
        verdict="broken",
        causes=("not-committed",),
        says="Limits.cs is not in git",
    ),
]

C_LIB = {
    "calc.h": "int add(int a, int b);\n",
    "calc.c": '#include "calc.h"\n\nint add(int a, int b) { return a + b; }\n',
    "test_calc.c": (
        '#include <assert.h>\n#include <stdio.h>\n\n#include "calc.h"\n\n'
        'int main(void)\n{\n    assert(add(2, 3) == 5);\n    puts("ok");\n    return 0;\n}\n'
    ),
}
C = [
    Sample(
        "c",
        "make",
        {
            **C_LIB,
            "Makefile": (
                "test_calc: test_calc.c calc.c calc.h\n\t$(CC) -o $@ test_calc.c calc.c\n\n"
                "test: test_calc\n\t./test_calc\n"
            ),
        },
    ),
    Sample(
        "c",
        "cmake",
        {
            **C_LIB,
            "CMakeLists.txt": (
                "cmake_minimum_required(VERSION 3.16)\nproject(calc C)\nenable_testing()\n"
                "add_library(calc calc.c)\nadd_executable(test_calc test_calc.c)\n"
                "target_link_libraries(test_calc calc)\nadd_test(NAME calc COMMAND test_calc)\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "c",
        "meson",
        {
            **C_LIB,
            "meson.build": (
                "project('calc', 'c')\n"
                "test('calc', executable('test_calc', 'test_calc.c', 'calc.c'))\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "c",
        "homework",
        {
            "main.cpp": (
                "#include <iostream>\n#include <cmath>\n\nint main()\n{\n    double x;\n"
                "    std::cin >> x;\n    std::cout << std::sqrt(x) << std::endl;\n}\n"
            )
        },
        headline="A fresh clone builds and starts. It has no tests.",
    ),
    Sample(
        "c",
        "exercises in folders",
        {
            "week 1/hello world.c": '#include <stdio.h>\n\nint main(void) { puts("hi"); }\n',
            "week 2/main.c": '#include "sum.h"\n\nint main(void) { return sum(1, -1); }\n',
            "week 2/sum.c": '#include "sum.h"\n\nint sum(int a, int b) { return a + b; }\n',
            "week 2/sum.h": "int sum(int a, int b);\n",
        },
        headline="A fresh clone builds. It has no tests.",
    ),
    Sample(
        "c",
        "visual-studio",
        {
            "Homework.sln": "Microsoft Visual Studio Solution File, Format Version 12.00\n",
            "Lab 1/Lab 1.vcxproj": (
                "<Project>\n<ConfigurationType>Application</ConfigurationType>\n"
                '<ItemGroup><ClCompile Include="main.cpp" /></ItemGroup>\n</Project>\n'
            ),
            "Lab 1/main.cpp": (
                "#include <iostream>\nusing namespace std;\n\nint main()\n{\n"
                '    cout << "hi" << endl;\n    system("pause");\n}\n'
            ),
        },
        headline="A fresh clone builds. It has no tests.",
        notes=("built with g++ and not with Visual Studio",),
    ),
    Sample(
        "c",
        "header-not-committed",
        {
            ".gitignore": "*.o\nsettings.h\n",
            "Makefile": "app: app.c\n\t$(CC) -o app app.c\n",
            "app.c": '#include "settings.h"\n\nint main(void) { return CODE; }\n',
        },
        only_here={"settings.h": "#define CODE 0\n"},
        verdict="broken",
        causes=("not-committed",),
        says="settings.h, which is not in git",
    ),
    Sample(
        "c",
        "system-library",
        {
            "Makefile": "app: app.c\n\t$(CC) -o app app.c -lSDL2\n",
            "app.c": (
                "#include <SDL2/SDL.h>\n\nint main(int argc, char **argv)\n"
                "{\n    return SDL_Init(0);\n}\n"
            ),
        },
        verdict="broken",
        causes=("system-package",),
        says="nothing tells people to install it",
        by_hand={"README.md": "# App\n\nFirst run `sudo apt install libsdl2-dev`.\n"},
    ),
]

# --- PHP and Ruby ----------------------------------------------------------------------

PHP_FILES = {
    "composer.json": _json(
        {
            "name": "example/calc",
            "require": {"php": ">=8.2"},
            "require-dev": {"phpunit/phpunit": "^11.5"},
            "autoload": {"psr-4": {"Example\\": "src/"}},
        }
    ),
    "phpunit.xml": (
        '<?xml version="1.0"?>\n<phpunit bootstrap="vendor/autoload.php">\n  <testsuites>\n'
        '    <testsuite name="all"><directory>tests</directory></testsuite>\n'
        "  </testsuites>\n</phpunit>\n"
    ),
    "src/Calc.php": (
        "<?php\n\nnamespace Example;\n\nclass Calc\n{\n"
        "    public static function add(int $a, int $b): int\n    {\n"
        "        return $a + $b;\n    }\n}\n"
    ),
    "tests/CalcTest.php": (
        "<?php\n\nuse Example\\Calc;\nuse PHPUnit\\Framework\\TestCase;\n\n"
        "final class CalcTest extends TestCase\n{\n    public function testNumbers(): void\n"
        "    {\n        $this->assertSame(5, Calc::add(2, 3));\n    }\n}\n"
    ),
}
PHP = [
    Sample("php", "composer", PHP_FILES, passed=1),
    Sample(
        "php",
        "plain",
        {"index.php": "<?php\nrequire 'top.php';\necho title();\n"}
        | {"top.php": "<?php\nfunction title() { return 'Hello'; }\n"},
        headline="Every file is valid.",
    ),
    Sample(
        "php",
        "extension-of-a-package",
        {
            **PHP_FILES,
            "composer.json": PHP_FILES["composer.json"].replace(
                '"php": ">=8.2"', '"php": ">=8.2",\n    "phpoffice/phpspreadsheet": "^5.0"'
            ),
        },
        passed=1,
        notes=("needs gd, which PHP has as an extension",),
    ),
    Sample(
        "php",
        "class-not-committed",
        {
            **PHP_FILES,
            ".gitignore": "/vendor\nLimits.php\n",
            "src/Calc.php": PHP_FILES["src/Calc.php"].replace(
                "$a + $b;", "min($a + $b, Limits::MOST);"
            ),
        },
        only_here={
            "src/Limits.php": (
                "<?php\n\nnamespace Example;\n\nclass Limits\n{\n    public const MOST = 100;\n}\n"
            )
        },
        verdict="broken",
        causes=("not-committed",),
        says="Limits.php is not in git",
    ),
]
RUBY = [
    Sample(
        "ruby",
        "rspec",
        {
            "Gemfile": 'source "https://rubygems.org"\n\ngem "rspec"\n',
            "lib/calc.rb": "def add(a, b)\n  a + b\nend\n",
            "spec/calc_spec.rb": (
                'require_relative "../lib/calc"\n\nRSpec.describe "add" do\n'
                '  it "adds numbers" do\n    expect(add(2, 3)).to eq(5)\n  end\nend\n'
            ),
        },
        passed=1,
    ),
    Sample(
        "ruby",
        "minitest",
        {
            "Gemfile": 'source "https://rubygems.org"\n\ngem "minitest"\ngem "rake"\n',
            "Rakefile": (
                'require "rake/testtask"\n\nRake::TestTask.new(:test) do |t|\n'
                '  t.pattern = "test/*_test.rb"\nend\n'
            ),
            "lib/calc.rb": "def add(a, b)\n  a + b\nend\n",
            "test/calc_test.rb": (
                'require "minitest/autorun"\nrequire_relative "../lib/calc"\n\n'
                "class CalcTest < Minitest::Test\n  def test_numbers\n"
                "    assert_equal 5, add(2, 3)\n  end\nend\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "ruby",
        "undeclared",
        {
            "Gemfile": 'source "https://rubygems.org"\n\ngem "rspec"\n',
            "lib/calc.rb": 'require "rainbow"\n\ndef add(a, b)\n  a + b\nend\n',
            "spec/calc_spec.rb": (
                'require_relative "../lib/calc"\n\nRSpec.describe "add" do\n'
                '  it "adds numbers" do\n    expect(add(2, 3)).to eq(5)\n  end\nend\n'
            ),
        },
        verdict="broken",
        causes=("undeclared",),
        says="requires rainbow, but the Gemfile does not list it",
        needs=("bundle",),
    ),
]

# --- more languages --------------------------------------------------------------------

OTHER = [
    Sample(
        "other",
        "elixir",
        {
            "mix.exs": (
                "defmodule Calc.MixProject do\n  use Mix.Project\n\n  def project do\n"
                '    [app: :calc, version: "0.1.0", elixir: "~> 1.15", deps: []]\n  end\nend\n'
            ),
            "lib/calc.ex": "defmodule Calc do\n  def add(a, b), do: a + b\nend\n",
            "test/test_helper.exs": "ExUnit.start()\n",
            "test/calc_test.exs": (
                "defmodule CalcTest do\n  use ExUnit.Case\n\n"
                '  test "numbers" do\n    assert Calc.add(2, 3) == 5\n  end\nend\n'
            ),
        },
        passed=1,
    ),
    Sample(
        "other",
        "dart",
        {
            "pubspec.yaml": (
                "name: calc\nenvironment:\n  sdk: ^3.5.0\ndev_dependencies:\n  test: ^1.25.0\n"
            ),
            "lib/calc.dart": "int add(int a, int b) => a + b;\n",
            "test/calc_test.dart": (
                "import 'package:calc/calc.dart';\nimport 'package:test/test.dart';\n\n"
                "void main() {\n  test('numbers', () => expect(add(2, 3), 5));\n}\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "other",
        "swift",
        {
            "Package.swift": (
                "// swift-tools-version: 6.0\nimport PackageDescription\n\n"
                'let package = Package(\n    name: "Calc",\n    targets: [\n'
                '        .target(name: "Calc"),\n'
                '        .testTarget(name: "CalcTests", dependencies: ["Calc"]),\n    ]\n)\n'
            ),
            "Sources/Calc/Calc.swift": (
                "public func add(_ a: Int, _ b: Int) -> Int {\n    a + b\n}\n"
            ),
            "Tests/CalcTests/CalcTests.swift": (
                "import XCTest\n\n@testable import Calc\n\nfinal class CalcTests: XCTestCase {\n"
                "    func testNumbers() {\n        XCTAssertEqual(add(2, 3), 5)\n    }\n}\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "other",
        "haskell",
        {
            "calc.cabal": (
                "cabal-version: 2.4\nname: calc\nversion: 0.1.0.0\nbuild-type: Simple\n\n"
                "library\n  exposed-modules: Calc\n  build-depends: base\n"
                "  hs-source-dirs: src\n  default-language: Haskell2010\n\n"
                "test-suite spec\n  type: exitcode-stdio-1.0\n  main-is: Spec.hs\n"
                "  hs-source-dirs: test\n  build-depends: base, calc\n"
                "  default-language: Haskell2010\n"
            ),
            "src/Calc.hs": "module Calc (add) where\n\nadd :: Int -> Int -> Int\nadd = (+)\n",
            "test/Spec.hs": (
                "import Calc (add)\nimport System.Exit (exitFailure)\n\nmain :: IO ()\n"
                'main = if add 2 3 == 5 then putStrLn "ok" else exitFailure\n'
            ),
        },
    ),
    Sample(
        "other",
        "julia",
        {
            "Project.toml": (
                'name = "Calc"\nuuid = "8dc7b1f2-6f0b-4c5a-9d3e-2f1a7b6c5d4e"\n'
                'version = "0.1.0"\n\n[extras]\n'
                'Test = "8dfed614-e22c-5e08-85e1-65c5234f0b40"\n\n'
                '[targets]\ntest = ["Test"]\n'
            ),
            "src/Calc.jl": "module Calc\n\nadd(a, b) = a + b\n\nend\n",
            "test/runtests.jl": (
                'using Calc, Test\n\n@testset "Calc" begin\n    @test Calc.add(2, 3) == 5\nend\n'
            ),
        },
        passed=1,
    ),
    Sample(
        "other",
        "perl",
        {
            "cpanfile": "requires 'Try::Tiny';\n",
            "lib/Calc.pm": (
                "package Calc;\nuse strict;\nuse Try::Tiny;\nsub add { return $_[0] + $_[1] }\n1;\n"
            ),
            "t/calc.t": (
                "use strict;\nuse Test::More tests => 1;\nuse Calc;\n"
                "is(Calc::add(2, 3), 5, 'numbers');\n"
            ),
        },
        passed=1,
    ),
    Sample(
        "other",
        "crystal",
        {
            "shard.yml": "name: calc\nversion: 0.1.0\n",
            "src/calc.cr": "module Calc\n  def self.add(a, b)\n    a + b\n  end\nend\n",
            "spec/calc_spec.cr": (
                'require "spec"\nrequire "../src/calc"\n\ndescribe Calc do\n'
                '  it "adds" do\n    Calc.add(2, 3).should eq(5)\n  end\nend\n'
            ),
        },
        passed=1,
    ),
    Sample(
        "other",
        "dockerfile",
        {
            "Dockerfile": "FROM alpine:3.20\nCOPY hello.sh /hello.sh\nRUN sh /hello.sh\n",
            "hello.sh": "echo hello\n",
        },
    ),
    Sample(
        "other",
        "dockerfile-file-not-committed",
        {
            "Dockerfile": "FROM alpine:3.20\nCOPY settings.txt /settings.txt\n",
            ".gitignore": "settings.txt\n",
        },
        only_here={"settings.txt": "x=1\n"},
        verdict="broken",
        causes=("not-committed",),
        says="settings.txt",
    ),
    Sample(
        "other",
        "web-pages",
        {
            "index.html": '<link rel="stylesheet" href="style.css">\n<img src="cat.svg">\n',
            "style.css": "body { color: teal; }\n",
            "cat.svg": '<svg xmlns="http://www.w3.org/2000/svg"/>\n',
        },
        headline="Every file that the pages use is there.",
    ),
]

# --- the ten causes, and some more -----------------------------------------------------

GREET = "def greet(name):\n    return f'Hello {name}'\n"
CAUSES = [
    # 1 a file that is not committed
    Sample(
        "causes",
        "module-not-committed",
        {
            "app.py": "import helper\n\nprint(helper.greet('you'))\n",
            ".gitignore": "helper.py\n",
        },
        only_here={"helper.py": GREET},
        verdict="broken",
        causes=("not-committed",),
        says="app.py:1 imports helper, but helper.py is not in git",
        headline="Works here, fails for everyone else.",
    ),
    Sample(
        "causes",
        "data-not-committed",
        {
            "main.py": "with open('data/prices.csv') as file:\n    print(len(file.readlines()))\n",
            ".gitignore": "*.csv\n",
        },
        only_here={"data/prices.csv": "a,b\n1,2\n"},
        verdict="broken",
        causes=("not-committed",),
        says="data/prices.csv, which is not in git",
    ),
    Sample(
        "causes",
        "script-not-committed",
        {**JS, ".gitignore": "node_modules\nsettings.js\n"}
        | {"calc.js": "require('./settings');\n" + JS_ADD},
        only_here={"settings.js": "module.exports = {};\n"},
        verdict="broken",
        causes=("not-committed",),
        says="calc.js:1 imports ./settings, but settings.js is not in git",
    ),
    # 2 a dependency that is not declared
    Sample(
        "causes",
        "package-undeclared",
        {"main.py": "import yaml\n\nprint(yaml.safe_load('a: 1'))\n", "requirements.txt": "six\n"},
        verdict="broken",
        causes=("undeclared",),
        says="main.py:1 imports yaml, but the project does not declare it",
    ),
    Sample(
        "causes",
        "node-package-undeclared",
        {**JS, "calc.js": "const isOdd = require('is-odd');\nisOdd(1);\n" + JS_ADD},
        verdict="broken",
        causes=("undeclared",),
        says="calc.js:1 imports is-odd, but package.json does not list it",
        needs=("npm",),
    ),
    Sample(
        "causes",
        "several-packages-undeclared",
        {
            "main.py": "import numpy\nimport yaml\n\nprint(numpy.arange(3), yaml.__name__)\n",
            "requirements.txt": "six\n",
        },
        verdict="broken",
        causes=("undeclared",),
        says="The project imports numpy and PyYAML, but does not declare them",
    ),
    Sample(
        "causes",
        "server-undeclared",
        {
            "main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n",
            "requirements.txt": "fastapi\n",
        },
        verdict="broken",
        causes=("undeclared",),
        says="The program is started with uvicorn, but the project does not declare it",
    ),
    Sample(
        "causes",
        "optional-package-undeclared",
        {
            "main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n",
            "test_main.py": (
                "from fastapi.testclient import TestClient\n\nfrom main import app\n\n\n"
                "def test_docs():\n    assert TestClient(app).get('/docs').status_code == 200\n"
            ),
            "requirements.txt": "fastapi\npytest\n",
        },
        verdict="broken",
        causes=("undeclared",),
        # Newer versions of FastAPI ask for httpx2, older ones for httpx.
        says="test_main.py:1 needs httpx",
        passed=1,
    ),
    Sample(
        "causes",
        "program-installed-globally",
        {
            "package.json": _json(
                {
                    "name": "shop",
                    "version": "1.0.0",
                    "scripts": {"start": "nodemon app.js"},
                    "dependencies": {"ms": "2.1.3"},
                }
            ),
            "app.js": "console.log(require('ms')('2 days'));\n",
        },
        verdict="broken",
        causes=("undeclared",),
        says="package.json runs nodemon, but does not list it",
        needs=("npm",),
    ),
    Sample(
        "causes",
        "package-with-a-wrong-name",
        {
            "main.py": "from PIL import Image\n\nprint(Image.new('RGB', (2, 2)).size)\n",
            "requirements.txt": "PIL\n",
        },
        verdict="broken",
        causes=("wrong-name",),
        says="requirements.txt:1 asks for PIL, but the package is called Pillow",
    ),
    Sample(
        "causes",
        "list-of-packages-not-committed",
        {"main.py": "import six\n\nprint(six.__name__)\n"},
        only_here={"requirements.txt": "six\n"},
        verdict="broken",
        causes=("not-committed",),
        says="requirements.txt is not in git",
    ),
    Sample(
        "causes",
        "model-made-by-another-program",
        {
            "app.py": "import json\n\nprint(json.load(open('model.json'))['weight'])\n",
            "train.py": (
                "import json\n\nwith open('model.json', 'w') as file:\n"
                "    json.dump({'weight': 3}, file)\n"
            ),
        },
        verdict="broken",
        causes=("run-first",),
        says="app.py:3 needs model.json, which train.py creates",
        by_hand={"README.md": "First run `python train.py`, then `python app.py`.\n"},
    ),
    Sample(
        "causes",
        "data-to-download",
        {
            "main.py": "print(len(open('data/train.csv').readlines()))\n",
            "README.md": "Download the data set from https://example.com and put it into data/.\n",
            ".gitignore": "data/\n",
        },
        verdict="unknown",
        blocked="missing-file",
        says="main.py:1 needs data/train.csv, which README.md tells people to get first",
    ),
    Sample(
        "causes",
        "own-file-that-nobody-has",
        {"main.py": "import utils\n\nprint(utils.greet('you'))\n"},
        verdict="broken",
        causes=("missing-file",),
        says="main.py:1 imports utils, which is not in the project",
        by_hand={"utils.py": GREET},
    ),
    Sample(
        "causes",
        "name-without-a-package",
        {"main.py": "import six\nimport wrthre_nothing_here\n", "requirements.txt": "six\n"},
        verdict="broken",
        causes=("missing-file",),
        says="main.py:2 imports wrthre_nothing_here, which is neither in the project nor on PyPI",
        by_hand={"main.py": "import six\n"},
    ),
    # 3 a variable that is not explained
    Sample(
        "causes",
        "variable",
        {"main.py": "import os\n\nprint(len(os.environ['WEATHER_KEY']))\n"},
        verdict="broken",
        causes=("variable",),
        says="main.py:3 needs the variable WEATHER_KEY, and nothing tells people to set it",
        options_afterwards=("--env", "WEATHER_KEY=a1b2c3"),
    ),
    Sample(
        "causes",
        "variable-explained",
        {
            "main.py": "import os\n\nprint(len(os.environ['WEATHER_KEY']))\n",
            ".env.example": "WEATHER_KEY=\n",
        },
        verdict="unknown",
        blocked="variable",
    ),
    # 4 the wrong version of a language
    Sample(
        "causes",
        "python-too-new",
        {
            "main.py": "import numpy\n\nprint(numpy.arange(3).sum())\n",
            "requirements.txt": "numpy==1.21.6\n",
        },
        verdict="broken",
        causes=("runtime-version",),
        says="numpy 1.21.6",
    ),
    Sample(
        "causes",
        "python-too-old",
        {
            "main.py": "import tomllib\n\nprint(tomllib.loads('a = 1'))\n",
            ".python-version": "3.9\n",
        },
        verdict="broken",
        causes=("runtime-version",),
        says="main.py:1 uses tomllib, which Python 3.9 does not have yet",
    ),
    # 5 the letter case of a file name
    Sample(
        "causes",
        "letter-case",
        {"main.py": "from Helper import greet\n\nprint(greet('you'))\n", "helper.py": GREET},
        verdict="broken",
        causes=("letter-case",),
        says="main.py:1 uses Helper, but the file is named helper.py",
    ),
    Sample(
        "causes",
        "node-letter-case",
        {**JS, "test/calc.test.js": JS_TESTS.replace("../calc", "../Calc")},
        verdict="broken",
        causes=("letter-case",),
        says="uses ../Calc, but the file is named calc.js",
    ),
    # 6 a path that exists on one computer only
    Sample(
        "causes",
        "own-path",
        {
            "main.py": "print(open(r'C:\\Users\\alex\\project\\data.txt').read())\n",
            "data.txt": "hello\n",
        },
        verdict="broken",
        causes=("own-path",),
        says="a folder on one person's computer",
        by_hand={"main.py": "print(open('data.txt').read())\n"},
    ),
    # 7 a system library or program
    Sample(
        "causes",
        "system-library",
        {"main.py": "import pyaudio\n\nprint(pyaudio)\n", "requirements.txt": "PyAudio==0.2.14\n"},
        verdict="broken",
        causes=("system-package",),
        says="portaudio",
        by_hand={"README.md": "On Ubuntu run `sudo apt install portaudio19-dev` first.\n"},
    ),
    Sample(
        "causes",
        "system-program",
        {
            "requirements.txt": "pytest\n",
            "test_dot.py": (
                "import subprocess\n\n\ndef test_dot():\n"
                "    subprocess.run(['dot', '-V'], check=True)\n"
            ),
        },
        verdict="broken",
        causes=("system-package",),
        says="the program dot, and nothing tells people to install it",
        by_hand={"README.md": "It needs Graphviz: `sudo apt install graphviz`.\n"},
    ),
    # 8 a database
    Sample(
        "causes",
        "service",
        {
            "requirements.txt": "redis\npytest\n",
            "test_cache.py": (
                "import redis\n\n\ndef test_cache():\n"
                "    cache = redis.Redis(host='localhost', port=6379)\n"
                "    cache.set('a', '1')\n    assert cache.get('a') == b'1'\n"
            ),
        },
        verdict="broken",
        causes=("service",),
        says="It needs Redis on port 6379, and nothing tells people to start it",
        by_hand={"README.md": "Start Redis on port 6379 before the tests.\n"},
    ),
    # 9 a lockfile that does not fit
    Sample(
        "causes",
        "lockfile",
        {
            **JS,
            "package.json": _package(
                scripts={"test": "node --test"},
                dependencies={"ms": "^2.1.3", "is-odd": "^3.0.1"},
            ),
        },
        passed=2,
        warns=("package-lock.json is out of date",),
    ),
    # 10 a script that is not defined
    Sample(
        "causes",
        "script-undefined",
        {
            **JS,
            ".github/workflows/ci.yml": """\
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 22
      - run: npm ci
      - run: npm run test:unit
""",
            "package.json": _package(
                scripts={"unit": "node --test"}, dependencies={"ms": "^2.1.3"}
            ),
        },
        verdict="broken",
        causes=("no-script",),
        says="package.json has no script named test:unit",
        by_hand={
            "package.json": _package(
                scripts={"test:unit": "node --test"}, dependencies={"ms": "^2.1.3"}
            )
        },
    ),
    # and more
    Sample(
        "causes",
        "secret-file",
        {
            "main.py": "import json\n\nprint(len(json.load(open('credentials.json'))))\n",
            ".gitignore": "credentials.json\n",
        },
        only_here={"credentials.json": '{"password": "only-here"}\n'},
        verdict="broken",
        causes=("secret-file",),
        says="credentials.json, which holds secrets and is rightly not in git",
        by_hand={"README.md": "Make credentials.json as the website of the service shows.\n"},
        afterwards="unknown",
    ),
    Sample(
        "causes",
        "conflict",
        {
            "package.json": _package(
                scripts={"test": "node --test"},
                dependencies={"react": "17.0.2", "react-dom": "18.3.1"},
            ),
            "calc.js": JS_ADD,
            "test/calc.test.js": JS_TESTS,
        },
        verdict="broken",
        causes=("conflict",),
        says="needs react ^18.3.1, but the project uses another",
    ),
    Sample(
        "causes",
        "package-that-does-not-exist",
        {
            "main.py": "print('hi')\n",
            "requirements.txt": "six\nworksthere-has-no-such-package==1.0\n",
        },
        verdict="broken",
        causes=("private-package",),
        says="requirements.txt:2 asks for worksthere-has-no-such-package==1.0",
        by_hand={"requirements.txt": "six\n"},
    ),
    Sample(
        "causes",
        "windows-only",
        {"main.py": "print('hi')\n", "requirements.txt": "six\npywin32==310\n"},
        verdict="broken",
        causes=("windows-only",),
        says="requirements.txt:2 asks for pywin32, which only exists for Windows",
    ),
    Sample(
        "causes",
        "line-of-one-computer",
        {
            "main.py": "import certifi\n\nprint(certifi.where())\n",
            "requirements.txt": "certifi @ file:///C:/ci/certifi_1665076692562/work\n",
        },
        verdict="broken",
        causes=("own-computer-line",),
        says="points to a file on the computer that wrote it",
        by_hand={"requirements.txt": "certifi\n"},
    ),
    Sample(
        "causes",
        "script-without-permission",
        {
            "check.sh": "#!/bin/sh\necho all good\n",
            ".github/workflows/ci.yml": """\
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Test
        run: ./check.sh
""",
        },
        verdict="broken",
        causes=("not-executable",),
        says="check.sh is not marked as a program",
    ),
    Sample(
        "causes",
        "script-for-another-shell",
        {
            "check.sh": "#!/bin/zsh\necho all good\n",
            ".github/workflows/ci.yml": """\
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Test
        run: ./check.sh
""",
        },
        executable=("check.sh",),
        verdict="broken",
        causes=("system-package",),
        says="check.sh needs the program zsh",
        by_hand={"README.md": "# App\n\nFirst run `sudo apt install zsh`.\n"},
    ),
    Sample(
        "causes",
        "windows-line-endings",
        {
            "check.sh": "#!/bin/bash\r\nset -e\r\necho all good\r\n",
            ".github/workflows/ci.yml": """\
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Test
        run: ./check.sh
""",
        },
        executable=("check.sh",),
        verdict="broken",
        causes=("line-endings",),
        says="check.sh has Windows line endings",
    ),
    Sample(
        "causes",
        "java-in-an-old-encoding",
        {
            "Main.java": (
                b"/** Pr\xe9sente la m\xe9t\xe9o. */\npublic class Main {\n"
                b"    public static void main(String[] args) {\n"
                b'        System.out.println("\xe7a va");\n    }\n}\n'
            )
        },
        verdict="broken",
        causes=("encoding",),
        says="Main.java is saved in an old Windows encoding, and Java reads UTF-8.",
        by_hand={
            "Main.java": (
                "/** Présente la météo. */\npublic class Main {\n"
                "    public static void main(String[] args) {\n"
                '        System.out.println("ça va");\n    }\n}\n'
            )
        },
    ),
    Sample(
        "causes",
        "address-of-one-computer",
        {
            "server.py": (
                "from http.server import HTTPServer, SimpleHTTPRequestHandler\n\n"
                'HTTPServer(("192.168.77.12", 8000), SimpleHTTPRequestHandler).serve_forever()\n'
            ),
            "README.md": "# Files\n\nStart it with `python server.py`.\n",
        },
        verdict="broken",
        causes=("own-address",),
        says="server.py:3 listens on 192.168.77.12",
    ),
    Sample(
        "causes",
        "python-two",
        {"main.py": "print 'hello'\n"},
        verdict="broken",
        causes=("python-two",),
        says="main.py:1 is written for Python 2",
        by_hand={"main.py": "print('hello')\n"},
    ),
    Sample(
        "causes",
        "changed-dependency",
        {
            "main.py": "from jinja2 import Markup\n\nprint(Markup('<b>'))\n",
            "requirements.txt": "jinja2\n",
        },
        verdict="broken",
        causes=("dependency-changed",),
        says="Jinja2 3.1 removed functions",
    ),
    Sample(
        "causes",
        "two-problems-at-once",
        {
            "main.py": "import helper\nimport yaml\n\nprint(helper.greet(yaml.safe_load('you')))\n",
            ".gitignore": "helper.py\n",
        },
        only_here={"helper.py": GREET},
        verdict="broken",
        causes=("not-committed", "undeclared"),
    ),
]

SAMPLES: list[Sample] = [
    *PYTHON,
    *NOTEBOOKS,
    *ROOM,
    *NODE,
    *GO,
    *RUST,
    *JAVA,
    *DOTNET,
    *C,
    *PHP,
    *RUBY,
    *OTHER,
    *CAUSES,
]
GROUPS: tuple[str, ...] = tuple(dict.fromkeys(sample.group for sample in SAMPLES))

__all__ = ["GROUPS", "SAMPLES", "Sample"]
