"""Problems that are visible without running anything."""

from __future__ import annotations

from pathlib import Path

from worksthere.trial.facts import Facts
from worksthere.trial.review import Review
from worksthere.trial.tree import FolderTree

from .trial_projects import MemoryTree, make_repo, plan_part


def review(files: dict[str, str]) -> Review:
    return Review(Facts(MemoryTree(files)))


def test_an_import_with_other_capital_letters() -> None:
    found = review(
        {
            "package.json": "{}",
            "src/App.jsx": "// import x from './Old'\nimport Nav from './components/NavBar'\n",
            "src/components/Navbar.jsx": "",
        }
    ).imports()

    assert [cause.headline for cause in found] == [
        "src/App.jsx:2 uses ./components/NavBar, but the file is named Navbar.jsx."
    ]
    assert found[0].id == "letter-case"
    edit = found[0].edits[0]
    assert (edit.file, edit.line, edit.old, edit.text) == (
        "src/App.jsx",
        2,
        "./components/NavBar",
        "./components/Navbar",
    )


def test_correct_and_generated_imports_are_silent() -> None:
    found = review(
        {
            "package.json": "{}",
            "src/a.ts": "import b from './b.js'\nimport c from './c'\nimport d from './made'\n"
            "import React from 'react'\nimport logo from './logo.svg?raw'\n",
            "src/b.ts": "",
            "src/c/index.ts": "",
            "src/logo.svg": "",
        }
    ).imports()

    assert found == []


def test_an_include_with_other_capital_letters() -> None:
    found = review({"src/main.c": '#include "Queue.h"\n#include <stdio.h>\n', "src/queue.h": ""})

    assert [cause.subject for cause in found.imports()] == ["src/Queue.h"]


def test_an_include_that_is_found_through_another_folder() -> None:
    found = review({"src/main.c": '#include "queue.h"\n', "lib/inc/queue.h": "", "src/Queue.h": ""})

    assert found.imports() == []


def test_a_file_name_with_other_capital_letters() -> None:
    found = review({"app.py": "open('Data/input.csv')\nopen('made.csv')\n", "data/input.csv": ""})

    assert found.file_names() == [
        "app.py:1 uses Data/input.csv, but the file is in data/input.csv. "
        "Linux tells the two apart."
    ]


def test_a_test_that_imports_with_other_capital_letters() -> None:
    found = review({"package.json": "{}", "test/a.test.js": "require('../Calc')\n", "calc.js": ""})

    assert [cause.where for cause in found.imports()] == ["test/a.test.js:1"]


def files_of(root: Path) -> list[tuple[str, str]]:
    tree = FolderTree(root)
    found = Review(Facts(tree)).files(plan_part(tree))
    return [(cause.id, cause.headline) for cause in found]


def test_a_file_that_is_read_but_not_in_git(tmp_path: Path) -> None:
    code = (
        "import json, pandas as pd\n"
        "a = open('data/prices.csv')\n"
        "b = pd.read_csv('other.csv', sep=';')\n"
        "c = open('result.csv', 'w')\n"
        "d = open('cache.json')\n"
        "json.dump(d, open('cache.json', 'w'))\n"
        "e = open(name)\n"
        "f = open('nowhere.csv')\n"
    )
    root = make_repo(
        tmp_path / "app",
        {"main.py": code, ".gitignore": "*.csv\n"},
        {"data/prices.csv": "1\n", "other.csv": "1\n", "result.csv": "", "cache.json": "{}"},
    )

    assert files_of(root) == [
        ("not-committed", "main.py:2 uses data/prices.csv, which is not in git."),
        ("not-committed", "main.py:3 uses other.csv, which is not in git."),
    ]


def test_a_file_with_secrets_is_not_added_to_git(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path / "app",
        {"server.js": "fs.readFileSync('credentials.json', 'utf8')\n", ".gitignore": "cred*\n"},
        {"credentials.json": "{}"},
    )

    assert files_of(root) == [
        (
            "secret-file",
            "server.js:1 needs credentials.json, which holds secrets and is rightly not in git.",
        )
    ]


