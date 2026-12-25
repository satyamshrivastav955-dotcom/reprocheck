"""What a README tells people to type, as the check understands it."""

from __future__ import annotations

import pytest

from worksthere.trial.pyimports import package_of_program, provides
from worksthere.trial.readme import installs, installs_in, starts
from worksthere.trial.tree import Folder

from .trial_projects import MemoryTree


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("pip install flask==2.0 requests", ["flask==2.0", "requests"]),
        ("1. Run `pip3 install flask` and then `python app.py`", ["flask"]),
        ("```\n$ pip install numpy \\\n    pandas\n```", ["numpy", "pandas"]),
        ("    (venv) $ python -m pip install --user -U 'uvicorn[standard]>=0.2'  # server",
         ["uvicorn[standard]>=0.2"]),
        ("PS C:\\app> py -m pip install flask", ["flask"]),
        ("C:\\Users\\me>pip install flask", ["flask"]),
        ("!pip install pandas", ["pandas"]),
        ("%pip install pandas", ["pandas"]),
        ("- sudo pip install scapy.", ["scapy"]),
        ("<pre>pip install flask</pre>", ["flask"]),
        ("cd app && pip install flask && python app.py", ["flask"]),
        ("RUN pip install --no-cache-dir flask gunicorn", ["flask", "gunicorn"]),
        ("conda install -c conda-forge numpy", ["numpy"]),
        ("npm install -g nodemon", ["nodemon"]),
        ("pip install git+https://github.com/a/b.git", ["git+https://github.com/a/b.git"]),
        # the end of a sentence, a placeholder and the project itself
        ("pip install flask in your terminal", ["flask"]),
        ("pip install <package>", []),
        ("pip install .", []),
        ("pip install -e .[dev]", []),
        ("You can install flask with pip.", []),
    ],
)  # fmt: skip
def test_install_commands(text: str, expected: list[str]) -> None:
    found = [name for one in installs_in(text, "README.md") for name in one.packages]
    assert found == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("### <img src='a.svg' /> Requirements\n\n***\n\n- python 3.8\n- torch 2.4.1+cu118\n"
         "- numpy 1.24.1\n\n### Training\n\n- fast 2.0\n", ["torch==2.4.1", "numpy==1.24.1"]),
        ("**Dependencies:**\n* PyTorch >= 1.8\n* `tqdm`\n* opencv\n",
         ["torch>=1.8", "tqdm", "opencv-python"]),
        ("Requirements\n------------\nscipy==1.10\nany text\n", ["scipy==1.10"]),
        ("## Requirements\n- Python 3.8 or newer\n- A camera with 2.0 megapixels\n", []),
        ("## Features\n- flask 2.0\n", []),
    ],
)  # fmt: skip
def test_packages_in_a_list(text: str, expected: list[str]) -> None:
    found = [name for one in installs_in(text, "README.md") for name in one.packages]
    assert found == expected


def test_where_packages_come_from() -> None:
    text = "# App\n\npip install torch -r more.txt --index-url https://example.com/cpu --pre\n"
    (one,) = installs_in(text, "docs/install.md")

    assert (one.packages, one.lists) == (("torch",), ("docs/more.txt",))
    assert one.options == ("--index-url", "https://example.com/cpu", "--pre")
    assert (one.tool, one.file, one.line) == ("pip", "docs/install.md", 3)


def test_the_readme_at_the_top_speaks_for_a_folder_too() -> None:
    tree = MemoryTree(
        {
            "README.md": "pip install flask\npip install -r server/req.txt\n",
            "server/README.md": "pip install six\n",
        }
    )
    found = installs(Folder(tree, "server"))

    assert [one.packages for one in found] == [("six",), ("flask",), ()]
    assert found[2].lists == ("server/req.txt",)


FILES = {
    "app.py": "",
    "train.py": "",
    "data.csv": "",
    "src/server.py": "",
    "pkg/__main__.py": "",
    "api/main.py": "",
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("`python3 app.py`", "python app.py"),
        ("uv run python ./src/server.py --port 8000", "python src/server.py --port 8000"),
        ("python -m pkg --fast", "python -m pkg --fast"),
        ("uvicorn api.main:app --reload --port 1", "uvicorn api.main:app --port 1"),
        ("streamlit run app.py", "streamlit run app.py"),
        ("python app.py --data data.csv", "python app.py --data data.csv"),
        ("python app.py --output result.png", "python app.py --output result.png"),
        # arguments that only fit somebody else's files
        ("python app.py --data mine.csv", "python app.py"),
        ("python app.py <file>", "python app.py"),
        ("python app.py --key YOUR_KEY", "python app.py"),
        # the program itself before what prepares it
        ("python train.py\npython app.py", "python app.py"),
        ("python app.py --in x.csv\npython src/server.py", "python src/server.py"),
        ("python train.py", "python train.py"),
        # nothing of this project
        ("python other.py", None),
        ("python -m venv env", None),
        ("python -m pytest", None),
    ],
)
def test_start_commands(text: str, expected: str | None) -> None:
    found = starts(Folder(MemoryTree({**FILES, "README.md": text})))
    assert (found[0].command if found else None) == expected


@pytest.mark.parametrize(
    ("package", "module", "expected"),
    [
        ("opencv-python-headless", "cv2", True),
        ("opencv-contrib-python", "cv2", True),
        ("Pillow", "PIL", True),
        ("scikit_learn>=1", "sklearn.tree", True),
        ("python-telegram-bot[all]==21", "telegram", True),
        ("pyserial", "serial", True),
        ("tensorflow-gpu", "tensorflow", True),
        ("discord.py", "discord", True),
        ("git+https://github.com/openai/clip.git", "clip", True),
        ("flask-cors", "flask_cors", True),
        ("requests", "httpx", False),
        ("numpy", "np", False),
    ],
)
def test_the_package_of_a_module(package: str, module: str, expected: bool) -> None:
    assert provides(package, module) is expected


def test_the_package_of_a_program() -> None:
    assert package_of_program("uvicorn") == "uvicorn"
    assert package_of_program("django-admin") == "django"
    assert package_of_program("ffmpeg") is None
