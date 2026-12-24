import io
import re
import unittest
from unittest.mock import patch

from worksthere.welcome import color_enabled, render_welcome

ANSI = re.compile(r"\x1b\[[0-9;]*m")
WIDTHS = (20, 40, 80, 100, 111, 112, 120, 160, 200)


def _normalized(rendered: str) -> str:
    lines = (ANSI.sub("", line).strip() for line in rendered.splitlines())
    return " ".join(
        line.strip("|").strip().removeprefix("> ")
        for line in lines
        if line and not line.startswith("+")
    )


class _TTYBuffer(io.StringIO):
    def __init__(self, columns: int = 120) -> None:
        super().__init__()
        self.columns = columns

    def isatty(self) -> bool:
        return True


class WelcomeTests(unittest.TestCase):
    def test_rendering_stays_compact_and_within_requested_widths(self) -> None:
        for width in WIDTHS:
            with self.subTest(width=width):
                plain = render_welcome("9.9.9", color=False, width=width)
                colored = render_welcome("9.9.9", color=True, width=width)
                self.assertEqual(ANSI.sub("", colored), plain)
                self.assertTrue(plain.isascii())
                self.assertLessEqual(max(map(len, plain.splitlines())), width)
                for command in (
                    "worksthere scan .",
                    "worksthere plan .",
                    "worksthere doctor",
                    "worksthere --help",
                ):
                    self.assertIn(command, _normalized(plain))
                if width >= 80:
                    self.assertLessEqual(len(plain.splitlines()), 18)

    def test_first_action_and_message_appear_before_secondary_actions(self) -> None:
        rendered = render_welcome("0.1.0", color=False, width=80)
        self.assertLess(
            rendered.index("Python build reproducibility"), rendered.index("GET STARTED")
        )
        self.assertLess(rendered.index("worksthere scan ."), rendered.index("worksthere plan ."))
        self.assertLess(rendered.index("GET STARTED"), rendered.index("HOW IT WORKS"))
        self.assertTrue(rendered.rstrip().endswith("Tip: start with worksthere scan ."))
        self.assertNotIn("WORKFLOW REFERENCE", rendered)

    def test_color_is_stream_aware_and_no_color_wins(self) -> None:
        tty = _TTYBuffer()
        with patch.dict("os.environ", {"TERM": "xterm-256color"}, clear=True):
            self.assertTrue(color_enabled(tty))
            self.assertIn("\x1b[", render_welcome("0.1.0", stream=tty))
            redirected = io.StringIO()
            self.assertFalse(color_enabled(redirected))
            self.assertNotIn("\x1b[", render_welcome("0.1.0", stream=redirected))
            for environment in ({"NO_COLOR": "1"}, {"NO_COLOR": ""}, {"TERM": "dumb"}):
                with self.subTest(environment=environment), patch.dict("os.environ", environment):
                    self.assertFalse(color_enabled(tty))
                    plain = render_welcome("0.1.0", stream=tty)
                    self.assertNotIn("\x1b[", plain)
                    self.assertTrue(plain.isascii())

        self.assertNotIn("\x1b[", render_welcome("0.1.0", color=False, width=120))

    def test_stream_width_and_explicit_override_are_deterministic(self) -> None:
        tty = _TTYBuffer(columns=40)
        self.assertEqual(
            render_welcome("0.1.0", color=False, stream=tty),
            render_welcome("0.1.0", color=False, width=40),
        )
        self.assertEqual(
            render_welcome("0.1.0", color=False, stream=tty, width=120),
            render_welcome("0.1.0", color=False, width=120),
        )


if __name__ == "__main__":
    unittest.main()
