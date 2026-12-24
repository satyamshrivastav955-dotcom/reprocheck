"""How many tests ran?  Read from the summary that each test tool prints."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class Counts:
    """Test results of one step."""

    passed: int = 0
    failed: int = 0
    skipped: int = 0
    # "tests", or "packages" when the tool only reports those.
    unit: str = "tests"

    @property
    def total(self) -> int:
        return self.passed + self.failed

    def __add__(self, other: Counts) -> Counts:
        return Counts(
            self.passed + other.passed,
            self.failed + other.failed,
            self.skipped + other.skipped,
            self.unit,
        )

    def text(self) -> str:
        """``148 passed, 2 failed``"""

        parts = [f"{self._count(self.passed)} passed"] if self.passed or not self.failed else []
        if self.failed:
            parts.append(f"{self._count(self.failed)} failed")
        return ", ".join(parts)

    def _count(self, number: int) -> str:
        if self.unit == "tests":
            return f"{number:,}"
        return f"{number:,} {self.unit.removesuffix('s') if number == 1 else self.unit}"


def _number(match: re.Match[str], name: str) -> int:
    value = match.groupdict().get(name)
    return int(value.replace(",", "")) if value else 0


def _words(text: str, **names: str) -> Counts:
    """Counts such as ``3 failed, 148 passed`` in any order."""

    found = {
        key: sum(int(n) for n in re.findall(rf"(\d+) (?:{words})\b", text))
        for key, words in names.items()
    }
    return Counts(found.get("passed", 0), found.get("failed", 0), found.get("skipped", 0))


def _total(match: re.Match[str]) -> Counts:
    """Tools that print a total, and only the numbers that are not zero."""

    total = _number(match, "total")
    failed = _number(match, "failed") + _number(match, "errors")
    skipped = _number(match, "skipped")
    return Counts(max(total - failed - skipped, 0), failed, skipped)


def _pytest(match: re.Match[str]) -> Counts:
    return _words(match[0], passed="passed|xpassed", failed="failed|errors?", skipped="skipped")


def _unittest(match: re.Match[str]) -> Counts:
    text = match["result"]
    failed = sum(int(n) for n in re.findall(r"(?:failures|errors)=(\d+)", text))
    skipped = sum(int(n) for n in re.findall(r"skipped=(\d+)", text))
    return Counts(int(match["total"]) - failed - skipped, failed, skipped)


def _javascript(match: re.Match[str]) -> Counts:
    return _words(match[0], passed="passed", failed="failed", skipped="skipped|todo")


def _plain(match: re.Match[str]) -> Counts:
    return Counts(_number(match, "passed"), _number(match, "failed"), _number(match, "skipped"))


Reader = Callable[[re.Match[str]], Counts]

# (pattern, reader, whether several summaries add up)
_FORMATS: Final[tuple[tuple[re.Pattern[str], Reader, bool], ...]] = tuple(
    (re.compile(pattern, re.MULTILINE), reader, adds)
    for pattern, reader, adds in (
        # pytest: "==== 1 failed, 148 passed, 2 skipped in 3.20s ===="
        (
            r"^=*\s?(?:\d+ (?:failed|passed|skipped|deselected|xfailed|xpassed|warnings?|"
            r"errors?|rerun|subtests passed)(?:, )?)+ in [\d.:]+.*$",
            _pytest,
            True,
        ),
        # unittest: "Ran 12 tests in 0.5s ... FAILED (failures=1)"
        (
            r"^Ran (?P<total>\d+) tests? in [\d.]+s\s+(?P<result>OK|FAILED)(?P<rest>.*)$",
            lambda m: _unittest(_joined(m)),
            True,
        ),
        # jest and vitest: "Tests:  1 failed, 148 passed, 149 total"
        (
            r"^\s*Tests:?\s+(?=.*(?:\(\d+|\d total))(?:\d+ \w+(?:,| \|)?\s*)+.*$",
            _javascript,
            True,
        ),
        # cargo: "test result: ok. 148 passed; 0 failed; 1 ignored"
        (
            r"^test result: \w+\. (?P<passed>\d+) passed; (?P<failed>\d+) failed; "
            r"(?P<skipped>\d+) ignored",
            _plain,
            True,
        ),
        # cargo nextest: "Summary [ 1.2s] 148 tests run: 148 passed, 1 skipped"
        (r"^\s*Summary \[.*\] +\d+ tests? run: .*$", _javascript, True),
        # Maven: the last "Tests run:" line without a class name is the total
        (
            r"^\[(?:INFO|WARNING|ERROR)\] Tests run: (?P<total>\d+), Failures: (?P<failed>\d+), "
            r"Errors: (?P<errors>\d+), Skipped: (?P<skipped>\d+)\s*$",
            _total,
            True,
        ),
        # Gradle only counts when something fails
        (
            r"^(?P<total>\d+) tests? completed, (?P<failed>\d+) failed"
            r"(?:, (?P<skipped>\d+) skipped)?",
            _total,
            True,
        ),
        # sbt: "[info] Passed: Total 148, Failed 0, Errors 0, Passed 148"
        (
            r"^\[\w+\] (?:Passed|Failed|Error): Total (?P<total>\d+), Failed (?P<failed>\d+), "
            r"Errors (?P<errors>\d+), Passed \d+(?:, (?:Ignored|Skipped) (?P<skipped>\d+))?",
            _total,
            True,
        ),
        # dotnet: "Passed!  - Failed: 0, Passed: 148, Skipped: 0, Total: 148"
        (
            r"^\s*(?:Passed|Failed)!\s+- Failed:\s+(?P<failed>\d+), Passed:\s+(?P<passed>\d+), "
            r"Skipped:\s+(?P<skipped>\d+)",
            _plain,
            True,
        ),
        (
            r"^Test summary: total: (?P<total>\d+), failed: (?P<failed>\d+), "
            r"succeeded: (?P<passed>\d+), skipped: (?P<skipped>\d+)",
            _plain,
            True,
        ),
        # dotnet with the newer test platform: one number on each line
        (
            r"^Test run summary: .*\n\s+total: (?P<total>\d+)\n\s+failed: (?P<failed>\d+)\n"
            r"\s+succeeded: (?P<passed>\d+)\n\s+skipped: (?P<skipped>\d+)",
            _plain,
            True,
        ),
        # PHPUnit: "OK (148 tests, 300 assertions)" or "Tests: 148, Assertions: 300, Failures: 1."
        (r"^OK \((?P<passed>\d+) tests?, \d+ assertions?\)", _plain, True),
        (
            r"^Tests: (?P<total>\d+), Assertions: \d+(?:, Errors: (?P<errors>\d+))?"
            r"(?:, Failures: (?P<failed>\d+))?(?:, .*?Skipped: (?P<skipped>\d+))?",
            _total,
            True,
        ),
        # RSpec: "148 examples, 1 failure, 2 pending"
        (
            r"^(?P<total>\d+) examples?, (?P<failed>\d+) failures?(?:, (?P<skipped>\d+) pending)?",
            _total,
            True,
        ),
        # Minitest: "148 runs, 300 assertions, 0 failures, 0 errors, 2 skips"
        (
            r"^(?P<total>\d+) (?:runs|tests), \d+ assertions, (?P<failed>\d+) failures, "
            r"(?P<errors>\d+) errors(?:, (?P<skipped>\d+) (?:skips|pendings))?",
            _total,
            True,
        ),
        # CTest: "99% tests passed, 1 tests failed out of 148"
        (
            r"^\d+% tests passed, (?P<failed>\d+) tests failed out of (?P<total>\d+)",
            _total,
            True,
        ),
        # Mix: "3 doctests, 148 tests, 0 failures"
        (
            r"^(?:\d+ \w+, )*(?P<total>\d+) tests?, (?P<failed>\d+) failures?"
            r"(?:, (?P<skipped>\d+) (?:skipped|excluded))?",
            _total,
            True,
        ),
        # Dart: "00:01 +148 ~2 -1: Some tests failed."
        (
            r"^\d\d:\d\d \+(?P<passed>\d+)(?: ~(?P<skipped>\d+))?(?: -(?P<failed>\d+))?: "
            r"(?:All tests passed|Some tests failed)",
            _plain,
            True,
        ),
        # Swift: "Executed 148 tests, with 0 failures (0 unexpected)"
        (r"^\s*Executed (?P<total>\d+) tests?, with (?P<failed>\d+) failures?", _total, False),
        # prove: "Files=3, Tests=148,"
        (r"^Files=\d+, Tests=(?P<passed>\d+),", _plain, True),
        # Deno: "ok | 148 passed | 0 failed"
        (r"^(?:ok|FAILED) \| (?P<passed>\d+) passed.*\| (?P<failed>\d+) failed", _plain, True),
        # Bun: " 148 pass\n 1 fail"
        (r"^ (?P<passed>\d+) pass\n(?: \d+ skip\n)? (?P<failed>\d+) fail", _plain, True),
        # Meson: "Ok:  148\nExpected Fail: 0\nFail: 0"
        (r"^Ok:\s+(?P<passed>\d+)\s(?:.*\n)*?Fail:\s+(?P<failed>\d+)", _plain, True),
        # TAP and node:test: "# tests 5\n# pass 5\n# fail 0"
        (
            r"^(?:#|ℹ) tests (?P<total>\d+)\n(?:.*\n){0,2}?(?:#|ℹ) pass (?P<passed>\d+)\n"
            r"(?:#|ℹ) fail (?P<failed>\d+)",
            _plain,
            True,
        ),
        # Julia: "Test Summary: | Pass  Total" and the row below it
        (r"^Test Summary:.*\| +Pass +Total.*\n.*\| +(?P<passed>\d+) +\d+", _plain, True),
    )
)


def _joined(match: re.Match[str]) -> re.Match[str]:
    found = re.search(
        r"(?P<total>\d+) tests? in [\d.]+s\s+(?P<result>(?:OK|FAILED).*)", match[0], re.DOTALL
    )
    assert found is not None
    return found


def _mocha(output: str) -> Counts | None:
    passing = re.findall(r"^\s+(\d+) passing\b", output, re.MULTILINE)
    failing = re.findall(r"^\s+(\d+) failing\b", output, re.MULTILINE)
    pending = re.findall(r"^\s+(\d+) pending\b", output, re.MULTILINE)
    if not passing and not failing:
        return None
    return Counts(sum(map(int, passing)), sum(map(int, failing)), sum(map(int, pending)))


def _go(output: str) -> Counts | None:
    """Go prints one line per package; single tests only when they fail."""

    names = re.findall(r"^--- (PASS|FAIL|SKIP): ", output, re.MULTILINE)
    if "PASS" in names:
        # Without this line at the end, the tests that failed were made to fail by another test.
        bad = names.count("FAIL") if re.search(r"^FAIL\b", output, re.MULTILINE) else 0
        return Counts(names.count("PASS"), bad, names.count("SKIP"))
    good = len(re.findall(r"^ok\s+\S+\s", output, re.MULTILINE))
    bad = len(re.findall(r"^FAIL\s+\S+\s", output, re.MULTILINE))
    return Counts(good, bad, unit="packages") if good or bad else None


def _ava(output: str) -> Counts | None:
    """AVA does not say how many tests passed when others failed."""

    failed = re.search(r"^  (\d+) tests? failed$", output, re.MULTILINE)
    passed = re.search(r"^  (\d+) tests? passed$", output, re.MULTILINE)
    if failed is None and passed is None or not re.search(r"^  \u2500+$", output, re.MULTILINE):
        return None
    good = int(passed[1]) if passed else len(re.findall(r"^  +\u2714 ", output, re.MULTILINE))
    return Counts(good, int(failed[1]) if failed else 0)


# Tools for several packages in one project put a name before every line.
_PREFIX: Final = re.compile(
    r"^(?:@?[\w./-]+[:#](?:test|unit|check)[\w:-]*:|@?[\w./-]+ (?:test|unit)[\w:-]*:|"
    r"\[[\w./@:-]*test[\w:-]*\]) ?",
    re.MULTILINE,
)


def count_tests(output: str) -> Counts | None:
    """The number of tests in a step's output, or ``None`` when no tool said it."""

    output = _PREFIX.sub("", output)
    best: Counts | None = _ava(output)
    for pattern, reader, adds in _FORMATS:
        found = [reader(match) for match in pattern.finditer(output)]
        if not found:
            continue
        total = found[-1]
        if adds:
            for item in found[:-1]:
                total = total + item
        if best is None or total.total > best.total:
            best = total
    for other in (_mocha(output), _go(output)):
        if other is not None and (best is None or other.total > best.total):
            best = other
    return best if best is not None else _own_words(output)


