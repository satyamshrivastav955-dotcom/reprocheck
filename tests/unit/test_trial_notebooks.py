"""Notebooks: what is run, and why "Run All" stops for somebody else."""

from __future__ import annotations

import json

import pytest

from worksthere.trial import notebooks
from worksthere.trial.causes import Cause, Evidence, diagnose
from worksthere.trial.facts import Facts
from worksthere.trial.notebooks import names_made, python, read
from worksthere.trial.planner import project_folder
from worksthere.trial.pyimports import scan
from worksthere.trial.rooms import Outcome
from worksthere.trial.tree import Folder

from .trial_projects import MemoryTree, notebook, plan_part

# What "jupyter execute" really prints; "{code}" is the failing cell.
START = """\
[NbClientApp] Executing eda.ipynb
[NbClientApp] Executing notebook with kernel: python3
Traceback (most recent call last):
  File "/home/dev/venv/bin/jupyter-execute", line 10, in <module>
    sys.exit(main())
  File "/home/dev/venv/lib/python3.12/site-packages/nbclient/client.py", line 918, in _check_raise
    raise CellExecutionError.from_cell_and_msg(cell, exec_reply_content)
nbclient.exceptions.CellExecutionError: An error occurred while executing the following cell:
------------------
{code}
------------------


"""
LINE = "-" * 75 + "\n"


def failing(code: str, message: str) -> str:
    return START.format(code=code) + message


def error(name: str, text: str, cell: int, line: str, more: str = "") -> str:
    """One exception, as IPython shows it."""

    head = f"{name:<42}Traceback (most recent call last)\n"
    return f"{LINE}{head}Cell In[{cell}], line 1\n----> 1 {line}\n{more}\n{name}: {text}\n\n"


def reason(files: dict[str, str], output: str, left_out: tuple[str, ...] = ()) -> Cause | None:
    tree = MemoryTree(files, left_out=left_out)
    part = plan_part(tree)
    step = part.named("notebook")[0]
    text = output.replace("$PROJECT", project_folder(tree))
    outcome = Outcome(1, 1.0, text)
    evidence = Evidence(Facts(tree, "."), part, step, outcome, project_folder(tree))
    return diagnose(evidence)


# --- reading ---------------------------------------------------------------------------


def test_only_code_that_runs_counts_as_a_cell() -> None:
    book = read(notebook("#md # Title", "import math", "  \n", "x = 1\ny = 2", "print(x)"))
    assert book.cells == ("import math", "x = 1\ny = 2", "print(x)")
    assert [book.cell(line) for line in (1, 2, 3, 4)] == [1, 2, 2, 3]


def test_the_format_of_2014_is_read_too() -> None:
    cell = {"cell_type": "code", "input": ["print(1)"], "language": "python"}
    text = json.dumps({"worksheets": [{"cells": [cell]}], "nbformat": 3})
    assert read(text).cells == ("print(1)",)


@pytest.mark.parametrize("text", ["", "[]", '{"cells": 3}', '<<<<<<< HEAD\n{"cells": []}'])
def test_other_files_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        read(text)


def test_commands_for_the_shell_are_not_python() -> None:
    cell = "%matplotlib inline\n!pip install a \\\n  b\nfiles = !ls\ndf.head?\nimport math"
    assert python(cell) == "pass\npass\n\nfiles = None\npass\nimport math"
    assert python("%%bash\nls\npwd") == "\n\n"
    assert python("%%time\nimport math") == "pass\nimport math"


def test_the_names_that_a_cell_makes() -> None:
    cell = (
        "import os.path as p, sys\nfrom math import pi\ndef load(a): b = 1\n"
        "for i in [x for x in 'ab']:\n    total = i\nwith open('f') as file: pass"
    )
    assert names_made(cell) == {"p", "sys", "pi", "load", "i", "total", "file"}
    assert names_made("print 'old'\nvalue = 3") >= {"value"}


def test_packages_that_a_notebook_installs() -> None:
    book = read(notebook("!pip install -q seaborn==0.13 'pandas[excel]'", "%pip install tqdm"))
    assert {"seaborn", "tqdm"} <= book.installed
    assert not any(name.startswith("-") for name in book.installed)


# --- the plan --------------------------------------------------------------------------


def commands(files: dict[str, str]) -> list[str]:
    return [step.command for step in plan_part(MemoryTree(files)).steps]


