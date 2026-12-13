"""Ablation design checks without model requests."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.tool_planning.compare_live import (
    MODEL, SYSTEM, Transport, final_prompt, normalize_final, normalize_proposal,
    paired_counts, proposal_prompt,
)
from src.tools.analysis import load_position


class TestToolAblation(unittest.TestCase):
    def setUp(self):
        self.board = load_position(["H8", "I8", "H9", "I9"])
        self.proposal = {"candidates": ["H10", "G8", "J8"], "analysis": "Compare three plans"}

    def test_no_tool_prompt_has_no_program_tactical_facts(self):
        user, schema = proposal_prompt(self.board, "Win the game")
        for secret_fact in ("heuristic_score", "focus_candidates", "my_win_moves", "best_moves"):
            self.assertNotIn(secret_fact, user)
        self.assertEqual(len(schema["properties"]["candidates"]["items"]["enum"]), 221)

    def test_final_prompts_differ_only_in_evidence_block(self):
        evidence = {"H10": {"external_search": {"root_score": 10}}}
        no, ns = final_prompt(self.board, "Win", self.proposal, None)
        yes, ys = final_prompt(self.board, "Win", self.proposal, evidence)
        self.assertEqual(ns, ys)
        self.assertEqual(no.replace("Candidate evidence:\nnull", "Candidate evidence:\nEVIDENCE"),
                         yes.replace("Candidate evidence:\n" + json.dumps(evidence, sort_keys=True),
                                     "Candidate evidence:\nEVIDENCE"))

    def test_invalid_proposals_and_untested_final_are_not_silently_repaired(self):
        for options in (["H8"], ["H10", "h10"], ["P1"]):
            with self.assertRaises(ValueError):
                normalize_proposal({"candidates": options}, self.board)
        with self.assertRaises(ValueError):
            normalize_final({"final_move": "A1"}, self.proposal["candidates"])

    def test_paired_gains_and_losses_preserve_repetitions_and_errors(self):
        rows = [{"status": "complete", "puzzle_id": "p", "rows": [
            {"repetition": 1, "arm": "no_tools", "exact_hit": False, "move": "G8"},
            {"repetition": 1, "arm": "rapfi_tools", "exact_hit": True, "move": "H10"},
            {"repetition": 2, "arm": "no_tools", "exact_hit": True, "move": "H10"},
            {"repetition": 2, "arm": "rapfi_tools", "exact_hit": False, "move": "G8"}]},
            {"status": "failed", "puzzle_id": "failed"}]
        counts = paired_counts(rows)
        self.assertEqual(counts["paired_decisions"], 2)
        self.assertEqual(counts["tool_gains"], 1)
        self.assertEqual(counts["tool_losses"], 1)

    def test_transport_preserves_model_and_never_serializes_auth_header(self):
        response = {"model": MODEL, "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                    "choices": [{"message": {"content": '{"final_move":"H10"}'}, "finish_reason": "stop"}]}
        with tempfile.TemporaryDirectory() as folder:
            with patch("benchmarks.memory.online_sol.key", return_value="unit-placeholder"), \
                 patch("benchmarks.tool_planning.compare_live.urlopen",
                       return_value=io.BytesIO(json.dumps(response).encode())):
                obj, _ = Transport(Path(folder)).request("prompt", {}, "unit")
            self.assertEqual(obj["final_move"], "H10")
            logged = (Path(folder) / "calls/unit.json").read_text()
            self.assertNotIn("unit-placeholder", logged)
            self.assertNotIn("Authorization", logged)
            record = json.loads(logged)
            self.assertEqual(record["request"]["model"], MODEL)
            self.assertEqual(record["request"]["messages"][0]["content"], SYSTEM)
            self.assertEqual(record["request"]["thinking"], {"type": "disabled"})


if __name__ == "__main__":
    unittest.main()
