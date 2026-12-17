"""Problems that are visible without running anything."""

from __future__ import annotations

from worksthere.trial.facts import Facts
from worksthere.trial.review import Review

from .trial_projects import MemoryTree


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


def test_a_correct_readme_is_silent() -> None:
    found = review(
        {
            "README.md": "```\nnpm run dev\nmake all\npip install -r requirements.txt\n```\n",
            "package.json": "{}",
            "web/package.json": '{"scripts": {"dev": "vite"}}',
            "requirements.txt": "",
            "Makefile": "all:\n\ttrue\n",
        }
    )

    assert found.instructions() == []
    assert found.warnings() == []