def test_every_notebook_runs_from_top_to_bottom() -> None:
    part = plan_part(
        MemoryTree(
            {
                "requirements.txt": "numpy\n",
                "10 end.ipynb": notebook("print(3)"),
                "2 middle.ipynb": notebook("import numpy"),
                "more/deep.ipynb": notebook("print(1)"),
                ".ipynb_checkpoints/2 middle-checkpoint.ipynb": notebook("print(2)"),
                "empty.ipynb": notebook("#md nothing"),
            }
        )
    )
    assert [step.name for step in part.steps][:3] == ["install", "imports", "set up"]
    assert [step.command for step in part.named("notebook")] == [
        "jupyter execute --kernel_name=python3 '2 middle.ipynb'",
        "jupyter execute --kernel_name=python3 '10 end.ipynb'",
        "jupyter execute --kernel_name=python3 more/deep.ipynb",
    ]


def test_uv_needs_no_extra_step_for_jupyter() -> None:
    files = {
        "pyproject.toml": "[project]\nname='x'\nversion='1'\ndependencies=[]\n",
        "uv.lock": "version = 1\n",
        "eda.ipynb": notebook("print(1)"),
    }
    assert commands(files)[-1] == (
        "uv run --with nbclient --with ipykernel --with ipywidgets "
        "jupyter execute --kernel_name=python3 eda.ipynb"
    )


def test_many_notebooks_are_not_all_run() -> None:
    files = {f"week{number}.ipynb": notebook("print(1)") for number in range(1, 13)}
    part = plan_part(MemoryTree(files))
    assert [step.source for step in part.named("notebook")][-1] == "week10.ipynb"
    assert part.notes == ["Only the first 10 of 12 notebooks were run."]


def test_notebooks_for_other_places_are_only_mentioned() -> None:
    part = plan_part(
        MemoryTree(
            {
                "a.ipynb": notebook("print(1)"),
                "b.ipynb": notebook("library(ggplot2)", language="R"),
                "c.ipynb": notebook(
                    "from google.colab import drive\ndrive.mount('/content/drive')"
                ),
            }
        )
    )
    assert [step.source for step in part.named("notebook")] == ["a.ipynb"]
    assert part.notes == [
        "b.ipynb is written in R, so it was not run.",
        "c.ipynb is made for Google Colab, so it was not run.",
    ]


def test_a_notebook_only_for_colab_cannot_be_checked() -> None:
    part = plan_part(MemoryTree({"c.ipynb": notebook("import google.colab")}))
    assert part.refusal == "c.ipynb is made for Google Colab, so it was not run."


def test_colab_is_no_problem_when_the_notebook_can_do_without() -> None:
    cell = "try:\n    import google.colab\n    here = True\nexcept ImportError:\n    here = False"
    assert plan_part(MemoryTree({"c.ipynb": notebook(cell)})).named("notebook")


def test_what_jupyter_brings_along_needs_no_declaration() -> None:
    cell = "from IPython.display import display\nimport pandas"
    part = plan_part(MemoryTree({"a.ipynb": notebook(cell)}))
    assert part.named("imports")[0].command.endswith(' "import pandas"')


def test_imports_are_found_in_the_right_cell() -> None:
    text = notebook("%cd data\nx = 1", "print 'broken'", "import json\nimport seaborn as sns")
    tree = MemoryTree({"a.ipynb": text})
    use = scan(Folder(tree), ["a.ipynb"]).outside["seaborn"]
    assert tree.spot(use.file, use.line) == "a.ipynb cell [3]"


def test_tests_are_better_evidence_than_notebooks() -> None:
    files = {"a.ipynb": notebook("print(1)"), "test_a.py": "def test_a():\n    pass\n"}
    assert not plan_part(MemoryTree(files)).named("notebook")


# --- why it stops ----------------------------------------------------------------------


def test_a_file_that_was_not_committed() -> None:
    cell = "df = open('data/sales.csv')"
    message = "[Errno 2] No such file or directory: 'data/sales.csv'"
    cause = reason(
        {"work/eda.ipynb": notebook("import math", cell)},
        failing(cell, error("FileNotFoundError", message, 2, cell)),
        left_out=("work/data/sales.csv",),
    )
    assert cause is not None and cause.id == "not-committed"
    assert cause.headline == (
        "work/eda.ipynb cell [2] uses data/sales.csv, but work/data/sales.csv is not in git."
    )
    assert cause.fix == ("git add work/data/sales.csv",)


