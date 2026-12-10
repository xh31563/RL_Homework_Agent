"""Regression tests for Member B's experiment entry points."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import run
from benchmarks.puzzles.skill_experiment import select_puzzles


class TestSkillExperiment(unittest.TestCase):
    def test_splits_are_disjoint_and_cover_the_suite(self):
        dev, holdout, all_ids = [
            {puzzle.puzzle_id for puzzle in select_puzzles(split)}
            for split in ("dev", "holdout", "all")
        ]
        self.assertEqual((len(dev), len(holdout)), (20, 10))
        self.assertFalse(dev & holdout)
        self.assertEqual(dev | holdout, all_ids)
        self.assertEqual([p.puzzle_id for p in select_puzzles("smoke")], ["fork_01"])

    def test_mock_comparison_pairs_puzzle_and_records_skill_and_trace(self):
        with tempfile.TemporaryDirectory() as parent, redirect_stdout(io.StringIO()):
            args = ["--mode", "skill-compare", "--mock", "--puzzle-split", "smoke", "--output-dir", parent]
            self.assertEqual(run.main(args), 0)
            self.assertEqual(run.main(args), 0)
            folders = list(Path(parent).iterdir())
            self.assertEqual(len(folders), 2)
            comparison = json.loads((folders[0] / "comparison.json").read_text(encoding="utf-8"))
            puzzle, = comparison["puzzles"]
            self.assertEqual(puzzle["puzzle_id"], "fork_01")
            self.assertTrue(puzzle["comparable"])
            for mode, skill_count in (("none", 0), ("all", 6), ("dynamic", 2)):
                self.assertEqual(len(puzzle["modes"][mode]["active_skills"]), skill_count)
            report = json.loads((folders[0] / "puzzle_report_dynamic.json").read_text(encoding="utf-8"))
            self.assertFalse(report["experiment"]["memory_enabled"])
            row, = report["results"]
            self.assertTrue(row["skill_routing_reason"])
            self.assertTrue(row["model_proposed_moves"])
            self.assertTrue(row["token_usage_estimated"])

    def test_online_configuration_error_happens_before_output_creation(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            output = Path(directory) / "results"
            stderr = io.StringIO()
            with patch.object(run, "ROOT", Path(directory)), redirect_stderr(stderr):
                status = run.main(["--mode", "skill-compare", "--output-dir", str(output)])
            self.assertEqual(status, 2)
            self.assertIn("Missing API configuration", stderr.getvalue())
            self.assertFalse(output.exists())

    def test_failed_request_is_separate_from_wrong_answer_and_fast_path(self):
        env = {"GOMOKU_BASE_URL": "https://test.invalid/v1", "GOMOKU_MODEL": "stub", "GOMOKU_API_KEY": "test-key"}
        error = HTTPError("https://test.invalid/v1/chat/completions", 401, "Unauthorized", {}, None)
        with tempfile.TemporaryDirectory() as parent, patch.dict(os.environ, env, clear=True):
            args = [
                "--mode", "puzzle", "--no-memory", "--output-dir", parent,
                "--puzzle-id", "diag_01", "--puzzle-id", "fork_01",
            ]
            with patch("src.core.llm_client.urlopen", side_effect=error) as request, redirect_stdout(io.StringIO()):
                self.assertEqual(run.main(args), 1)
            self.assertEqual(request.call_count, 1)
            folder, = Path(parent).iterdir()
            raw = (folder / "puzzle_report_dynamic.json").read_text(encoding="utf-8")
            report = json.loads(raw)
            summary = report["experiment_summary"]
            self.assertEqual((summary["completed"], summary["fast_path_puzzles"], summary["api_errors"]), (1, 1, 1))
            self.assertEqual(summary["model_wrong"], 0)
            self.assertEqual(report["accuracy"], 1.0)
            self.assertEqual(report["failed_puzzles"], [])
            solved, failed = report["results"]
            self.assertEqual(solved["decision_path"], "fast_path")
            self.assertEqual(failed["decision_path"], "api_error")
            self.assertEqual(failed["outcome"], "error")
            self.assertIn("HTTP 401", failed["error"])
            self.assertNotIn("test-key", raw)


if __name__ == "__main__":
    unittest.main()
