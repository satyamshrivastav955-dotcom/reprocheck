import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from worksthere import __version__
from worksthere.cli import main, scan_repository
from worksthere.reporting import render_json
from worksthere.welcome import render_welcome


class CliTests(unittest.TestCase):
    def test_bare_invocation_shows_branded_welcome(self) -> None:
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            exit_code = main([])

        self.assertEqual(exit_code, 0)
        self.assertIn(f"worksthere {__version__}", output.getvalue())
        self.assertIn("Python build reproducibility", output.getvalue())
        self.assertIn("GET STARTED", output.getvalue())
        self.assertIn("worksthere scan .", output.getvalue())
        self.assertIn("worksthere plan .", output.getvalue())
        self.assertIn("worksthere doctor", output.getvalue())
        self.assertIn("worksthere --help", output.getvalue())
        self.assertEqual(errors.getvalue(), "")
        self.assertNotIn("usage:", output.getvalue().lower())
        self.assertNotIn("\x1b[", output.getvalue())

    def test_welcome_adapts_between_wide_and_narrow_terminals(self) -> None:
        wide = render_welcome("0.1.0", color=False, width=140)
        wide_lines = wide.splitlines()
        self.assertTrue(all(ord(character) < 128 for character in wide))
        wide_start_index = next(
            index for index, line in enumerate(wide_lines) if "GET STARTED" in line
        )
        self.assertIn("worksthere scan .", wide_lines[wide_start_index + 1])
        self.assertLessEqual(max(map(len, wide_lines)), 140)

        narrow = render_welcome("0.1.0", color=False, width=80)
        narrow_lines = narrow.splitlines()
        self.assertTrue(any("GET STARTED" in line for line in narrow_lines))
        self.assertTrue(any("worksthere 0.1.0" in line for line in narrow_lines))
        narrow_start_index = next(
            index for index, line in enumerate(narrow_lines) if "GET STARTED" in line
        )
        self.assertLess(narrow_start_index, 16)
        self.assertLess(wide_start_index, 16)
        self.assertLessEqual(len(narrow_lines), 18)
        self.assertLessEqual(max(map(len, narrow_lines)), 80)

    def test_help_and_version_do_not_include_welcome(self) -> None:
        for arguments in (
            ["--help"],
            ["scan", "--help"],
            ["verify", "--help"],
            ["experiment", "--help"],
            ["receipt", "--help"],
            ["receipt", "validate", "--help"],
            ["receipt", "compare", "--help"],
        ):
            output = io.StringIO()
            with (
                redirect_stdout(output),
                redirect_stderr(io.StringIO()),
                patch("worksthere.cli.scan_repository") as scan,
                patch("worksthere.cli.verify_repository") as verify,
                patch("worksthere.cli.experiment_repository") as experiment,
                patch("worksthere.cli._receipt_command") as receipt,
            ):
                self.assertEqual(main(arguments), 0)
            for action in (scan, verify, experiment, receipt):
                action.assert_not_called()
            self.assertNotIn("START HERE", output.getvalue())

        verify_help = io.StringIO()
        with redirect_stdout(verify_help), redirect_stderr(io.StringIO()):
            main(["verify", "--help"])
        self.assertIn("python-pip-editable", verify_help.getvalue())
        self.assertIn("node-npm", verify_help.getvalue())

        version = io.StringIO()
        with redirect_stdout(version):
            main(["--version"])
        self.assertEqual(version.getvalue(), f"worksthere {__version__}\n")
        self.assertNotIn("START HERE", version.getvalue())

    def test_no_color_disables_welcome_ansi_for_a_tty(self) -> None:
        class TTYBuffer(io.StringIO):
            def isatty(self) -> bool:
                return True

        output = TTYBuffer()
        with patch.dict("os.environ", {"NO_COLOR": "1"}), redirect_stdout(output):
            exit_code = main([])

        self.assertEqual(exit_code, 0)
        self.assertNotIn("\x1b[", output.getvalue())

    def test_scan_builds_static_report_and_threshold_exit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = main(["scan", str(root), "--format", "json", "--fail-on", "critical"])

            self.assertEqual(exit_code, 0)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload["schema_version"], "report-v1")
            self.assertEqual(payload["repository"]["root"], str(root.resolve()))
            self.assertIsNone(payload["evidence_receipt"])
            self.assertEqual(payload["verification_runs"], [])
            self.assertIn("content_fingerprint", payload["summary"])
            self.assertIn("score_summary", payload["summary"])
            self.assertIsNone(payload["summary"]["score_summary"]["verified_score"])
            self.assertNotIn("verified_pass", output.getvalue())
            self.assertNotIn("GET STARTED", output.getvalue())

            medium_output = io.StringIO()
            with redirect_stdout(medium_output):
                medium_exit = main(["scan", str(root), "--format", "json", "--fail-on", "medium"])
            self.assertEqual(medium_exit, 1)

    def test_scan_output_is_deterministic_and_can_be_written_to_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "README.md").write_text("Run `python -m pytest`.\n")
            first = scan_repository(root).to_json(indent=2)
            second = scan_repository(root).to_json(indent=2)
            self.assertEqual(first, second)

            with tempfile.TemporaryDirectory() as output_directory:
                output_file = Path(output_directory) / "report.json"
                stdout = io.StringIO()
                with redirect_stdout(stdout):
                    exit_code = main(
                        [
                            "scan",
                            str(root),
                            "--format",
                            "json",
                            "--output",
                            str(output_file),
                            "--fail-on",
                            "critical",
                        ]
                    )
                self.assertEqual(exit_code, 0)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(
                    json.loads(output_file.read_text()),
                    json.loads(render_json(scan_repository(root))),
                )

    def test_invalid_path_is_a_usage_error_and_version_is_available(self) -> None:
        errors = io.StringIO()
        with redirect_stderr(errors):
            exit_code = main(["scan", "/path/that/does/not/exist"])
        self.assertEqual(exit_code, 2)
        self.assertIn("input error", errors.getvalue())

        version = io.StringIO()
        with redirect_stdout(version):
            version_exit = main(["--version"])
        self.assertEqual(version_exit, 0)
        self.assertEqual(version.getvalue(), f"worksthere {__version__}\n")

    def test_verify_preview_requires_approval_without_execution_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "pyproject.toml").write_text(
                "[project]\nname='fixture'\nversion='0.1.0'\n", encoding="utf-8"
            )
            (root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            receipt_path = root / ".worksthere/receipt.json"
            output = io.StringIO()
            plan_output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(plan_output):
                exit_code = main(
                    [
                        "verify",
                        str(root),
                        "--backend",
                        "docker",
                        "--format",
                        "json",
                        "--receipt",
                        str(receipt_path),
                        "--fail-on",
                        "critical",
                    ]
                )
            self.assertEqual(exit_code, 1)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload["summary"]["verification_status"], "not_verified")
            self.assertEqual(payload["summary"]["workflow_state"], "plan_only")
            self.assertEqual(payload["verification_runs"], [])
            self.assertIsNone(payload["summary"]["score_summary"]["verified_score"])
            self.assertIsNone(payload["summary"]["score_summary"]["verified_denominator"])
            self.assertFalse(receipt_path.exists())
            self.assertIn("PREVIEW", plan_output.getvalue())
            self.assertIn("approval    required", plan_output.getvalue())
            self.assertIn("uv sync --locked", plan_output.getvalue())
            self.assertNotIn("GET STARTED", output.getvalue())

    def test_experiment_requires_approval_and_keeps_json_clean(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "pyproject.toml").write_text(
                "[project]\nname='fixture'\nversion='0.1.0'\n", encoding="utf-8"
            )
            (root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            (root / "tests").mkdir()
            (root / "tests" / "test_sample.py").write_text(
                "def test_sample(): pass\n", encoding="utf-8"
            )
            output = io.StringIO()
            errors = io.StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                exit_code = main(
                    [
                        "experiment",
                        str(root),
                        "--profile",
                        "python-uv",
                        "--backend",
                        "docker",
                        "--format",
                        "json",
                    ]
                )

            payload = json.loads(output.getvalue())
            self.assertEqual(exit_code, 1)
            self.assertEqual(payload["summary"]["experiment_status"], "plan_only")
            self.assertEqual(payload["summary"]["verification_status"], "not_verified")
            self.assertEqual(payload["summary"]["experiment_runs_passed"], 0)
            self.assertEqual(payload["summary"]["experiment_runs_failed"], 0)
            self.assertFalse(payload["summary"]["reproducibility_established"])
            self.assertEqual(payload["summary"]["experiment_exit_code"], 1)
            self.assertEqual(payload["verification_runs"], [])
            self.assertNotIn("GET STARTED", output.getvalue())
            self.assertIn("PREVIEW  2 independent runs", errors.getvalue())
            self.assertIn("approval    required", errors.getvalue())

    def test_experiment_rejects_invalid_artifact_before_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            (root / "pyproject.toml").write_text(
                "[project]\nname='fixture'\nversion='0.1.0'\n", encoding="utf-8"
            )
            (root / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            errors = io.StringIO()
            with redirect_stderr(errors):
                exit_code = main(
                    [
                        "experiment",
                        str(root),
                        "--profile",
                        "python-uv",
                        "--backend",
                        "docker",
                        "--artifact",
                        "../outside.txt",
                        "--approve",
                    ]
                )

            self.assertEqual(exit_code, 2)
            self.assertIn("input error", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