def test_a_file_that_nobody_has() -> None:
    cell = "df = open('sales.csv')"
    message = "[Errno 2] No such file or directory: 'sales.csv'"
    cause = reason(
        {"eda.ipynb": notebook(cell)}, failing(cell, error("FileNotFoundError", message, 1, cell))
    )
    assert cause is not None and cause.id == "missing-file"
    assert cause.headline == "eda.ipynb cell [1] needs sales.csv, which is not in the project."


def test_cells_that_were_run_in_another_order() -> None:
    cell = "total = sum(prices)"
    output = failing(cell, error("NameError", "name 'prices' is not defined", 1, cell))
    cause = reason({"eda.ipynb": notebook(cell, "print(1)", "prices = [1, 2]")}, output)
    assert cause is not None and cause.id == "cell-order"
    assert cause.headline == (
        "eda.ipynb cell [1] uses prices, which is only made later, in cell [3]."
    )
    assert cause.fix == ("Move the cell that makes prices up, then choose Restart and Run All.",)


def test_a_cell_that_was_deleted() -> None:
    cell = "total = np.sum([1])"
    output = failing(cell, error("NameError", "name 'np' is not defined", 1, cell))
    cause = reason({"eda.ipynb": notebook(cell)}, output)
    assert cause is not None and cause.id == "cell-order"
    assert cause.headline == "eda.ipynb cell [1] uses np, which no cell makes."
    assert cause.fix[0].startswith("Add import numpy as np to an earlier cell")


@pytest.mark.parametrize(
    ("path", "place"),
    [
        ("/content/drive/MyDrive/sales.csv", "in one person's Google Drive"),
        ("/content/sales.csv", "in one session of Google Colab"),
        ("/kaggle/input/titanic/train.csv", "on Kaggle"),
    ],
)
def test_a_file_of_an_online_service(path: str, place: str) -> None:
    cell = f"df = open('{path}')"
    message = f"[Errno 2] No such file or directory: '{path}'"
    output = failing(cell, error("FileNotFoundError", message, 1, cell))
    cause = reason({"eda.ipynb": notebook(cell)}, output)
    assert cause is not None and cause.id == "missing-file"
    assert cause.headline == f"eda.ipynb cell [1] needs {path}, which exists only {place}."


def test_a_file_that_the_notebook_asks_everybody_to_upload() -> None:
    said = "Didn't find NAM's input audio file. Please upload input.wav"
    output = failing("a.ipynb", error("FileNotFoundError", said, 1, "run()"))
    cause = reason({"a.ipynb": notebook("run()")}, output)
    assert cause is not None and (cause.id, cause.fault) == ("missing-file", "known")
    assert cause.headline == "a.ipynb cell [1] needs input.wav, and asks you to upload it."


def test_a_key_that_a_notebook_asks_for() -> None:
    code = 'import os\nassert os.environ.get("OPENAI_API_KEY"), "set OPENAI_API_KEY in .env"'
    files = {"a.ipynb": notebook(code)}
    output = failing(
        "a.ipynb", error("AssertionError", "set OPENAI_API_KEY in .env", 1, code.split("\n")[1])
    )
    cause = reason({**files, "README.md": "Fill in OPENAI_API_KEY in `.env`.\n"}, output)
    assert cause is not None and (cause.id, cause.fault) == ("variable", "known")
    cause = reason(files, output)
    assert cause is not None and (cause.id, cause.fault) == ("variable", "project")


def test_an_error_in_a_file_of_the_project_names_that_file() -> None:
    more = (
        "\nFile ~/app/helper.py:2, in load()\n      1 def load():\n"
        "----> 2     return open('nothing.csv').read()\n"
    )
    message = "[Errno 2] No such file or directory: 'nothing.csv'"
    output = failing("load()", error("FileNotFoundError", message, 1, "load()", more))
    files = {"eda.ipynb": notebook("load()"), "helper.py": "def load():\n    return 1\n"}
    cause = reason(files, output)
    assert cause is not None
    assert cause.headline == "helper.py:2 needs nothing.csv, which is not in the project."


