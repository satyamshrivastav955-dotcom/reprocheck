"""The first-run welcome: exact text goldens, ANSI styling, routing and widths.

Text and styling are tested separately: goldens are compared uncoloured, and
styling tests only inspect which escape sequences appear.
"""

import io
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from worksthere import __version__
from worksthere.cli import _argument_parser, _ParserExit, main
from worksthere.terminal.style import known_terminal_size
from worksthere.welcome import layout_for, render_welcome

GOLDEN = Path(__file__).parent / "golden"
SEQUENCE = re.compile("\x1b\\[[0-9;]*m")
WIDTHS = (20, 30, 40, 56, 69, 70, 77, 80, 120, 200)
KNOWN = (80, 26)


def golden(name: str) -> str:
    return (GOLDEN / f"welcome_{name}.txt").read_text(encoding="utf-8")


def render(width=80, *, color=False, size=None, tty=False, plain=False, **kwargs):
    return render_welcome(
        "0.1.0", color=color, width=width, size=size, tty=tty, plain=plain, **kwargs
    )


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


# --- exact plain-text goldens (no ANSI anywhere) ---------------------------------------


@pytest.mark.parametrize("width", (70, 80, 120))
def test_wordmark_golden(width):
    text = render(width, size=(width, 26), tty=True)
    assert text == golden("wordmark")
    assert "\x1b" not in text


@pytest.mark.parametrize("width", (70, 77, 80, 120, 200))
def test_standard_golden(width):
    assert render(width) == golden("standard")


@pytest.mark.parametrize(
    "kwargs",
    (
        {"tty": False, "size": None},
        {"tty": True, "size": None},
        {"tty": True, "size": (80, 25)},
        {"tty": True, "size": (69, 40)},
        {"tty": True, "size": KNOWN, "plain": True},
    ),
)
def test_standard_golden_when_the_wordmark_is_not_allowed(kwargs):
    assert render(80, **kwargs) == golden("standard")


def test_standard_golden_for_a_dumb_terminal():
    with patch.dict(os.environ, {"TERM": "dumb"}):
        assert render(80, size=KNOWN, tty=True) == golden("standard")


@pytest.mark.parametrize("width", (36, 40, 56, 69))
def test_narrow_golden(width):
    assert render(width) == golden("narrow")


def test_line_counts_and_ascii():
    assert len(golden("wordmark").splitlines()) == 23
    assert len(golden("standard").splitlines()) == 18
    assert len(golden("narrow").splitlines()) == 21
    for name in ("wordmark", "standard", "narrow"):
        assert golden(name).isascii()


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("known", (None, KNOWN))
def test_no_line_is_longer_than_the_terminal(width, known):
    size = None if known is None else (width, 26)
    text = render(width, size=size, tty=known is not None)
    assert text.isascii()
    assert max(map(len, text.splitlines())) <= width


@pytest.mark.parametrize(
    ("width", "size", "tty", "dumb", "plain", "expected"),
    [
        (80, (80, 26), True, False, False, "wordmark"),
        (80, (80, 25), True, False, False, "standard"),
        (70, (70, 26), True, False, False, "wordmark"),
        (69, (69, 40), True, False, False, "narrow"),
        (80, None, True, False, False, "standard"),
        (80, (80, 26), False, False, False, "standard"),
        (80, (80, 26), True, True, False, "standard"),
        (80, (80, 26), True, False, True, "standard"),
        (120, (120, 50), True, False, False, "wordmark"),
    ],
)
def test_layout_for_table(width, size, tty, dumb, plain, expected):
    assert layout_for(width=width, size=size, tty=tty, dumb=dumb, plain=plain) == expected


def test_known_terminal_size_never_guesses():
    class NoSize(io.StringIO):
        def isatty(self):
            return True

        def fileno(self):
            raise io.UnsupportedOperation("fileno")

    class Broken(io.StringIO):
        def isatty(self):
            return True

        def fileno(self):
            raise OSError("no console")

    class Reporting(io.StringIO):
        columns = 90
        rows = 30

    with patch.dict(os.environ, {"COLUMNS": "200", "LINES": "60"}):
        assert known_terminal_size(io.StringIO()) is None
        assert known_terminal_size(NoSize()) is None
        assert known_terminal_size(Broken()) is None
        assert known_terminal_size(None) is None
    assert known_terminal_size(Reporting()) == (90, 30)


# --- ANSI styling (no whole-screen comparisons) ----------------------------------------

CASES = (
    ("wordmark", dict(width=80, size=KNOWN, tty=True)),
    ("standard", dict(width=80)),
    ("narrow", dict(width=40)),
)


@pytest.mark.parametrize(("name", "kwargs"), CASES)
def test_only_cyan_and_reset_sequences(name, kwargs):
    text = render(color=True, **kwargs)
    assert set(SEQUENCE.findall(text)) <= {"\x1b[36m", "\x1b[0m"}
    assert "\x1b[36m" in text


@pytest.mark.parametrize(("name", "kwargs"), CASES)
def test_styling_does_not_change_text(name, kwargs):
    assert SEQUENCE.sub("", render(color=True, **kwargs)) == golden(name)


def _cyan_spans(text: str) -> list[str]:
    return re.findall("\x1b\\[36m(.*?)\x1b\\[0m", text)