def test_a_file_that_is_opened_in_one_persons_home() -> None:
    found = review({"app.py": "open(r'C:\\Users\\bob\\a.csv')\nP = '/Users/ann/b.csv'\n"})

    assert [cause.headline for cause in found.opened_paths()] == [
        "app.py:1 uses C:\\Users\\bob\\a.csv, a folder on one person's computer."
    ]


def test_a_path_of_one_computer() -> None:
    found = review(
        {
            "app.py": "# like C:\\Users\\bob\\x\nDATA = r'C:\\Users\\bob\\data.csv'\n",
            "tests/test_app.py": "P = '/Users/ann/file'\n",
            "server.py": "HOME = '/home/user/app'\n",
        }
    )

    assert found.own_paths() == [
        "app.py:2 uses C:\\Users\\bob\\data.csv, a folder on one person's computer."
    ]


def test_the_readme_names_commands_that_do_not_exist() -> None:
    found = review(
        {
            "README.md": "# App\n\nRun `npm run serve`.\n\n```sh\npip install -r requirement.txt\n"
            "npm run dev\nmake setup\n```\nThen make sure it works.\n",
            "package.json": '{"scripts": {"dev": "vite"}}',
            "requirements.txt": "",
            "Makefile": "all:\n\ttrue\n",
        }
    )

    assert found.instructions() == [
        "README.md line 3 says npm run serve, but there is no script named serve.",
        "README.md line 6 uses requirement.txt, which is not in the project.",
        "README.md line 8 says make setup, but the Makefile has no target named setup.",
    ]


def test_a_variable_that_nothing_explains() -> None:
    code = (
        "import os\nA = os.environ['API_KEY']\nB = os.environ['HOME']\n"
        "os.environ['MADE'] = '1'\nC = os.environ['MADE']\nD = os.environ['TOLD']\n"
        "E = os.environ.get('OPTIONAL')\n"
    )
    found = review({"app.py": code, "README.md": "Set TOLD first.\n"})

    assert found.variables() == [
        "app.py:2 needs the variable API_KEY, and nothing tells people to set it."
    ]


def test_a_workflow_runs_a_script_that_does_not_exist() -> None:
    found = review(
        {
            "package.json": '{"scripts": {"dev": "vite"}}',
            ".github/workflows/ci.yml": "      - run: npm run lint\n      - run: npm run dev\n"
            "      - run: npm run build --if-present\n      # - run: npm run old\n"
            "      - run: npm run ${{ matrix.task }}\n",
        }
    )

    assert found.instructions() == [
        ".github/workflows/ci.yml line 1 says npm run lint, but there is no script named lint."
    ]


def test_a_correct_readme_is_silent() -> None:
    tree = MemoryTree(
        {
            "README.md": "```\nnpm run dev\nmake all\npip install -r requirements.txt\n```\n",
            "package.json": "{}",
            "web/package.json": '{"scripts": {"dev": "vite"}}',
            "requirements.txt": "",
            "Makefile": "all:\n\ttrue\n",
        }
    )
    found = Review(Facts(tree))

    assert found.instructions() == []
    assert found.warnings(plan_part(tree)) == []


def test_names_that_other_systems_cannot_store() -> None:
    found = review(
        {
            "src/aux.c": "",
            "notes: monday.txt": "",
            "data/Input.csv": "",
            "data/input.csv": "",
            "deep/" * 50 + "end.txt": "",
        }
    ).names_elsewhere()

    assert found == [
        "Windows does not allow the name notes: monday.txt (and 1 more), so git clone fails there.",
        f"The path {'deep/' * 50}end.txt is too long for Windows, so git clone fails there.",
        "data/Input.csv and data/input.csv differ only in capital letters. Windows and macOS keep "
        "one of the two.",
    ]


def test_a_file_and_a_folder_with_the_same_name() -> None:
    found = review({"BUILD": "", "build/run.sh": ""}).names_elsewhere()

    assert found == [
        "build/ and BUILD differ only in capital letters. Windows and macOS keep one of the two."
    ]


def test_ordinary_names_are_silent() -> None:
    names = ["Docs/a.md", "docs/b.md", "auxiliary.c", "src/console.py", "a..b", ".env.example"]
    names += ["com/example/App.java", "lib/null.js", "über uns/läuft.txt", "v1.0/notes.txt"]

    assert review(dict.fromkeys(names, "")).names_elsewhere() == []
