"""Prevent perspective inversion and metadata leakage in the decision view."""
import copy
from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.tools.evidence import decision_view
from benchmarks.tool_planning.compare_a_mcp import attach_evidence
from benchmarks.tool_planning.repair_evidence import citation_check


def packet(side=1):
    return {"position_id": "unit", "side": side, "budget": {"nodes": 10000},
            "candidates": {
                "G13": {"score_delta": 888, "external_search": {
                    "status": "searched", "root_score": 150, "engine_side_score": -150,
                    "nodes_used": 52, "principal_variation": ["G13", "H12"], "opponent_best_reply": "H12"}},
                "K9": {"score_delta": 999, "external_search": {
                    "status": "searched", "root_score": 29988, "engine_side_score": -29988,
                    "nodes_used": 267, "principal_variation": ["K9", "H12"], "opponent_best_reply": "H12"}}}}


class TestEvidenceView(unittest.TestCase):
    def test_white_scores_are_not_inverted_and_order_is_not_changed(self):
        result = decision_view(packet(-1))
        self.assertEqual(result["side"], -1)
        self.assertEqual(list(result["candidates"]), ["G13", "K9"])
        self.assertEqual(result["candidates"]["K9"]["score_for_current_player"], 29988)
        prompt = attach_evidence("A prompt", result)
        self.assertIn("Rapfi score for White O", prompt)
        self.assertIn("| K9 | +29988 |", prompt)

    def test_diagnostic_fields_are_hidden_from_model_view(self):
        compact = json.dumps(decision_view(packet()))
        for key in ("engine_side_score", "nodes_used", "principal_variation", "score_delta", "budget"):
            self.assertNotIn(key, compact)

    def test_source_audit_packet_is_not_mutated(self):
        original = packet()
        before = copy.deepcopy(original)
        decision_view(original)
        self.assertEqual(original, before)

    def test_invalid_scores_fail_instead_of_silently_fabricating_a_value(self):
        for score in (None, float("nan"), float("inf"), True):
            value = packet()
            value["candidates"]["K9"]["external_search"]["root_score"] = score
            with self.subTest(score=score), self.assertRaises(ValueError):
                decision_view(value)

    def test_immediate_outcome_uses_original_side(self):
        for side in (1, -1):
            value = packet(side)
            value["candidates"] = {"A1": {"external_search": {
                "status": "opponent_win_in_one_verified_locally", "root_score": None,
                "terminal_winner": -side, "opponent_best_reply": "A2"}}}
            view = decision_view(value)
            self.assertEqual(view["candidates"]["A1"]["verified_immediate_outcome"], "loss")

    def test_score_citation_detects_wrong_sign_without_forcing_a_move(self):
        compact = decision_view(packet())
        self.assertTrue(citation_check({"final_move": "K9", "rationale": "selected_score=+29988; objective checked"}, compact)["valid"])
        self.assertFalse(citation_check({"final_move": "K9", "rationale": "selected_score=-29988"}, compact)["valid"])
        self.assertTrue(citation_check({"final_move": "G13", "rationale": "selected_score=+150; choose for task"}, compact)["valid"])
        self.assertFalse(citation_check({"final_move": "K9", "rationale": "I choose K9"}, compact)["valid"])

    def test_local_backend_requires_explicit_supported_view(self):
        with self.assertRaisesRegex(ValueError, "requires Rapfi"):
            decision_view({"position_id": "unit", "side": 1, "candidates": {"H8": {"score_delta": 42}}})


if __name__ == "__main__":
    unittest.main()
