"""Test counts are read from what each test tool prints."""

from __future__ import annotations

import pytest

from worksthere.trial.counts import Counts, count_tests, junit

CASES = {
    "pytest": ("===== 148 passed, 2 skipped in 3.20s =====", (148, 0, 2)),
    "pytest failing": (
        "==== 1 failed, 147 passed, 2 skipped, 3 warnings, 1 error in 63.20s (0:01:03) ====",
        (147, 2, 2),
    ),
    "pytest quiet": ("148 passed in 0.12s", (148, 0, 0)),
    "pytest none": ("==== no tests ran in 0.01s ====", None),
    "unittest": ("Ran 12 tests in 0.512s\n\nOK (skipped=2)", (10, 0, 2)),
    "unittest failing": (
        "Ran 12 tests in 0.5s\n\nFAILED (failures=1, errors=2, skipped=1)",
        (8, 3, 1),
    ),
    "jest": (
        "Test Suites: 1 failed, 11 passed, 12 total\nTests:       2 failed, 1 skipped, "
        "148 passed, 151 total\nSnapshots:   0 total",
        (148, 2, 1),
    ),
    "vitest": (
        " Test Files  12 passed (12)\n      Tests  148 passed | 3 skipped (151)\n",
        (148, 0, 3),
    ),
    "vitest failing": (
        " Test Files  1 failed | 2 passed (3)\n      Tests  2 failed | 9 passed (11)",
        (9, 2, 0),
    ),
    "mocha": ("  148 passing (2s)\n  3 pending\n  2 failing\n", (148, 2, 3)),
    "cargo": (
        "test result: ok. 5 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out\n"
        "test result: FAILED. 7 passed; 2 failed; 0 ignored; 0 measured; 0 filtered out",
        (12, 2, 1),
    ),
    "maven": (
        "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.1 s -- in A\n"
        "[INFO] Tests run: 9, Failures: 0, Errors: 0, Skipped: 1\n",
        (8, 0, 1),
    ),
    "gradle": ("148 tests completed, 3 failed, 2 skipped", (143, 3, 2)),
    "sbt": ("[info] Passed: Total 148, Failed 0, Errors 0, Passed 148", (148, 0, 0)),
    "sbt failing": (
        "[error] Failed: Total 5, Failed 1, Errors 1, Passed 2, Ignored 1",
        (2, 2, 1),
    ),
    "dotnet": (
        "Passed!  - Failed:     0, Passed:   148, Skipped:     2, Total:   150, Duration: 1 s",
        (148, 0, 2),
    ),
    "dotnet with the new platform": (
        "Test run summary: Passed!\n  total: 770\n  failed: 0\n  succeeded: 747\n  skipped: 23\n"
        "  duration: 4s 843ms\n",
        (747, 0, 23),
    ),
    "phpunit": ("OK (148 tests, 300 assertions)", (148, 0, 0)),
    "phpunit failing": (
        "Tests: 148, Assertions: 300, Errors: 1, Failures: 2, Skipped: 3.",
        (142, 3, 3),
    ),
    "pest": ("  Tests:    1 failed, 9 passed (20 assertions)", (9, 1, 0)),
    "rspec": ("148 examples, 1 failure, 2 pending", (145, 1, 2)),
    "minitest": ("148 runs, 300 assertions, 1 failures, 1 errors, 2 skips", (144, 2, 2)),
    "ctest": ("99% tests passed, 1 tests failed out of 148", (147, 1, 0)),
    "mix": ("3 doctests, 148 tests, 1 failure", (147, 1, 0)),
    "dart": ("00:01 +148 ~2 -1: Some tests failed.", (148, 1, 2)),
    "swift": (
        "Executed 5 tests, with 0 failures (0 unexpected) in 0.01\n"
        "Executed 9 tests, with 1 failures (0 unexpected) in 0.02",
        (8, 1, 0),
    ),
    "prove": ("Files=3, Tests=148,  1 wallclock secs", (148, 0, 0)),
    "deno": ("ok | 148 passed | 0 failed (1s)", (148, 0, 0)),
    "bun": (" 148 pass\n 1 fail\n 300 expect() calls", (148, 1, 0)),
    "meson": (
        "Ok:                 14  \nExpected Fail:      0   \nFail:               1   ",
        (14, 1, 0),
    ),
    "node": ("ℹ tests 5\nℹ suites 1\nℹ pass 4\nℹ fail 1\n", (4, 1, 0)),
    "tap": ("# tests 5\n# pass 5\n# fail 0\n", (5, 0, 0)),
    "julia": ("Test Summary: | Pass  Total  Time\nmy tests      |  148    148  1.2s", (148, 0, 0)),
    "ava": (
        "  \u2714 a \u203a adds\n  \u2718 [fail]: b \u203a removes\n  \u2500\n\n  1 test failed\n",
        (1, 1, 0),
    ),
    "ava without failures": ("  \u2714 a\n  \u2714 b\n  \u2500\n\n  2 tests passed\n", (2, 0, 0)),
    "turbo": (
        "web:test: Tests:       1 failed, 8 passed, 9 total\n"
        "@shop/api:test: Tests:       4 passed, 4 total\n",
        (12, 1, 0),
    ),
    "pnpm for every package": (
        "packages/a test:       Tests  3 passed (3)\npackages/b test:       Tests  2 passed (2)\n",
        (5, 0, 0),
    ),
    "nothing": ("everything is fine", None),
}


@pytest.mark.parametrize(("output", "expected"), CASES.values(), ids=CASES.keys())
def test_reads_the_summary(output: str, expected: tuple[int, int, int] | None) -> None:
    found = count_tests("line before\n" + output + "\nline after")
    assert (None if found is None else (found.passed, found.failed, found.skipped)) == expected


def test_go_counts_packages_unless_it_names_tests() -> None:
    output = "ok  \ta/a\t0.1s\n?   \ta/b\t[no test files]\nFAIL\ta/c\t0.2s\nFAIL\n"
    assert count_tests(output) == Counts(1, 1, unit="packages")
    assert count_tests("--- PASS: TestA (0.00s)\n--- FAIL: TestB (0.00s)\nFAIL\n") == Counts(1, 1)
    # A library for tests lets tests fail on purpose, inside of others.
    assert count_tests("--- FAIL: TestB (0s)\n--- PASS: TestA (0s)\nPASS\nok  \ta\t1s\n") == Counts(
        1
    )


def test_text() -> None:
    assert Counts(1480, 0, 2).text() == "1,480 passed"
    assert Counts(147, 1).text() == "147 passed, 1 failed"
    assert Counts(0, 3).text() == "3 failed"
    assert Counts(4, 0, unit="packages").text() == "4 packages passed"
    assert Counts(1, 1, unit="packages").text() == "1 package passed, 1 package failed"


def test_gradle_writes_its_numbers_into_reports() -> None:
    text = (
        '<testsuite name="CalcTest" tests="5" skipped="1" failures="1" errors="0" time="0.1">\n'
        '<testsuite name="TextTest" tests="2" skipped="0" failures="0" errors="0" time="0.1">\n'
    )
    assert junit(text) == Counts(5, 1, 1)
    assert junit("") is None


def test_a_test_program_without_a_framework_is_counted_by_its_marks() -> None:
    output = (
        "Got: 10 ✓\nGot: 0, Difference: 10 ✗\nGot: 0, Difference: 21 ✗\n\n✗ Some tests failed\n"
    )

    assert count_tests(output) == Counts(1, 2)
    assert count_tests("Error: Some tests failed because of X\nmore\n") is None