def _own_words(output: str) -> Counts | None:
    """A test program without a framework that says at its end that something failed."""

    lines = [line.strip() for line in output.splitlines() if line.strip()]
    said = re.compile(r"^\W*(?:some |\d+ )?(?:tests?|checks?)(?: have| has)? failed\W*$", re.I)
    if not any(said.match(line) for line in lines[-6:]):
        return None
    marked = [line for line in lines if not said.match(line)]
    failed = sum(1 for line in marked if re.search(r"^[✗✘❌]|[✗✘❌]$", line))
    passed = sum(1 for line in marked if re.search(r"^[✓✔✅]|[✓✔✅]$", line))
    return Counts(passed, max(failed, 1))


def junit(text: str) -> Counts | None:
    """The totals of XML reports in JUnit's format, which have one entry for each class."""

    total = Counts()
    for tag in re.findall(r"<testsuite [^>]*>", text):
        found = {
            name: int(number)
            for name, number in re.findall(r"\b(tests|failures|errors|skipped)=\"(\d+)\"", tag)
        }
        failed = found.get("failures", 0) + found.get("errors", 0)
        skipped = found.get("skipped", 0)
        total += Counts(found.get("tests", 0) - failed - skipped, failed, skipped)
    return total if total != Counts() else None


__all__ = ["Counts", "count_tests", "junit"]
