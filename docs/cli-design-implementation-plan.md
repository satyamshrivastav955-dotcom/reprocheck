# ReproCheck CLI: first-run experience, design and implementation plan

**Status:** revised plan, awaiting review. Nothing is implemented. **Revision 3** records the approved decisions (section 0) and the corrections made at the second review (section 0.1).
**Prepared:** 2026-10-26 against `main` @ `e473eec` with a dirty working tree (72 `git status --short` entries when this task began).
**Reference:** an attached terminal screenshot (white-and-cyan block wordmark, one-line description, `GET STARTED` and `HOW IT WORKS` sections, dashed separators, a closing tip). It informs hierarchy and tone; the real design is ASCII-only, one accent, no boxes.

**This file replaces an earlier plan of the same name.** That plan covered result screens, plan previews, receipts and the output grammar, and it has been implemented; it is kept verbatim as Appendix A. This document covers only what `reprocheck` prints when run with no subcommand.

Every screen in section 3 is the **exact expected output**: a complete literal block (no block refers to another), produced by a throwaway script that also measured every width in 3.4. The implementation must reproduce these blocks byte for byte; they become the golden text files. Commands and flags were checked against the real argument parser (section 1.6).

---

## 0. Approved decisions

1. **Bare command.** `reprocheck` prints the welcome screen and exits 0, always. `reprocheck shell` is the only way to open the interactive shell. The welcome screen works with no optional dependency installed.
2. **Preserved behaviour.** `--help`, `--version`, every explicit subcommand, all `--format json` output and all non-interactive behaviour are unchanged (verified in 1.6).
3. **Identity.** Default foreground plus one cyan accent only; ASCII-only wordmark with a compact text fallback; three-step workflow, starter commands, introduction and final tip kept; no boxes, gradients or extra colours.
4. **Wordmark gating.** The large wordmark appears only when the terminal size is **positively known** to be large enough. If the size cannot be determined reliably, the compact layout is used. (This is stricter than today's `terminal_width()`, which silently falls back to 80x24; see 1.5.)
5. **Scope.** Smallest valuable slice: fix bare-command behaviour, redesign welcome copy and layout using the existing renderer. No result-screen redesign, no engine refactor. **A dedicated wordmark module is not justified by the audit** (1.7): the glyph data is about 20 lines and lives as a private constant in `welcome.py`.
6. **Hygiene.** Preserve the working tree; no commits or pushes.

### 0.1 Corrections made at the second review

1. **No placeholders.** Section 3 contains three complete literal screens (wordmark 80, standard 80, narrow 40). Each is self-contained and is the source of exactly one golden file.
2. **Text and styling are tested separately** (sections 8.1 and 8.2): exact plain-text goldens never contain escape codes; ANSI tests check only which sequences appear (cyan and reset) and that removing them leaves the golden text; a separate matrix proves `NO_COLOR`, `TERM=dumb`, `--plain` and redirected output contain no ANSI.
3. **Width fix.** The earlier draft's value sentence and step lines were up to 78 characters long, so a terminal of exactly 70 columns would have overflowed even though 70 was the standard-layout breakpoint. The copy is now wrapped deliberately (the value sentence is two lines) and the step lines are shortened, so **no line is longer than 69 characters** in either wide layout; the 70-column breakpoint is kept. Every width was recomputed (3.4).
4. **Unchanged decisions:** bare `reprocheck` prints the welcome and exits 0; `reprocheck shell` opens the shell; no new dependencies; no source changes beyond `main()`, `welcome.py`, `known_terminal_size()` and `rule()` in `style.py`, the shell banner caller, and the tests and docs listed.

---

## 1. Current-state audit

### 1.1 What happens today when you run `reprocheck`

Traced from `src/reprocheck/cli.py:main()` (the block at line 950, `if arguments.command is None or arguments.command == "shell"`):

| Situation | What happens | Evidence |
|---|---|---|
| stdin and stdout are TTYs, `TERM` is not `dumb`, no `--no-interactive` | `launch_session()` opens the optional prompt immediately; the first thing a user sees is `render_workspace_banner()` above a prompt. | `cli.py:950-965`; `terminal/session.py:313-317` |
| Same, but `prompt_toolkit` is not installed (`dependencies = []`; it comes with `reprocheck[terminal]`) | prints `Interactive workspace needs the terminal extra…` to stderr and **returns 2**: a first-time user on the base install gets an error. | `terminal/session.py:296-303`; read from code, not run in a real TTY (the tool environment has none) |
| Not a TTY, `TERM=dumb`, or `--no-interactive` | `render_welcome()` to stdout, exit 0 (verified by running it). | `welcome.py` |
| `reprocheck shell` without a TTY | error to stderr, exit 2 | `cli.py:966-971` |

### 1.2 The current welcome (80 columns)

```text
reprocheck 0.1.0

Passing tests does not prove reproducibility.
Run independently. Compare outputs. Inspect the evidence.

Start:      reprocheck scan .   (read-only; runs no project code)
Plan:       reprocheck plan .   (preview an experiment; runs nothing)
Workspace:  reprocheck shell    (optional interactive prompt)
Help:       reprocheck --help
```

The TTY path shows the same text plus `Backend:` and `Prompt:` rows (`render_workspace_banner`).

### 1.3 Gaps relative to the reference

No identity beyond the version; the first lines are a slogan, not a description of what the tool is; `doctor` is missing; the workflow is implicit; safety statements are parentheticals; the first-run screen can fail (1.1 row 2) and, when it works, is immediately replaced by a prompt; two code paths (`render_welcome`, `render_workspace_banner`) share one text.

### 1.4 Reusable code

`terminal/style.py`: `paint()` (accent and bold only), `color_enabled()` (honours `NO_COLOR` set or empty, `TERM=dumb`, `isatty`), `terminal_width()`, `wrap()`, `safe_text()`. `welcome.py` already accepts `stream`, `width`, `color`, `subject`, `extra`. `tests/unit/test_welcome.py` already has a TTY test double and covers widths 20 to 200.

### 1.5 Reliable terminal size: what the audit found

`terminal_width()` calls `shutil.get_terminal_size(fallback=(80, 24))`. Verified by running it with stdout not a terminal: `os.get_terminal_size(fd)` raises `OSError`, while `shutil.get_terminal_size()` silently returns `columns=80, lines=24`. So today "unknown" and "80x24" are indistinguishable, which is exactly what decision 4 forbids for the wordmark. The plan therefore adds a separate helper that returns `None` when the size is not positively known (section 6.2). `terminal_width()` stays as is for every other screen.

### 1.6 Parser and option-combination check (run against the real CLI)

| Invocation | Result today | After this change |
|---|---|---|
| `reprocheck` (any stream) | welcome if not TTY; session if TTY | welcome, exit 0, always |
| `reprocheck --plain` / `--color always` / `--verbose` / `--no-interactive` | welcome, exit 0 (not TTY) | same; `--no-interactive` becomes a no-op for the bare command; `--plain` forces the compact layout; `--color always` still tints but never forces the wordmark; `--verbose` has no effect |
| `reprocheck --format json` | usage error, exit 2 (`--format` is not a root option; argparse reports "invalid choice: 'json'") | unchanged: the welcome cannot reach JSON output |
| `reprocheck shell [PATH]` | session on a TTY; error exit 2 otherwise | unchanged (explicit request keeps its strict behaviour) |
| `reprocheck shell` on a TTY without `prompt_toolkit` | stderr hint, exit 2 | unchanged; this is an explicit request for an optional feature |
| `reprocheck --help`, `-h`, `--version`, `scan . --help`, `plan --help`, `doctor --help` | argparse output, exit 0 | unchanged |
| `reprocheck scan .`, `plan .`, `doctor`, `--help` (the four starter commands) | all valid | unchanged |
| `reprocheck` with `prompt_toolkit` and `rich` made unimportable | welcome printed, exit 0 (verified with both modules set to `None` in `sys.modules`) | same |

`doctor` accepts only `--format` (so `doctor` alone is correct as a starter command); `plan` accepts a positional `PATH`, `--mode`, `--artifact`, `--profile`, `--backend`, `--format`, `--output`; `--receipt FILE` exists on `verify` and `experiment`.

### 1.7 Is a dedicated wordmark module worthwhile? No.

Seven glyphs (`R E P O C H K`) at 5 rows by 4 columns is about 20 lines of data plus a 6-line renderer. `welcome.py` is about 55 lines today and would stay under 130. A separate `terminal/wordmark.py` would add an import edge and a file for no reuse. Revisit only if a second consumer appears (for example a banner in docs generation).

---

## 2. Design specification

### 2.1 Palette

Terminal foreground and background plus **one accent, basic cyan (SGR 36)**. No bold, no faint, no other codes. The reference's two-tone wordmark maps to `REPRO` in the default foreground and `CHECK` in the accent. Accent roles on this screen: the `CHECK` half of the wordmark, the two section headings, the four command names, and the command in the final tip. It never encodes state. Without colour the screen loses only the tint.

### 2.2 Wordmark

A 5-row pixel font of `#` and spaces, ASCII only, 49 columns wide, generated from seven glyph definitions (see the expected output in 3.1). It is shown only when **all** of these hold:

1. the layout is `standard` (width at least 70, see 2.5);
2. stdout is a TTY;
3. the size is **positively known** (section 6.2) and is at least 70 columns by 26 rows (23 screen lines + the typed command + the next prompt = 25, one row spare);
4. `TERM` is not `dumb` and `--plain` is not set.

Anything else (redirected output, CI, unknown size, short window, `--plain`) gets the compact text identity. `NO_COLOR` on a real TTY keeps the wordmark: it is plain `#` characters.

### 2.3 Hierarchy and spacing

Wordmark (or two-line text identity); tagline; one value sentence; rule; `GET STARTED`; rule; `HOW IT WORKS`; rule; one tip. Two-space margin on the standard layout, no line longer than 69 characters, one aligned command column, descriptions in the default foreground. Rules are `-` characters, 60 wide at most and never wider than the terminal minus 4. No boxes, no centring, no repeated blank lines.

### 2.4 Copy (each claim checked against the code)

| Element | Text | Verified against |
|---|---|---|
| Tagline | `Python build reproducibility. Build twice. Compare. Explain.` | product positioning (blueprint §1) |
| Value (two deliberate lines) | `Do two independent builds make the same artifacts?` / `If not, see what changed.` | `experiment` runs two independent workspaces; `diff` explains changes |
| `scan .` | `inspect the project; runs none of its code` | scan never executes target code (`application/scan.py`, `discovery.py`) |
| `plan .` | `review an experiment before anything runs` | `plan` renders the frozen plan, exit 0, no execution |
| `doctor` | `check which tools are installed` | `doctor` reports `uv`, `python`, `npm`, `docker`, `diffoscope`, `reprotest` |
| `--help` | `all commands and options` | argparse |
| Step 1 | `Inspect  scan reads files only` | as above |
| Step 2 | `Approve  plan shows exact commands; runs only after approval` | `verify`/`experiment` execute only with `--approve`, `--approve-plan DIGEST` or the interactive `[y/N]` (`cli.py`, `terminal/session.py:_ask_approval`) |
| Step 3 | `Compare  compares artifacts; --receipt FILE saves the evidence` | a receipt is written only when `--receipt FILE` is given on `experiment`/`verify`; the copy names the flag instead of promising automatic saving |
| Tip | `Tip: start with reprocheck scan .` | one action only |

The copy never claims "reproducible", "secure" or "trusted", and does not mention Node (experimental, outside the first-run story). `shell` is deliberately not on the welcome screen: it is an optional feature and is listed by `--help`.

### 2.5 Responsive behaviour

| Condition | Layout |
|---|---|
| width at least 70, size known and at least 70x26, TTY, not dumb, not `--plain` | **wordmark** (23 lines) |
| width at least 70 otherwise | **standard** text (18 lines) |
| width below 70 | **narrow** (21 lines at 40 columns): description under each command, three steps on one line |
| 20 to 39 columns | narrow layout, lines wrapped by the existing `wrap()`; never wider than the terminal |
| 120 columns and wider | identical to 70 and 80 (no width-dependent wrapping above 70); extra width unused; output is left-aligned |

### 2.6 Interaction with flags

`--help`, `--version` and subcommands never print the welcome. `--format` does not exist at the root, so JSON cannot be affected. `--plain` prints the standard layout unstyled. `--color always` is honoured (cyan) unless `NO_COLOR` is set. `--no-interactive` is accepted and does nothing for the bare command.

---

## 3. Exact expected output

These blocks are the specification. The implementation's golden files must equal them exactly. (`$ reprocheck` lines are not part of the output.)

### 3.1 Wordmark layout (TTY, size positively known, at least 70 x 26; identical for every width from 70 up)

`REPRO` default foreground; `CHECK`, section headings, command names and the tip command are cyan. Shown uncoloured. 23 lines, longest 69 characters.

```text
  ###  #### ###  ###   ##   ### #  # ####  ### #  #
  #  # #    #  # #  # #  # #    #  # #    #    # #
  ###  ###  ###  ###  #  # #    #### ###  #    ##
  # #  #    #    # #  #  # #    #  # #    #    # #
  #  # #### #    #  #  ##   ### #  # ####  ### #  #

  Python build reproducibility. Build twice. Compare. Explain.

  Do two independent builds make the same artifacts?
  If not, see what changed.
  ------------------------------------------------------------
  GET STARTED
    reprocheck scan .   inspect the project; runs none of its code
    reprocheck plan .   review an experiment before anything runs
    reprocheck doctor   check which tools are installed
    reprocheck --help   all commands and options
  ------------------------------------------------------------
  HOW IT WORKS
    1  Inspect  scan reads files only
    2  Approve  plan shows exact commands; runs only after approval
    3  Compare  compares artifacts; --receipt FILE saves the evidence
  ------------------------------------------------------------
  Tip: start with reprocheck scan .
```

### 3.2 Standard layout (80 columns; identical for every width from 70 up)

18 lines, longest 69 characters. Complete and self-contained. Identical text for `--plain`, `NO_COLOR` without a known size, a pipe, a file, `TERM=dumb` and CI.

```text
reprocheck 0.1.0  Python build reproducibility
Build twice. Compare. Explain.

  Do two independent builds make the same artifacts?
  If not, see what changed.
  ------------------------------------------------------------
  GET STARTED
    reprocheck scan .   inspect the project; runs none of its code
    reprocheck plan .   review an experiment before anything runs
    reprocheck doctor   check which tools are installed
    reprocheck --help   all commands and options
  ------------------------------------------------------------
  HOW IT WORKS
    1  Inspect  scan reads files only
    2  Approve  plan shows exact commands; runs only after approval
    3  Compare  compares artifacts; --receipt FILE saves the evidence
  ------------------------------------------------------------
  Tip: start with reprocheck scan .
```

### 3.3 Narrow layout (40 columns; identical for every width from 36 to 69)

21 lines, longest 35 characters. Section headings and the tip command are cyan in colour mode.

```text
reprocheck 0.1.0
Python build reproducibility.
Build twice. Compare. Explain.

GET STARTED
  reprocheck scan .
    read-only; runs no project code
  reprocheck plan .
    review before anything runs
  reprocheck doctor
    check installed tools
  reprocheck --help
    all commands and options

HOW IT WORKS
  1 Inspect  2 Approve  3 Compare
  Nothing runs until you approve
  a plan.

Tip: start with
  reprocheck scan .
```

### 3.4 Width verification

Measured by generating each layout at each width with the wrapping rules of section 2 (value sentence pre-wrapped, rule `min(60, width - 4)`, narrow lines wrapped with a 2-space hang). `fits` means no line is longer than the terminal width.

| Width | Layout (size unknown / known 26 rows) | Lines | Longest line | fits |
|---:|---|---:|---:|---|
| 20 | narrow / narrow | 31 | 20 | yes |
| 30 | narrow / narrow | 25 | 30 | yes |
| 40 | narrow / narrow | 21 | 35 | yes |
| 56 | narrow / narrow | 21 | 35 | yes |
| 69 | narrow / narrow | 21 | 35 | yes |
| 70 | standard / wordmark | 18 / 23 | 69 / 69 | yes |
| 77 | standard / wordmark | 18 / 23 | 69 / 69 | yes |
| 80 | standard / wordmark | 18 / 23 | 69 / 69 | yes |
| 120 | standard / wordmark | 18 / 23 | 69 / 69 | yes |
| 200 | standard / wordmark | 18 / 23 | 69 / 69 | yes |

The text at 70, 77, 80, 120 and 200 is identical per layout, and the narrow text is identical from 36 to 69 columns, so three golden files cover the matrix. Widths 20 to 35 wrap through the existing `wrap()` and are covered by the line-length property test, not by a golden.

---

## 4. Before and after

| Today | After | Why |
|---|---|---|
| TTY: opens a prompt; base install: error, exit 2 | always prints the welcome, exit 0; `shell` opens the prompt | the first-run screen must never fail and must stay readable and copyable |
| 8-line slogan screen | identity, description, 4 starters, 3 steps, tip | answers what, why, what first, what next, what is safe |
| `doctor` absent | third starter | correct first step on a new machine |
| No wordmark | generated ASCII wordmark when size is positively known | recognisable identity without costing CI logs, narrow terminals or unknown-size terminals anything |
| Two copies of the copy (`render_welcome`, banner) | one renderer; the shell banner reuses it without the wordmark | consistency |

---

## 5. Existing tests that must change

Found by reading the suite; each is updated deliberately, not loosened.

| Test | Why it changes |
|---|---|
| `tests/unit/test_cli.py::CliTests::test_bare_invocation_shows_branded_welcome` | asserts `Start:`, the old slogan sentence and `reprocheck shell`; new copy has none of these. Keep: exit 0, empty stderr, no usage text, no ANSI, `reprocheck scan .`, `plan .`, `doctor`, `--help`. |
| `tests/unit/test_cli.py::CliTests::test_welcome_adapts_between_wide_and_narrow_terminals` | asserts a `Start:` row and at most 12 lines at 80 columns. Replace with layout assertions (18 lines standard, line-length property). |
| `tests/unit/test_welcome.py::test_rendering_stays_compact_and_within_requested_widths` | requires `reprocheck shell`, at most 12 lines at 80+. Update the command list and the line limit (18 lines standard). Keep the ASCII and width properties. |
| `tests/unit/test_welcome.py::test_first_action_and_message_appear_before_secondary_actions` | orders `Passing tests` < `Start:` < `Plan:`. Replace with: tagline before `GET STARTED`; `scan .` before `plan .`; exactly one `reprocheck scan .` in the starters. |
| `tests/unit/test_welcome.py::test_color_is_stream_aware_and_no_color_wins`, `test_stream_width_and_explicit_override_are_deterministic` | keep; adjust only if they depend on removed strings. They also gain the unknown-size and TTY-known cases. |
| `tests/unit/test_terminal_workflow.py::test_shell_and_bare_commands_respect_headless_and_tty` | currently asserts `main([])` on a TTY launches the session. Change: bare `main([])` on a TTY prints the welcome and does **not** call `launch_session`; `main(["shell", ...])` on a TTY still does. |
| `tests/unit/test_cli.py::CliTests::test_no_color_disables_welcome_ansi_for_a_tty` | stays valid. |
| `tests/unit/test_cli.py::CliTests::test_help_and_version_do_not_include_welcome` | stays; it protects the help/version path. |
| Tests that call `launch_session` and assert scan output (`test_shell_commands_run_through_prompt_and_expand_findings`, `test_real_prompt_composer_accepts_commands_and_exits`) | unaffected except that the banner text changes; they assert `SCAN  `, `Tab completes`, not banner copy. |

New tests: section 8.

---

## 6. Implementation map

### 6.1 Files

| File | Change |
|---|---|
| `src/reprocheck/cli.py` `main()` | in the `command is None or command == "shell"` block: for `shell`, keep today's TTY/`--no-interactive` logic; for the bare command, skip it and write the welcome (passing `stream=sys.stdout`, `plain`, `color`). Remove the bare-command call to `launch_session`. No other subcommand path changes. |
| `src/reprocheck/welcome.py` | New copy; `STARTERS` and `STEPS` as data; `layout_for(width, size, tty, dumb, plain)` pure function returning `"wordmark"`, `"standard"` or `"narrow"`; private `_GLYPHS` and `_wordmark()`; `render_welcome(...)` gains `plain`, and explicit `size` and `tty` overrides so tests never read the environment. `color_enabled()` export kept. |
| `src/reprocheck/terminal/style.py` | add `known_terminal_size(stream) -> tuple[int, int] | None`: honours test attributes `columns`/`rows`; otherwise, if `stream.isatty()`, `os.get_terminal_size(stream.fileno())`, and `None` on `OSError`, `ValueError`, `AttributeError` or `io.UnsupportedOperation`. Add `rule(width)`. `terminal_width()` unchanged. |
| `src/reprocheck/terminal/session.py` | `render_workspace_banner()` keeps calling `render_welcome(..., extra=...)` with `plain=True`-style compact layout (no wordmark) so the prompt keeps its screen. In `launch_session()`, the missing-`prompt_toolkit` message stays (explicit `shell` request). |
| tests | section 5 and section 8 |
| docs (last step) | refresh the welcome example in `docs/command-reference.md` and `docs/terminal-guide.md` from the golden |

No new dependency; nothing under `verification/`, `receipts/`, `schemas/`, `application/` changes.

### 6.2 `layout_for` and size handling (the rule behind decision 4)

```python
def layout_for(*, width: int, size: tuple[int, int] | None, tty: bool,
               dumb: bool, plain: bool) -> str:
    if width < 70:
        return "narrow"
    if tty and not dumb and not plain and size is not None:
        columns, rows = size
        if columns >= 70 and rows >= 26:
            return "wordmark"
    return "standard"
```

`size` is `known_terminal_size(stream)` and is `None` for pipes, files, CI, a console host that cannot report a size, or any exception. `width` for the narrow/standard decision comes from `terminal_width(stream)` as today (its 80-column fallback is acceptable for choosing between the two text layouts, because both are safe at 70 and wider; it is never used to enable the wordmark).

---

## 7. Implementation phases

| Phase | Change | Risk |
|---|---|---|
| 1 (first slice, part A) | Bare `reprocheck` always prints the existing welcome and exits 0; `shell` unchanged. Update the pinned test. | very low |
| 2 (first slice, part B) | New copy and the standard and narrow layouts in `welcome.py`; update the tests in section 5; add the golden tests for 3.2 and 3.3. | low |
| 3 | Wordmark in `welcome.py`, `known_terminal_size()`, `layout_for()`, accent roles; golden for 3.1. | low |
| 4 | Shell banner reuse; docs refresh. | low |

Parts A and B together are the smallest valuable change: they remove the first-run failure and deliver the new content hierarchy. Phase 3 is separable; if review prefers a smaller diff, it can follow in its own change.

---

## 8. Testing strategy

Text and styling are tested **separately**. Text tests never contain escape codes; styling tests never compare whole screens.

### 8.1 Exact plain-text golden tests (no ANSI anywhere)

Rendered with `color=False` and an explicit width, size and TTY flag, so no environment is read.

| Test | Asserts |
|---|---|
| `test_welcome_wordmark_golden` | `render_welcome(v, color=False, width=80, size=(80, 26), tty=True)` equals `tests/unit/golden/welcome_wordmark.txt` (a copy of 3.1) exactly; same result at widths 70 and 120 |
| `test_welcome_standard_golden` | width 80 with `size=None` equals `golden/welcome_standard.txt` (a copy of 3.2); same at 70, 77, 120 and 200; also equal when `tty=False`, `dumb=True`, `plain=True`, or the size is known but under 70x26 |
| `test_welcome_narrow_golden` | width 40 equals `golden/welcome_narrow.txt` (a copy of 3.3); same at 36, 56 and 69 |
| `test_welcome_line_lengths` | for widths 20, 30, 40, 56, 69, 70, 77, 80, 120 and 200 and every layout reachable at that width: no line is longer than the width; every character is ASCII |
| `test_welcome_line_counts` | wordmark 23, standard 18, narrow 21 lines |
| `test_layout_for_table` | known 80x26 TTY gives wordmark; 80x25 standard; 70x26 wordmark; width 69 narrow; `size=None` standard; non-TTY standard; dumb standard; plain standard; 120x50 wordmark |
| `test_known_terminal_size` | a stream whose `fileno()` raises `OSError` or `io.UnsupportedOperation`, or that has no `fileno`, gives `None`; `COLUMNS` and `LINES` in the environment do not turn an unknown size into a known one; stream attributes `columns` and `rows` are honoured |

### 8.2 ANSI styling tests (no full-screen comparisons)

| Test | Asserts |
|---|---|
| `test_only_cyan_and_reset_sequences` | with `color=True`, for each layout, every escape sequence found by the pattern `ESC [ digits/semicolons m` is `ESC[36m` or `ESC[0m`; there is no bold and no other colour code |
| `test_styling_does_not_change_text` | removing those sequences from the coloured output equals the exact golden text of the same layout |
| `test_cyan_roles` | the cyan spans are exactly: the `CHECK` half of the wordmark (wordmark layout), the `GET STARTED` and `HOW IT WORKS` headings, the four command names, and the command in the tip |
| `test_no_ansi_matrix` | run `main([])` and `render_welcome` under: `NO_COLOR=1`; `NO_COLOR=` (empty); `TERM=dumb`; `--plain`; `--plain --color always`; redirected stdout (a `StringIO`) with no flag; `NO_COLOR=1 --color always`; `TERM=dumb --color always`. In every case the output contains no `ESC` byte |
| `test_color_always_on_a_pipe_is_cyan_only` | `--color always` on a `StringIO` produces cyan and reset only, and never the wordmark |
| `test_no_color_keeps_wordmark_on_a_known_tty` | `NO_COLOR=1` with a known 80x26 TTY still renders the wordmark text, with no escapes |

### 8.3 Behaviour, routing and compatibility

| Area | Test |
|---|---|
| Bare invocation | TTY on both streams with `prompt_toolkit` present: welcome, exit 0, `launch_session` **not** called; the same with `prompt_toolkit` and `rich` set to `None` in `sys.modules`; a stdin that raises on read is never read; stderr empty |
| `shell` | on a TTY still calls `launch_session`; without a TTY still exits 2 with its message; without `prompt_toolkit` still exits 2 with the hint |
| Commands | the starter commands are accepted by the real `_argument_parser()` (`scan .`, `plan .`, `doctor`; `--help` through the parser's exit) and `--receipt` is an option of `experiment`, so the screen cannot advertise a command that does not exist |
| Safety copy | the strings `runs none of its code` and `runs only after approval` are present (existing scan and approval tests cover the behaviours; they are named in 2.4) |
| Unchanged paths | the outputs of `--help`, `--version`, `scan --help`, `plan --help` and `doctor --help` equal captures taken **before** the change; `scan --format json` is valid JSON with no ESC bytes; `reprocheck --format json` is still a usage error with exit 2 |
| Encoding | stdout encoded as cp1252 and as ascii raises no `UnicodeEncodeError` |
| Windows | the existing CI matrix (ubuntu-latest, windows-latest) runs all of the above; a manual check in Windows Terminal and PowerShell 5.1 is listed as an unverified step |

---

## 9. Acceptance criteria

1. `reprocheck` exits 0, writes only to stdout, leaves stderr empty and never reads stdin, in every environment: TTY with and without the `terminal` extra, pipe, redirect, `TERM=dumb`, `NO_COLOR`, CI.
2. `reprocheck shell` is the only way to open the interactive shell; its behaviour and exit codes are unchanged.
3. The welcome path needs no optional package (verified with `prompt_toolkit` and `rich` made unimportable).
4. **Plain-text goldens:** the uncoloured output equals the complete literal blocks in 3.1, 3.2 and 3.3 exactly (23, 18 and 21 lines). The goldens contain no escape codes and are compared without any styling.
5. **Styling:** with colour on, the only escape sequences are `ESC[36m` and `ESC[0m`; removing them yields exactly the golden text; cyan appears only in the roles listed in 8.2.
6. **No ANSI:** the output contains no `ESC` byte under `NO_COLOR` (set or empty), `TERM=dumb`, `--plain` (including with `--color always`) and redirected output without `--color always`.
7. **Widths:** no line is longer than the terminal width at 20, 30, 40, 56, 69, 70, 77, 80, 120 or 200 columns, in every layout reachable at that width; the longest line of the wide layouts is 69 characters, so a 70-column terminal never wraps or overflows. All output is ASCII.
8. **Wordmark gating:** the wordmark appears only when stdout is a TTY, the size is positively known and at least 70 columns by 26 rows, `TERM` is not `dumb` and `--plain` is not set; with an unknown size it never appears.
9. Every command on the screen is accepted by the real parser, and every behavioural claim has a covering test.
10. `--help`, `--version`, `--format json` and every other subcommand output are byte-identical to before this change.
11. No new dependency or module. The only source files changed are `cli.py` (`main()`), `welcome.py`, `terminal/style.py` (`known_terminal_size`, `rule`) and, for the banner call, `terminal/session.py`; nothing under `verification/`, `receipts/`, `schemas/` or `application/`.
12. The edits to existing tests are exactly those listed in section 5; the full suite, `ruff check`, `ruff format --check` and `mypy src` pass.

---

## 10. Recommended first implementation slice

Phases 1 and 2, then phase 3 once the first two are reviewed (or together if you prefer a single review):

1. `main()`: bare `reprocheck` prints the welcome and exits 0; `shell` unchanged.
2. `welcome.py`: new copy and the standard and narrow layouts, with the golden tests; update the tests in section 5.
3. (Phase 3) wordmark and `known_terminal_size()`.

---

## 11. Assumptions and what is not verified

- **No real TTY was available**, so the current TTY behaviour (prompt on a TTY; exit 2 without `prompt_toolkit`) comes from reading `cli.py` and `session.py` and from the existing patched-TTY test, not from observation. The proposed behaviour removes that branch, so the new behaviour does not depend on it.
- **Size detection on real consoles** (Windows Terminal, conhost, PowerShell 5.1, macOS Terminal, tmux) was not exercised. The design is safe either way: a wrong "unknown" only costs the wordmark.
- **Rendering** of the wordmark and cyan on light themes and in non-monospace fallbacks was not checked.
- The 26-row threshold is a judgement (23 lines + typed command + next prompt = 25, one row spare), not a measured limit.
- The expected-output blocks come from a script that measured widths and line counts; the implementation must reproduce them through the golden tests.

---

# Appendix A: earlier plan (result screens and output grammar)

The text below is the previous content of this file, unchanged. Its recommendations were implemented in the same working tree; its tests are in `tests/unit/test_rendering_grammar.py`.

---

# ReproCheck CLI design: implementation plan

**Status:** plan only. Nothing in this document is implemented by writing it.
**Prepared:** 2026-10-26 against `main` @ `e473eec` with a dirty working tree.
**Scope:** presentation of existing commands. Execution, approval, evidence capture, receipt schemas and exit codes are out of scope and must not change.

Every example output in §5 is **illustrative**: the data is invented, the layout is proposed. Commands, statuses and fields used there exist today unless listed in Appendix A.

---

## 1. Baseline and method

**Baseline.** Branch `main` @ `e473eec`; `git status --short` listed 70 entries before this document was added (copy kept outside the repository at `/tmp/baseline_status.txt`). The entries are earlier uncommitted product work plus `docs/reprocheck-product-blueprint.md` and `docs/design/`. This task adds exactly one file, this one.

**Read-only commands run:** `reprocheck` with stdin from `/dev/null`, `--help`, `scan .`, `plan .`, `plan examples/reproducibility-drift-python --mode experiment --artifact …`, `diff` and `receipt validate` on `docs/assets/product-drift-receipt.json`, `doctor`, `scan . --verbose`; reads of `terminal/style.py`, `terminal/render.py`, `terminal/session.py`, `welcome.py`, `investigation.py`, `cli.py`, `application/outcomes.py`, `verification/experiment.py`, the existing rendering tests, and `docs/assets/product-drift-output.txt`.

**Not verified:** how the accent colour looks in Windows Terminal/PowerShell or macOS terminals; screen-reader behaviour; live Docker-backed failure, blocked and timeout screens (no experiment was executed — the failure examples below are built from code paths and enum values, not captured output); behaviour of `experiment` when the first run fails beyond reading the run loop.

---

## 2. Current-state audit

### 2.1 Rendering architecture

| Concern | Where it lives today | Notes |
|---|---|---|
| Style primitives | `src/reprocheck/terminal/style.py` (44 lines) | `COLORS` has six entries: `accent 96, muted 90, good 32, warn 33, error 31, strong 1` (line 13). `safe_text` strips ANSI/OSC/C0/C1/bidi controls. `color_enabled` honours `NO_COLOR` (set, even empty) and `TERM=dumb`. `terminal_width` floors at 20; `wrap` floors at 12. These primitives are sound and should be kept. |
| Scan, verify and experiment results | `terminal/render.py:render_summary` (lines 27-183) | One 157-line function handles all three, with outcome labels in a dict and `if/elif` chains. |
| Findings detail | `render.py:render_findings` | Used by the `shell` and expandable findings. |
| Plan preview | `render.py:render_plan` (lines 210-286) | Called from `cli.py` at 378, 396, 1040 and `terminal/session.py` at 204 and 543. |
| Welcome (bare / non-TTY) | `welcome.py:render_welcome` | 11 lines. |
| Welcome (shell) | `terminal/session.py:render_workspace_banner` (65-135) | A second, different welcome with different copy and a `◈` mark; comments refer to the old concept HTML. Crashes with `UnboundLocalError` on a repository with no manifest (earlier audit F-07, reproduced). |
| `diff` output | `investigation.py:render_investigation` (63-97) | Prints raw keys and dumps nested archive differences with `dumps_json`. |
| `--verbose` | `reporting/terminal.py:render_terminal` | Full report with score tables; hundreds of lines. |
| JSON / Markdown | `reporting/json_report.py`, `reporting/markdown.py` | Separate from terminal code; do not touch. |
| Format selection | `cli.py:_render` (326-345) | Picks json, markdown, verbose or summary. |
| Channels | `cli.py` | Plan preview inside `verify`/`experiment` goes to **stderr** (378, 396, 545, 711); the `plan` command writes it to **stdout** (1040). `receipt validate` prints `valid`/`invalid` to stdout and error details to stderr (870-875). |

### 2.2 Tests that exist

- `tests/unit/test_terminal_workflow.py` — `test_json_stays_clean_even_with_color_flags`; `test_terminal_handles_narrow_width_controls_and_no_color` (widths 20/40/80, `safe_text`, `NO_COLOR` set to empty).
- `tests/unit/test_welcome.py` — width bounds, stream-aware colour, `NO_COLOR`, `TERM=dumb`.
- `tests/unit/test_cli.py` — command behaviour and exit codes.

**Gaps (observed):** no test renders each outcome (match, drift, both failed, disagreement, blocked, incomplete, timed out, cancelled, plan-only); none asserts the *set* of escape sequences emitted; none covers 120 columns, a non-UTF-8 stdout, the `diff` or `receipt validate` screens, or wording rules (for example, no cause claimed without evidence).

### 2.3 Observed UX problems

| # | Problem | Evidence | Why it matters |
|---|---|---|---|
| U1 | Six colours, including a green/yellow/red triple | `style.py:13`; used in `render.py` (`"good"`, `"warn"`, `"error"`) and `session.py:126` | Contradicts the one-accent policy; colour carries meaning. |
| U2 | Drift summary repeats itself | `render.py:59-63`: banner `Artifact drift detected`, then two near-identical sentences | Wastes the most valuable lines on the most important screen. |
| U3 | A cause is asserted for every drift | `render.py:117-118`: "Likely cause: wall-clock timestamp or nondeterminism in output." and "Inspect the writer, review a repair, then run a fresh experiment." | Unconditional inference; a "repair" workflow does not exist. Violates "never state an inferred cause as proven". |
| U4 | Non-drift outcomes are raw | `render.py:73-81` prints `run_id: state` and the raw error | No statement of which run failed, no error tail, no next diagnostic command. |
| U5 | `pass_fail_disagreement` and `both_failed` collapse | `application/outcomes.py` maps both to `VERIFIED_FAIL` | The human screen must keep them distinct (the pair status is still in the report summary). |
| U6 | Plan preview never says nothing ran | Captured `plan` output starts `Verification plan / 1 run` | Preview and executed experiment look alike. |
| U7 | argv shown as JSON lists | `render.py:237` uses `json.dumps(list(argv))` | Hard to read and copy; shell-quoted text is better. |
| U8 | Blocking facts shown as trivia | `Image identity unavailable; pull the image and review a new plan.` is a muted line | It prevents approval; it should read as a blocker with a command. |
| U9 | Full 64-hex digest as the approval handle, printed as `Review:` | `cli.py:1049` | Unclear that this is the value for `--approve-plan`. |
| U10 | `Next:` quotes an absolute path | `scan` output: `Next: reprocheck plan "C:\Users\…\reprocheck"` (`render.py:178`) | Noisy, not copyable across machines. |
| U11 | Symbol/ASCII switching inside renderers | `render.py:51-53,145-149`, `session.py:98`: `sys.stdout.encoding` is sniffed even when output goes to stderr | Inconsistent output by stream; extra branches. |
| U12 | Two welcomes with different copy | `welcome.py` vs `session.py:65` | Users meet two voices. |
| U13 | Global flags have no help | `--plain`, `--color`, `--verbose`, `--no-interactive` show blank descriptions in `--help` | First-run discoverability. |
| U14 | `receipt validate` prints only `valid` | `cli.py:871` | No path, schema, identity, or statement of what "valid" means. |
| U15 | `diff` leads with hashes | `investigation.py:render_investigation`; stored sample `docs/assets/product-drift-output.txt` | The reader must find the changed line themselves; full hashes and `preview_policy` keys precede the diff. |
| U16 | ` / ` as a delimiter everywhere | `render.py:228-244` (`Profile: x / Backend: y`, `cwd: . / network: …`) | Dense, hard to scan. |
| U17 | `--verbose` is a different program | `reporting/terminal.py` | A 100+ line dump; not a deliberate "more detail" of the default view. |

### 2.4 Risks to design around

- `render.py` imports from `scoring` and `verification`; `cli.py` imports `render`, and `terminal/session.py` imports from `cli`. A new renderer module must not add to that cycle.
- Existing tests assert some current strings; they will change on purpose in specific phases.
- `render_summary` is the only place that knows the experiment status labels; moving them must not lose any enum value (see the status test in §9).

---

## 3. Design principles

Order of priority: comprehension, trust, actionability, scanability, consistency, restraint.

**3.1 Colour policy (strict).** Terminal default background and foreground, plus **one accent: basic cyan (SGR 36)**. Basic ANSI is chosen because bright and 256-colour variants are less reliably supported (GitHub CLI primer). Bold (SGR 1) is allowed for the status word only. No faint or grey: the "muted" grey is itself a colour and renders unreadably on some themes. The accent never encodes state; it marks exactly two roles: the command heading's `reprocheck` verb and the runnable `Next` command. With colour off, nothing is lost, because every state is a word.

**3.2 Status grammar.** A state is a fixed uppercase word followed by one plain sentence stating its scope:

| Word | Meaning (implemented source) |
|---|---|
| `MATCH` | both runs verified, selected artifacts byte-identical (`reproducible`) |
| `DRIFT` | both runs verified, selected artifacts differ (`drift_detected`) |
| `DISAGREE` | one run passed, one failed (`pass_fail_disagreement`) |
| `FAILED` | verification failed (`both_failed`, or single `verify` fail) |
| `BLOCKED` | could not verify: acquisition failed, infrastructure, unsupported/denied backend (`infrastructure_failure`, `blocked`, `acquisition_failed`) |
| `INCOMPLETE` | evidence missing or comparison invalid (`incomplete`, `comparison_invalid`, source changed) |
| `TIMED OUT` | a command hit its time limit |
| `CANCELED` | interrupted by the user |
| `PREVIEW` | plan shown; nothing executed (`plan_only`, `denied`) |
| `PREPARED` | environment prepared, no verification command ran |
| `PASS` | single verification run passed (`verify`) |
| `SCAN` | static inspection finished (no verdict word; see §5.2) |

Severity uses words (`HIGH`, `MEDIUM`, `LOW`, `INFO`), never symbols. Symbols are ASCII `-` and `+` in diffs only. All renderer-authored text is ASCII; Unicode appears only inside user data (paths, messages), always passed through `safe_text`. This removes the UTF-8 detection branches (U11) and the legacy-font risk the GitHub primer notes for Windows PowerShell.

**3.3 Information hierarchy.** Verdict first (status word + sentence), then the evidence that supports it, then limits of the claim, then exactly one `Next`. Default screens target 8-12 lines at 80 columns. Detail lives behind named flags, never behind prose such as "see report".

**3.4 Wording rules (trust).**
- A claim carries its scope: "selected artifacts identical in 2 runs", never "reproducible".
- Observed facts are stated plainly. Anything inferred is prefixed `Possible cause (inferred, not verified):` and printed **only** when a rule matched evidence actually in hand; otherwise nothing is printed.
- Receipt integrity reads `self-consistent (SHA-256), not signed`; authenticity reads `not established`. The words "verified", "trusted" and "authentic" are not used for a self-hash.
- A skipped step says it was skipped and why. (In the current engine the second run is skipped only on cancellation, `verification/experiment.py:379-383`.)

**3.5 Accessibility.** Meaning never depends on colour or position; lines stay short; no cursor repainting in non-TTY output; progress is line-based on stderr; `NO_COLOR` (set, even empty), `TERM=dumb`, redirected streams and `--plain` produce unstyled text with identical content; `--color always` loses to `NO_COLOR`. Aligned columns use spaces, not tabs, in human output.

**3.6 Restraint.** No banner, boxes, rules, emoji, spinners in non-TTY output, or full-screen UI. The optional Rich spinner remains the only animation, on stderr, only for long operations on a TTY.

---

## 4. Output grammar

```text
reprocheck <command> <subject>             <- heading (accent on "reprocheck")
                                           <- one blank line
STATUS  one sentence stating the verdict   <- status word bold; sentence plain
                                           <- one blank line
  label     value                          <- rows: indent 2, label col 10
  label     value
    evidence line                          <- evidence: 4-space indent
                                           <- one blank line
  Next      reprocheck <command>           <- command in accent
  Details   <flag or command>
```

**Rules**

| Topic | Rule |
|---|---|
| Heading | `reprocheck <command> <subject>`; subject is the repository directory name; path elided in the middle if the line would exceed the width. |
| Separation | Blank lines only. No rules or boxes. Max one blank line in a row. |
| Rows | Label column is 10 characters; labels are lower-case nouns (`source`, `backend`, `network`, `artifacts`, `limits`, `evidence`). Values wrap with a hanging indent aligned to the value column; below 40 columns the label moves to its own line. |
| Paths | Repository-relative with `/`. Absolute paths only where they are the information (receipt location). Middle-ellipsis (`dist/…/pkg-1.0.whl`) when too long; the final component is never cut. |
| Digests | Human views show 12 hex characters followed by `...`; `--verbose` and JSON show all 64. The approval handle in a plan is shown in full on its own `Approve` row so it can be copied. |
| Durations | `0.8s`, `14.2s`, `2m05s`. |
| Counts | "2 of 3 artifacts", "13 checks", singular/plural correct. |
| Command text | argv rendered shell-quoted (`uv sync --locked`), not as JSON lists. |
| Next steps | Exactly one `Next` row per screen when a useful action exists; it is a complete runnable command using `.` or the user's own argument, never an absolute path the user did not type. A second route goes in `Details`. Terminal-success screens may omit `Next`. |
| Diffs | `-`/`+` prefixed lines, indented 4, at most 8 lines, then "N more lines: `reprocheck diff RECEIPT`". |
| Width | Wrap at `terminal_width()` (floor 20). Test at 40, 80 and 120. Lines never exceed the width. |
| Channels | Result and requested data → **stdout**. Progress, prompts, approval questions, warnings and diagnostics → **stderr**. JSON mode: exactly one JSON document on stdout, nothing else, no escape bytes. A plan shown as part of `run`/`experiment` goes to stderr (as today); the `plan` command's primary output goes to stdout (as today). |
| Verbosity | Default = verdict view. `--verbose` = full report (current behaviour, new heading only). Command-specific detail via `diff --verbose`, `receipt validate --verbose`, `scan --verbose`. |

---

## 5. Example outputs (illustrative)

Accent is not visible in plain text. In colour mode the cyan words are the leading `reprocheck` in each heading and the command after `Next`; the bold word is the status. Nothing else is styled.

### 5.1 First run and help

Bare `reprocheck` with no TTY, or the first screen in a TTY (replaces both existing welcomes):

```text
reprocheck 0.1.0 - check whether a build gives the same output twice

  scan        inspect a repository; runs no project code
  plan        preview an experiment; runs nothing
  experiment  run twice, compare selected files (needs approval)
  diff        explain what changed between runs
  receipt     validate or compare saved evidence

Start with: reprocheck scan .
Passing tests does not show reproducibility; compare the outputs.
```

`reprocheck --help` (argparse retained; adds an examples epilog and descriptions for the four currently blank global flags):

```text
usage: reprocheck [options] <command> ...

Inspect workflows, run independent experiments, explain output drift.

commands:
  scan         inspect a repository; runs no project code
  plan         preview an experiment; runs nothing
  experiment   run twice in separate workspaces and compare artifacts
  verify       run the plan once and report test results
  diff         explain differences from a receipt or two paths
  receipt      validate or compare saved receipts
  doctor       show which tools are installed
  shell        optional interactive prompt

options:
  --plain            no styling
  --color WHEN       auto, always or never (NO_COLOR always wins)
  --verbose          full report instead of the summary
  --no-interactive   never prompt
  --version, -h

examples:
  reprocheck scan .
  reprocheck plan . --mode experiment --artifact dist
```

### 5.2 Repository scan

```text
reprocheck scan acme-lib

SCAN  13 checks, 2 need action. No project code was executed.

  MEDIUM  Documented test/build commands are inconsistent
          .github/workflows/ci.yml
          Align README, package scripts and CI on one command family.
  MEDIUM  Machine-specific absolute path
          docs/dev.md:42

  11 checks passed, 0 unknown. Not verified until executed: tests, build.

  Next      reprocheck plan .
  Details   reprocheck scan . --verbose
```

Findings are ordered by severity then check id (the existing `impact_findings`), at most three shown, then "N more: `--verbose`".

### 5.3 Plan preview (nothing has run)

```text
reprocheck plan acme-lib

PREVIEW  2 independent runs. Nothing has been executed.

  source    214 files, snapshot 3be1c07a9f2d...
  backend   docker, image sha256:4be1a0c9e5d2... (installed, no pull)
  prepare   uv sync --locked                       network on
  verify    uv run --no-sync python -m pytest      network off
  compare   dist/                                  exact bytes
  limits    1 CPU, 512 MiB, 600s per command

  digest    67db9781e1947c4cf0894c980ac82fbabf78137ea6b5cd75d44d394583473e9f
  Approve   reprocheck experiment . --artifact dist --approve-plan <digest>
  Details   reprocheck plan . --format json
```

Blocked preview (image missing). The blocker is a row of its own and the command that clears it:

```text
PREVIEW  Cannot be approved yet: image identity unavailable.
  Next      docker pull ghcr.io/astral-sh/uv:python3.12-bookworm-slim
            then rerun: reprocheck plan .
```

Stale approval (digest no longer matches the source or settings; existing behaviour is to refuse, the wording is proposed):

```text
BLOCKED  Approval no longer matches this repository.
  The plan changed since 67db9781e194... was reviewed (source files differ).
  Nothing was executed.
  Next      reprocheck plan .
```

### 5.4 MATCH

```text
reprocheck experiment acme-lib

MATCH  Selected artifacts were identical in 2 independent runs.

  run 1     passed   14.2s
  run 2     passed   13.9s
  compared  dist/ (2 files, exact bytes)
  scope     same snapshot and image; other environments not tested
  evidence  .reprocheck/runs/20261026-1402/receipt.json
```

### 5.5 DRIFT

```text
reprocheck experiment acme-lib

DRIFT  Both runs passed; 1 of 2 selected files differs.

  run 1     passed   14.2s
  run 2     passed   13.9s
  changed   reprocheck-demo-artifact.txt  content differs (text)
    -a788ed289de7067202df25a009e40afa
    +27fcca875fc0e4cb95c9aa7beff3b826
  same      dist/pkg-1.0.tar.gz
  evidence  .reprocheck/runs/20261026-1402/receipt.json

  Next      reprocheck diff .reprocheck/runs/20261026-1402/receipt.json
```

A `Possible cause (inferred, not verified):` row appears only when a rule matches the evidence (for example a changed line matching a timestamp pattern). With no match, nothing is printed — today's fixed "wall-clock timestamp" sentence is removed.

### 5.6 FAILED and DISAGREE

```text
reprocheck experiment acme-lib

FAILED  Verification failed in both runs. Artifacts were not compared.

  run 1     failed   exit 1   9.1s
  run 2     failed   exit 1   9.0s
  error     tests/test_io.py::test_roundtrip - AssertionError
            2 failed, 118 passed
  evidence  .reprocheck/runs/20261026-1402/receipt.json

  Next      reprocheck verify . --verbose
```

```text
DISAGREE  Run 1 passed; run 2 failed. Treat as unstable, not as drift.

  run 1     passed   14.2s
  run 2     failed   exit 1   13.1s
  error     tests/test_cache.py::test_ttl - TimeoutError
  Next      reprocheck verify . --verbose
```

(The error tail shown is the last meaningful lines of the retained, already-redacted run output; whether enough is retained for pytest's summary on long output is a separate engine question — the engine keeps only the first 64 KiB per stream.)

### 5.7 BLOCKED, INCOMPLETE, TIMED OUT, CANCELED

```text
BLOCKED  Dependencies could not be prepared. Nothing was verified.

  run 1     blocked  uv sync --locked exited 2
  error     lockfile needs to be updated
  run 2     not started
  Next      uv lock && reprocheck plan .
```

```text
INCOMPLETE  Both runs passed, but no artifact evidence was collected.

  compared  dist/ (missing in run 1, run 2)
  Next      reprocheck plan . --artifact <path-that-exists-after-the-run>
```

```text
TIMED OUT  Run 1 exceeded the 600s limit during verify.

  run 1     timed out   600s   uv run --no-sync python -m pytest
  run 2     not started
  evidence  .reprocheck/runs/20261026-1402/receipt.json (partial)
  Next      reprocheck verify . --verbose
```

```text
CANCELED  Stopped by user during run 2. Partial evidence was saved.

  run 1     passed   14.2s
  run 2     canceled after 6.0s
  evidence  .reprocheck/runs/20261026-1402/receipt.json (incomplete)
```

Exit codes are unchanged (130 for canceled; see Appendix B).

### 5.8 Artifact comparison (`diff`)

```text
reprocheck diff receipt.json

DRIFT  1 of 1 selected file differs (content). Metadata not compared.

  changed   reprocheck-demo-artifact.txt
    -a788ed289de7067202df25a009e40afa
    +27fcca875fc0e4cb95c9aa7beff3b826
  sha256    ac0944013ad1... -> 0197e311627f...
  limits    only bounded, redacted text was retained; hashes decide equality

  Details   reprocheck diff receipt.json --verbose
```

"Metadata not compared" is accurate today: the artifact digest excludes permissions and timestamps. A content-versus-metadata split is future work (Appendix A) and the line states the present limit instead of implying a distinction.

### 5.9 Receipts

```text
reprocheck receipt validate receipt.json

VALID  Receipt is self-consistent. Authenticity is not established.

  file       receipt.json   (schema v2)
  integrity  SHA-256 matches content; not signed
  source     matches ./ (214 files)
  outcome    drift_detected
  run ids    run-a, run-b
```

```text
INVALID  Receipt failed validation. Do not rely on it.

  file      receipt.json
  error     content hash does not match
  error     run 2 argv differs from the required plan
  Details   reprocheck receipt validate receipt.json --verbose
```

```text
reprocheck receipt compare before.json after.json

CHANGED  drift_detected -> selected_criteria_matched. Inputs also changed.

  inputs    source files differ; plan unchanged
  note      a changed outcome does not establish what caused it
```

### 5.10 40-column variants

```text
reprocheck experiment acme-lib

DRIFT  Both runs passed; 1 of 2 files
differs.

  run 1   passed  14.2s
  run 2   passed  13.9s
  changed
    reprocheck-demo-artifact.txt
      -a788ed289de7067202df25a9...
      +27fcca875fc0e4cb95c9aa7b...
  Next
    reprocheck diff receipt.json
```

Below 40 columns labels sit on their own line; diff lines are truncated with `...` and the full text stays available in `diff`.

---

## 6. Before and after

| # | Before (observed) | After | Reason |
|---|---|---|---|
| U1 | `good/warn/error/muted` colours | accent + bold only | one-accent policy; state by word |
| U2 | drift sentence repeated, `≠` strip | single `DRIFT` verdict line | comprehension |
| U3 | fixed "Likely cause…" for all drift | inferred row only on rule match | trust |
| U4 | `run_id: state` | per-run row with state, exit, duration, error tail | actionability |
| U5 | `both_failed` and `disagree` merge in outcome | distinct words `FAILED`, `DISAGREE` | no collapsed outcomes |
| U6 | plan looks like a run | `PREVIEW`, "Nothing has been executed" | safety |
| U7 | JSON argv lists | shell-quoted command text | copyability |
| U8 | image missing as trivia | blocker with the command that fixes it | actionability |
| U9 | `Review: <64 hex>` | `Approve` row with a runnable command | approval clarity |
| U10 | `plan "C:\…"` | `plan .` | portability |
| U11 | UTF/ASCII sniffing by `sys.stdout` | ASCII-only renderer text | one code path |
| U12 | two welcomes | one core, shell adds context rows | consistency |
| U13 | flags with no help | one-line descriptions, examples | discoverability |
| U14 | `valid` | validation card with trust wording | accurate language |
| U15 | hashes first | verdict, then changed path and diff, then hashes | scanability |
| U16 | ` / ` delimiters | aligned label/value rows | scanability |
| U17 | `--verbose` unrelated format | same heading; unchanged full report | consistency |

---

## 7. Architecture proposal

Keep the stdlib renderer. No new framework, and no dependency changes; Rich and prompt_toolkit remain optional (Rich: the existing TTY spinner only).

**Ownership**

| Module | Responsibility | Change |
|---|---|---|
| `terminal/style.py` | escape handling, colour decision, width, wrap, safe text | reduce `COLORS` to `accent`, `strong` (keep old names mapped to "no style" for one release so callers keep working, then delete); add `short_digest`, `truncate_middle`, `fit_columns` helpers |
| `terminal/status.py` (new) | pure mapping: report summary → `Status(word, sentence, next_key)` | one function per command family; a test enumerates every `ExperimentStatus`, `VerificationStatus` and `WorkflowOutcome` value and fails if one lacks a word |
| `terminal/render.py` | layout of every human screen | split `render_summary` into `render_scan`, `render_verify`, `render_experiment`; shared helpers `heading`, `status_line`, `rows`, `next_block`; `render_plan` gains preview semantics; move `render_investigation` here (leave a re-export in `investigation.py`); add `render_receipt_validation`, `render_receipt_comparison` |
| `welcome.py` | the single welcome core | `terminal/session.py:render_workspace_banner` calls it and appends context rows (also removes the `UnboundLocalError`) |
| `cli.py` | argparse, channel routing, exit codes | only call sites change; help text and epilog; no logic moves |
| `application/outcomes.py` | exit-code mapping | **unchanged** |
| `reporting/*`, `receipts/*`, `verification/*`, `schemas/*` | evidence and machine formats | **unchanged** |

**Dependency direction:** `style` → `status` → `render` → (`cli`, `session`, `welcome`). `render` must not import `cli`. The existing `application`/`terminal` ↔ `cli` import cycle is a separate refactor (blueprint F-15) and is not made worse here.

**Output-mode selection** stays in one function: format (`terminal|json|markdown`) × style (`color` decided per stream by `color_enabled`; `--plain` forces none) × verbosity. Renderers receive an explicit `Style(color: bool)` value rather than reading globals, so tests can render for any stream.

**Progress.** Keep line-based progress on stderr. On a TTY the existing Rich status is allowed; for non-TTY, `NO_COLOR`, `TERM=dumb` or CI it degrades to start/finish lines such as `run 1: preparing...`, `run 1: verifying...`, printed only at phase changes, never as an invented percentage.

---

## 8. Implementation phases

Each phase is one small reviewable change. No phase touches execution, approvals, evidence capture or receipt code.

| Phase | Scope | Files | Done when |
|---|---|---|---|
| P0 Guard rails | Characterisation tests of current screens; new test harness (widths, env matrix, escape-set assertion) written to pass against the *new* grammar as xfail | `tests/unit/test_rendering_*.py` | tests exist; current behaviour pinned; xfails documented |
| P1 Result screens (first slice) | `status.py`; `render_experiment` for MATCH, DRIFT, FAILED, DISAGREE, BLOCKED, INCOMPLETE, TIMED OUT, CANCELED; palette reduction; remove fixed cause text | `terminal/status.py`, `render.py`, `style.py`; call sites in `cli.py:_render` | all screens in §5.4-5.7 match golden files; JSON unchanged |
| P2 Plan and approval | `render_plan` rewrite: PREVIEW, shell-quoted commands, short snapshot id, blocker rows, Approve row, stale-plan text | `render.py`, `cli.py` call sites (378, 396, 1040), `session.py` (204, 543) | §5.3 matches; approval behaviour tests unchanged |
| P3 Scan, welcome, help | `render_scan`; single welcome; help text and epilog | `render.py`, `welcome.py`, `session.py`, `cli.py` parser | §5.1-5.2 match; `UnboundLocalError` regression test |
| P4 diff and receipts | `render_investigation` summary-first; validation and comparison screens; `--verbose` flags | `investigation.py` (shim), `render.py`, `cli.py:860-900` | §5.8-5.9 match; exit codes unchanged |
| P5 Shell and polish | shell banner reuse, progress lines, `doctor` wording, remove legacy colour aliases | `session.py`, `style.py` | no references to removed colour names |
| P6 Documentation | replace README/command-reference screen text with blocks generated from the golden files | `README.md`, `docs/command-reference.md`, `docs/terminal-guide.md` | docs equal goldens (checked by a test) |

Order rationale: P1 is the screen users see after every experiment; P2 is the safety-relevant screen; P3-P5 are lower risk and lower frequency.

---

## 9. Testing plan

All tests target rendering functions or the CLI entry point with captured streams; none depend on screenshots.

| Area | Test |
|---|---|
| Per-outcome content | Build a `Report` fixture for each status value; assert the status word, the verdict sentence, presence of `Next` where required, and absence of forbidden phrases (`Likely cause`, "reproducible" without scope, "trusted", "verified" next to a self-hash) |
| Status coverage | Enumerate `ExperimentStatus`, `VerificationStatus`, `WorkflowOutcome`; each maps to a word |
| Widths | For widths 20, 40, 80, 120: every line `<= width`; at 80 the default screens are `<= 12` lines for fixtures without findings |
| Colour | Collect all escape sequences in styled output; assert set `⊆ {ESC[36m, ESC[1m, ESC[0m}` |
| Disabled colour | `--plain`; `NO_COLOR=1`; `NO_COLOR=` (empty); `TERM=dumb`; redirected `StringIO`; `--color always` plus `NO_COLOR` — output has no `ESC` and equals the plain text of the styled output after stripping escapes |
| JSON purity | Run each JSON-capable command with `--color always`; `json.loads(stdout)` succeeds, stdout has no `ESC`, progress appears only on stderr; golden JSON for a fixed report is byte-identical before and after |
| Channels | Plan preview inside `experiment` on stderr; `plan` result on stdout; errors on stderr |
| Long values | Path of 200 characters, 64-hex digest, nested directory names, spaces in paths; final path component preserved |
| Unicode | CJK and emoji in file names (width-aware wrap does not exceed the width by display columns — document the stdlib limit and test with `unicodedata.east_asian_width`), combining marks, right-to-left override |
| Sanitisation | ANSI, OSC (`ESC ] 0 ; … BEL`), C0/C1 controls and bidi overrides in file names, error text, run output and receipt fields never reach the terminal (extends the existing `safe_text` test to every screen) |
| Encoding | stdout encoded as cp1252 and as ascii: no `UnicodeEncodeError`, because renderer text is ASCII |
| Cancellation | Signal during a fake run: `CANCELED` screen, exit 130, receipt path shown (reuse the fake-executor pattern in `tests/unit/test_terminal_workflow.py` and `tests/integration/test_workbench.py`) |
| First-run | Empty repository through the shell banner; `reprocheck` with no TTY exits 0 and never reads stdin |
| Docs drift | A test compares the example blocks in `docs/command-reference.md` with the goldens |
| Platform | Existing CI matrix (ubuntu, windows); PowerShell invocation of the console script; POSIX `TERM=dumb`. macOS is untested and stated as such |

Golden files: only for 80 columns, one per outcome, regenerated deliberately with an explicit environment variable; any width or colour behaviour is asserted by properties, not goldens.

---

## 10. Acceptance criteria

1. The only escape sequences in any output are cyan, bold and reset; no other SGR code appears anywhere in `src/`.
2. Each implemented outcome in §3.2 has a distinct word; no two outcomes share a default screen.
3. Default result screens are at most 12 lines at 80 columns for fixtures with up to three findings or differences.
4. No screen states a cause without a matched rule; there is no fixed "likely cause" string in `src/`.
5. Every non-success state ends with exactly one `Next` row containing a runnable command without an absolute path the user did not provide.
6. JSON output for the same report is byte-identical to the pre-change output; the JSON schema files, `receipts/`, `verification/` and `application/outcomes.py` have no diff.
7. Exit codes for every outcome are unchanged (existing `tests/unit/test_cli.py` expectations pass).
8. Tests in §9 pass on Windows and Linux at 20, 40, 80 and 120 columns.
9. `NO_COLOR`, `TERM=dumb`, redirection and `--plain` yield identical text content.
10. Receipt screens never use "verified", "trusted" or "authentic" for the self-hash and always state "not signed".
11. `--verbose` output differs from today's only in the heading line.
12. Documentation examples equal the golden outputs.

---

## 11. Risks and trade-offs

| Risk | Impact | Mitigation |
|---|---|---|
| Scripts parse the human text | breakage on upgrade | Human text was never a contract; `--format json` is. Note the change in the changelog; keep `--verbose` output stable |
| One accent can look flat | less glanceability | Status words, alignment and whitespace carry the hierarchy; revisit only with user feedback |
| Cyan on light themes | low contrast on some terminals | Basic SGR 36 is theme-mapped by terminals; `--color never` and `NO_COLOR` exist; test on a light theme manually (unverified here) |
| ASCII-only text | less polished than symbols | deliberate: fewer encoding failures; revisit if users ask |
| Dropping `muted` grey | secondary text same weight as primary | use position (indented evidence) and brevity |
| Error tails need retained output | engine keeps only the first 64 KiB per stream (separate engine issue, blueprint F-11) | show what is retained and say when truncated |
| Existing tests assert old strings | churn | P0 pins behaviour first; strings change only in the phase that owns them |
| Windows rendering differences | unknown | CI runs Windows; manual PowerShell check before release; not verified in this plan |
| Import cycle | new module could worsen it | new modules sit below `cli`; no `render → cli` imports |
| Optional dependencies | spinner missing | line-based progress works without Rich |
| Content-vs-metadata display | no evidence available today | state "metadata not compared" instead of implying support |

---

## 12. Recommended first slice

**P1 restricted to MATCH, DRIFT and FAILED**, plus the palette reduction in `style.py`:

- new `terminal/status.py` with the status table and its coverage test;
- `render_experiment` for those three outcomes (others fall back to the existing code path until the next slice);
- delete the duplicated drift lines (`render.py:59-63`) and the fixed cause text (`render.py:117-118`);
- characterisation tests (P0) for the other outcomes so they cannot regress silently.

Why: it is the screen shown after every experiment, it fixes two trust problems (U2, U3), it changes presentation only, and it can be verified with the stored real drift receipt (`docs/assets/product-drift-receipt.json`) plus unit fixtures, without running Docker.

---

## Appendix A: future work (not implemented; not used in the examples as current behaviour)

- `experiment --mode build` and wheel/sdist-aware comparison.
- Separate content and metadata comparison in `diff` (metadata is excluded from the aggregate digest today).
- Rule-based "Possible cause" sources beyond simple timestamp-pattern matching.
- `--events jsonl`, `--exit-code-mode`, severity-ordered full reports, `--keep-artifacts`.
- Signed or attested receipts (the `authenticity` row stays "not established").
- Any shell features beyond the existing slash commands.

## Appendix B: status, enum and exit-code map

| Word | Source values | Existing exit code (default / `--detailed-exit-codes`) |
|---|---|---|
| MATCH | `experiment_status=reproducible` → `MATCHED` | 0 / 0 |
| DRIFT | `drift_detected` → `DRIFT` | 1 / 5 |
| DISAGREE | `pass_fail_disagreement` → `VERIFIED_FAIL` | 1 / 4 |
| FAILED | `both_failed`, `verification_status=fail` → `VERIFIED_FAIL` | 1 / 4 |
| BLOCKED | `infrastructure_failure`, `blocked`, `acquisition_failed`, `infra_error` → `BLOCKED` | 1 / 7 |
| INCOMPLETE | `incomplete`, `comparison_invalid`, source changed → `INCOMPLETE` | 1 / 6 |
| TIMED OUT | any timed-out command → `TIMED_OUT` | 1 / 8 |
| CANCELED | `workflow_canceled`, `canceled` → `INTERRUPTED` | 130 / 130 |
| PREVIEW | `plan_only`, `denied` → `PLAN_ONLY` | 1 / 7 (`plan` command: 0) |
| PREPARED | `verification_status=prepared` → `INCOMPLETE` | 1 / 6 |
| PASS | `verification_status=pass` → `VERIFIED_PASS` | 0 / 0 |

(Source: `application/outcomes.py`, `cli.py` docstring. Where two pair statuses share an outcome — `both_failed` and `pass_fail_disagreement` — the human word is chosen from the pair status, not the outcome.)
