"""Record the real command in a real terminal: ``python packaging/demo/record.py FOLDER``.

Makes a small project with two ordinary mistakes, checks it, repairs it and checks it again.
FOLDER gets ``demo.cast`` (asciicast v2) and what ``--json`` says.  Needs Docker, and Linux
or macOS for the terminal.  Nothing in the recording is edited; ``picture.py`` only
shortens the waiting.
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import struct
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path

COLUMNS, ROWS = 84, 30
FILES = {
    "app.py": (
        "import requests\n\nfrom helper import celsius\n\n\n"
        "def report(city: str) -> str:\n"
        '    answer = requests.get(f"https://wttr.in/{city}?format=j1", timeout=10)\n'
        '    now = answer.json()["current_condition"][0]\n'
        '    return f"{city}: {celsius(now)}"\n'
    ),
    "test_app.py": (
        "import app\nfrom helper import celsius\n\n\n"
        'def test_celsius():\n    assert celsius({"temp_C": "21"}) == "21 °C"\n\n\n'
        "def test_report():\n    assert callable(app.report)\n"
    ),
    "requirements.txt": "pytest\n",
    "README.md": "# Weather\n\nShows the weather of a city.\n",
}
# The file that its author forgot to add.
FORGOTTEN = {"helper.py": "def celsius(now: dict) -> str:\n    return f\"{now['temp_C']} °C\"\n"}


class Recorder:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.events: list[tuple[float, str, str]] = []
        self.started = time.monotonic()

    def write(self, text: str) -> None:
        self.events.append((round(time.monotonic() - self.started, 3), "o", text))

    def type(self, command: str) -> None:
        self.write("\x1b[1;32m$\x1b[0m ")
        time.sleep(0.6)
        for letter in command:
            self.write(letter)
            time.sleep(0.05)
        time.sleep(0.4)
        self.write("\r\n")

    def run(self, command: str) -> int:
        """Type a command, run it in a terminal of its own and keep what it draws."""

        self.type(command)
        process, terminal = pty.fork()
        if process == 0:
            os.chdir(self.folder)
            os.execvp("sh", ["sh", "-c", command])
        fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
        rest = b""
        while True:
            try:
                data = os.read(terminal, 65536)
            except OSError:
                break
            if not data:
                break
            data = rest + data
            # A letter may arrive in two halves.
            text = data.decode("utf-8", "ignore")
            rest = data[len(text.encode()) :] if len(data) - len(text.encode()) < 4 else b""
            self.write(text)
        _, status = os.waitpid(process, 0)
        time.sleep(1.5)
        return os.waitstatus_to_exitcode(status)

    def save(self, path: Path) -> None:
        head = {"version": 2, "width": COLUMNS, "height": ROWS, "title": "worksthere"}
        lines = [json.dumps(head), *(json.dumps(item, ensure_ascii=False) for item in self.events)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    results = Path(sys.argv[1]).resolve()
    results.mkdir(parents=True, exist_ok=True)
    os.environ["TERM"] = "xterm-256color"
    os.environ.pop("GITHUB_ACTIONS", None)
    os.environ.pop("CI", None)
    with tempfile.TemporaryDirectory() as home:
        folder = Path(home) / "weather"
        folder.mkdir()

        def git(*arguments: str) -> None:
            identity = ("-c", "user.name=Demo", "-c", "user.email=demo@example.com")
            subprocess.run(["git", *identity, *arguments], cwd=folder, check=True)

        git("init", "--quiet")
        for name, text in FILES.items():
            (folder / name).write_text(text, encoding="utf-8")
        git("add", ".")
        git("commit", "--quiet", "-m", "Show the weather")
        for name, text in FORGOTTEN.items():
            (folder / name).write_text(text, encoding="utf-8")

        recorder = Recorder(folder)
        codes = [recorder.run(command) for command in ("worksthere", "worksthere fix --yes")]
        codes.append(recorder.run("worksthere"))
        recorder.save(results / "demo.cast")
        answer = subprocess.run(
            ["worksthere", "--json"], cwd=folder, capture_output=True, text=True, encoding="utf-8"
        )
        (results / "after.json").write_text(answer.stdout, encoding="utf-8")
    print("exit codes:", codes)
    return 0 if codes == [1, 0, 0] else 1


if __name__ == "__main__":
    raise SystemExit(main())