def test_cyan_roles_standard_and_wordmark():
    commands = ["worksthere scan .", "worksthere plan .", "worksthere doctor", "worksthere --help"]
    standard = _cyan_spans(render(color=True))
    assert standard == ["GET STARTED", *commands, "HOW IT WORKS", "worksthere scan ."]
    wordmark = _cyan_spans(render(color=True, size=KNOWN, tty=True))
    assert len(wordmark) == 5 + len(standard)
    assert all(set(span) <= {"#", " "} for span in wordmark[:5])
    assert wordmark[5:] == standard


def test_cyan_roles_narrow():
    spans = _cyan_spans(render(40, color=True))
    assert spans[0] == "GET STARTED" and "HOW IT WORKS" in spans
    assert spans.count("worksthere scan .") == 2


@pytest.mark.parametrize(
    "environment",
    (
        {"NO_COLOR": "1"},
        {"NO_COLOR": ""},
        {"TERM": "dumb"},
        {"NO_COLOR": "1", "TERM": "xterm"},
    ),
)
@pytest.mark.parametrize("flags", ([], ["--color", "always"]))
def test_no_ansi_matrix(environment, flags):
    with patch.dict(os.environ, environment), patch("sys.stdout", _TTY()) as out:
        assert main(flags) == 0
    assert "\x1b" not in out.getvalue()


def test_plain_and_redirected_output_have_no_ansi():
    for flags in (["--plain"], ["--plain", "--color", "always"], []):
        out = io.StringIO()
        with patch.dict(os.environ, {"TERM": "xterm"}), redirect_stdout(out):
            assert main(flags) == 0
        assert "\x1b" not in out.getvalue(), flags


def test_color_always_on_a_pipe_is_cyan_only_and_never_the_wordmark():
    out = io.StringIO()
    env = {k: v for k, v in os.environ.items() if k not in ("NO_COLOR", "TERM")}
    with patch.dict(os.environ, env, clear=True), redirect_stdout(out):
        assert main(["--color", "always"]) == 0
    text = out.getvalue()
    assert set(SEQUENCE.findall(text)) <= {"\x1b[36m", "\x1b[0m"}
    assert SEQUENCE.sub("", text) == golden("standard").replace("0.1.0", __version__)


def test_no_color_keeps_the_wordmark_text_on_a_known_tty():
    with patch.dict(os.environ, {"NO_COLOR": "1"}):
        text = render_welcome("0.1.0", color=None, stream=_TTY(), width=80, size=KNOWN)
    assert text == golden("wordmark")


# --- behaviour, routing, compatibility --------------------------------------------------


def test_bare_command_on_a_tty_prints_the_welcome_and_never_opens_the_shell():
    class Stdin(io.StringIO):
        def isatty(self):
            return True

        def read(self, *args):
            raise AssertionError("stdin must not be read")

        readline = read

    out, err = _TTY(), io.StringIO()
    with (
        patch("sys.stdin", Stdin()),
        patch("sys.stdout", out),
        patch("sys.stderr", err),
        patch.dict(os.environ, {"TERM": "xterm"}),
        patch("worksthere.terminal.session.launch_session") as session,
    ):
        assert main([]) == 0
    session.assert_not_called()
    assert "GET STARTED" in out.getvalue()
    assert err.getvalue() == ""


def test_welcome_needs_no_optional_package():
    out = io.StringIO()
    blocked = {"prompt_toolkit": None, "rich": None}
    with patch.dict(sys.modules, blocked), redirect_stdout(out), redirect_stderr(io.StringIO()):
        assert main([]) == 0
    assert "GET STARTED" in out.getvalue()


def test_shell_still_opens_the_shell_on_a_tty_and_fails_without_one():
    with (
        patch("sys.stdin", _TTY()),
        patch("sys.stdout", _TTY()),
        patch.dict(os.environ, {"TERM": "xterm"}),
        patch("worksthere.terminal.session.launch_session", return_value=0) as session,
    ):
        assert main(["shell"]) == 0
    session.assert_called_once()
    err = io.StringIO()
    with redirect_stdout(io.StringIO()), redirect_stderr(err):
        assert main(["shell"]) == 2
    assert "requires a terminal" in err.getvalue()


def test_starter_commands_exist_in_the_real_parser():
    parser = _argument_parser()
    for argv in (["scan", "."], ["plan", "."], ["doctor"]):
        assert parser.parse_args(argv).command == argv[0]
    assert parser.parse_args(["experiment", ".", "--receipt", "r.json"]).receipt == "r.json"
    with pytest.raises(_ParserExit):
        parser.parse_args(["--help"])


def test_copy_states_the_safety_boundaries():
    text = golden("standard")
    assert "runs none of its code" in text
    assert "runs only after approval" in text


def test_root_has_no_json_format_so_the_welcome_cannot_reach_json():
    err = io.StringIO()
    with redirect_stdout(io.StringIO()), redirect_stderr(err):
        assert main(["--format", "json"]) == 2


def test_welcome_survives_ascii_and_cp1252_streams():
    for encoding in ("ascii", "cp1252"):
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding=encoding, errors="strict")
        stream.write(render())
        stream.flush()
