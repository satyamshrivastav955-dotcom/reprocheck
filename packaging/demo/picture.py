"""Turn a recording into an animated SVG: ``python packaging/demo/picture.py CAST SVG``.

The picture shows what the terminal showed, with one change: waiting is shortened, because
nobody wants to watch a download.  ``--text`` also prints the last screen as text.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

CELL, LINE, EDGE, BAR = 8.4, 19.0, 18.0, 34.0
# Longer than this, nothing new but a counter appears.
LONGEST_WAIT = 0.9
# An answer stays long enough to read it.
READING = 6.0
PROMPT = "\x1b[1;32m$\x1b[0m "
COLORS = {
    "31": "#ff7b72",
    "32": "#56d364",
    "33": "#e3b341",
    "36": "#79c0ff",
    "": "#e6edf3",
}
BACK, QUIET = "#0d1117", "#8b949e"
Style = tuple[str, bool, bool, bool]
PLAIN: Style = ("", False, False, False)
CODE = re.compile(r"\x1b\[([\d;?]*)([A-Za-z])|(\r)|(\n)|([^\x1b\r\n]+)|\x1b.")


@dataclass
class Terminal:
    """As much of a terminal as the command uses."""

    width: int
    height: int
    rows: list[list[tuple[str, Style]]] = field(default_factory=lambda: [[]])
    row: int = 0
    column: int = 0
    style: Style = PLAIN

    def feed(self, text: str) -> None:
        for match in CODE.finditer(text):
            if match[2]:
                self._control(match[1], match[2])
            elif match[3]:
                self.column = 0
            elif match[4]:
                self.row += 1
                while len(self.rows) <= self.row:
                    self.rows.append([])
            elif match[5]:
                self._letters(match[5])

    def _letters(self, text: str) -> None:
        line = self.rows[self.row]
        for letter in text:
            while len(line) <= self.column:
                line.append((" ", PLAIN))
            line[self.column] = (letter, self.style)
            self.column += 1

    def _control(self, numbers: str, letter: str) -> None:
        if letter == "K":
            self.rows[self.row] = [] if numbers == "2" else self.rows[self.row][: self.column]
        elif letter == "A":
            self.row = max(0, self.row - int(numbers or 1))
        elif letter == "m":
            color, bold, quiet, swapped = self.style
            for number in numbers.split(";"):
                if number in {"", "0"}:
                    color, bold, quiet, swapped = PLAIN
                elif number == "1":
                    bold = True
                elif number == "2":
                    quiet = True
                elif number == "7":
                    swapped = True
                elif number in COLORS:
                    color = number
            self.style = (color, bold, quiet, swapped)

    def screen(self) -> tuple[tuple[tuple[str, Style], ...], ...]:
        """The lines that are visible, from the first or scrolled up."""

        used = len(self.rows)
        while used and not any(letter.strip() for letter, _ in self.rows[used - 1]):
            used -= 1
        first = max(0, max(used, self.row + 1) - self.height)
        return tuple(tuple(line) for line in self.rows[first : first + self.height])


def frames(path: Path) -> tuple[int, int, list[tuple[float, tuple]]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = json.loads(lines[0])
    terminal = Terminal(head["width"], head["height"])
    shown: list[tuple[float, tuple]] = []
    now = before = 0.0
    waited = 0.0
    for line in lines[1:]:
        moment, _, text = json.loads(line)
        step, before = moment - before, moment
        height = len(terminal.screen())
        terminal.feed(text)
        screen = terminal.screen()
        # A counter that runs is no news; a new line is.
        waited = 0.0 if len(screen) != height or step < 0.07 else waited + step
        if waited > LONGEST_WAIT:
            step = 0.0
        now += READING if text == PROMPT and shown else min(step, 1.6)
        if shown and (screen == shown[-1][1] or now - shown[-1][0] < 0.04):
            shown[-1] = (shown[-1][0], screen)
        else:
            shown.append((now, screen))
    return head["width"], head["height"], shown


def draw_line(line: tuple[tuple[str, Style], ...]) -> str:
    """One row of text, in runs of the same style."""

    runs: list[tuple[int, str, Style]] = []
    for column, (letter, style) in enumerate(line):
        if runs and runs[-1][2] == style:
            runs[-1] = (runs[-1][0], runs[-1][1] + letter, style)
        else:
            runs.append((column, letter, style))
    drawn = []
    for column, text, (color, bold, quiet, swapped) in runs:
        if not text.strip() and not swapped:
            continue
        x, width = column * CELL, len(text) * CELL
        fill = COLORS[color] if color or not quiet else QUIET
        if swapped:
            drawn.append(
                f'<rect x="{x:.1f}" y="-14" width="{width:.1f}" height="19" fill="{fill}"/>'
            )
            fill = BACK
        weight = ' font-weight="700"' if bold else ""
        place = f'x="{x:.1f}" textLength="{width:.1f}"'
        drawn.append(f'<text {place} fill="{fill}"{weight}>{escape(text)}</text>')
    return "".join(drawn)


def picture(path: Path) -> str:
    columns, _, shown = frames(path)
    rows = max(len(screen) for _, screen in shown)
    end = shown[-1][0] + 5.0
    names: dict[str, str] = {}
    strips = []
    height = rows * LINE + 8
    for number, (_, screen) in enumerate(shown):
        uses = []
        for row, line in enumerate(screen):
            drawn = draw_line(line)
            if drawn:
                name = names.setdefault(drawn, f"l{len(names)}")
                uses.append(f'<use href="#{name}" y="{row * LINE + 15:.0f}"/>')
        strips.append(f'<g transform="translate(0 {number * height:.0f})">{"".join(uses)}</g>')
    steps = "".join(
        f"{moment / end * 100:.3f}%{{transform:translateY({-number * height:.0f}px)}}"
        for number, (moment, _) in enumerate(shown)
    )
    last = f"translateY({-(len(shown) - 1) * height:.0f}px)"
    wide, tall = columns * CELL + 2 * EDGE, height + BAR + EDGE
    lines = "".join(f'<g id="{name}">{drawn}</g>' for drawn, name in names.items())
    dots = "".join(
        f'<circle cx="{20 + 20 * number}" cy="18" r="6" fill="{color}"/>'
        for number, color in enumerate(("#ff5f57", "#febc2e", "#28c840"))
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide:.0f} {tall:.0f}" '
        f'width="{wide:.0f}" height="{tall:.0f}" role="img" aria-label="worksthere finds a file '
        'that was never committed and a package that nobody declared, and repairs both">'
        "<style>text{font:14px ui-monospace,SFMono-Regular,Menlo,Consolas,'DejaVu Sans Mono',"
        "monospace;white-space:pre}"
        f".s{{animation:s {end:.2f}s step-end infinite}}@keyframes s{{{steps}"
        f"100%{{transform:{last}}}}}"
        f"@media(prefers-reduced-motion:reduce){{.s{{animation:none;transform:{last}}}}}</style>"
        f"<defs>{lines}</defs>"
        f'<rect width="100%" height="100%" rx="10" fill="{BACK}"/>{dots}'
        f'<svg x="{EDGE}" y="{BAR}" width="{columns * CELL:.0f}" height="{height:.0f}">'
        f'<g class="s">{"".join(strips)}</g></svg></svg>\n'
    )


def main() -> int:
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    drawing = picture(source)
    target.write_text(drawing, encoding="utf-8", newline="\n")
    print(f"{target}: {len(drawing) // 1024} KB")
    if "--text" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        for line in frames(source)[2][-1][1]:
            print("".join(letter for letter, _ in line).rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