def test_every_other_error_is_shown_with_its_line() -> None:
    cell = "prices['total']"
    cause = reason(
        {"eda.ipynb": notebook("prices = {}", cell)},
        failing(cell, error("KeyError", "'total'", 2, cell)),
    )
    assert cause is not None and cause.id == "notebook-error"
    assert cause.headline == "eda.ipynb cell [2] stops with KeyError: 'total'"
    assert cause.details == ("The line is: prices['total']",)


def test_the_last_of_several_errors_ended_the_cell() -> None:
    first = error("KeyError", "'price'", 1, "raise ValueError('no price') from error")
    between = "The above exception was the direct cause of the following exception:\n\n"
    second = error("ValueError", "no price", 2, "f()").removeprefix(LINE)
    cause = reason(
        {"eda.ipynb": notebook("def f(): pass", "f()")}, failing("f()", first + between + second)
    )
    assert cause is not None
    assert cause.headline == "eda.ipynb cell [2] stops with ValueError: no price"


def test_errors_without_a_traceback() -> None:
    files = {"eda.ipynb": notebook("x = 1", "%nosuchmagic 3", "print 'hello'")}
    magic = (
        "----- stderr -----\nUsageError: Line magic function `%nosuchmagic` not found.\n"
        "------------------\n\n"
    )
    cause = reason(files, failing("%nosuchmagic 3", magic))
    assert cause is not None
    assert cause.headline == (
        "eda.ipynb cell [2] stops with UsageError: Line magic function `%nosuchmagic` not found."
    )
    text = "  Cell In[3], line 1\n    print 'hello'\n    ^\nSyntaxError: Missing parentheses\n\n"
    cause = reason(files, failing("print 'hello'", text))
    assert cause is not None
    assert cause.headline == "eda.ipynb cell [3] stops with SyntaxError: Missing parentheses"
    assert cause.details == ("The line is: print 'hello'",)


def test_a_notebook_with_the_marks_of_a_merge() -> None:
    output = "nbformat.reader.NotJSONError: Notebook does not appear to be JSON: '{\\n <<<<<<< HEAD"
    broken = notebook("print(1)").replace('{"cells"', '{\n<<<<<<< HEAD\n"cells"')
    cause = reason({"eda.ipynb": broken}, output)
    assert cause is not None
    assert cause.headline == "eda.ipynb is not a valid notebook, so Jupyter cannot open it."
    assert cause.details == ("It contains the marks of a git merge conflict.",)


def test_a_process_that_died_says_nothing_about_the_project() -> None:
    output = "nbclient.exceptions.DeadKernelError: Kernel died\n"
    cause = reason({"eda.ipynb": notebook("print(1)")}, output)
    assert cause is not None and (cause.id, cause.fault) == ("memory", "room")


def test_notebooks_with_gaps_for_readers_are_not_run() -> None:
    files = {
        "blank/chap03.ipynb": notebook("print(line1)"),
        "chapters/chap03.ipynb": notebook("line1 = 1"),
    }
    part = plan_part(MemoryTree(files))
    assert [step.source for step in part.named("notebook")] == ["chapters/chap03.ipynb"]
    assert "blank/chap03.ipynb is for readers to fill in, so it was not run." in part.notes
    # With nothing else to run, they are still the best that there is.
    only = plan_part(MemoryTree({"exercises/one.ipynb": notebook("print(1)")}))
    assert [step.source for step in only.named("notebook")] == ["exercises/one.ipynb"]


def _cell(code: str, *outputs: dict[str, object]) -> dict[str, object]:
    return {"cell_type": "code", "source": code, "outputs": list(outputs)}


def test_an_error_that_a_lesson_shows_is_expected() -> None:
    error = {"output_type": "error", "ename": "TypeError"}
    result = {"output_type": "stream", "text": "ok"}
    text = json.dumps({"cells": [_cell("name[2] = 'a'", error), _cell("print('ok')", result)]})
    shown = notebooks.read(text)
    given_up = notebooks.read(json.dumps({"cells": [_cell("name[2] = 'a'", error)]}))
    stop = notebooks.Stop(1, "name[2] = 'a'", "TypeError: 'str' object does not support it")

    assert shown.expects(stop)
    assert not given_up.expects(stop)
    assert not shown.expects(notebooks.Stop(1, "name[2] = 'a'", "KeyError: 'a'"))
    assert given_up.expects(
        notebooks.Stop(1, "x[2] = 'a'  # This will raise an error", "TypeError")
    )
    assert not given_up.expects(notebooks.Stop(1, "x = load('error.csv')", "KeyError: 'a'"))
