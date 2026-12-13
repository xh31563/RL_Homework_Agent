"""Regression tests for options, actual task predicates and model boundaries."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.tools.analysis import AnalysisService, RapfiCandidateAnalyzer, load_position, position_id
from src.tools.evidence import decision_view
from src.tools.objectives import ObjectiveSpec, allowed_options, parse_objective, prepare_candidates, verify_objective
from src.tools.planning import objective_engine_class, ObjectiveSelectionError

DIAGONAL = ["H8", "F8", "G8", "G9", "H7", "F9", "I9", "H9", "I8", "G7", "E9", "J8"]
TEMPO = ["H8", "I9", "H9", "H10", "I8", "G10", "J9", "G11", "J8", "F12", "E13", "G8", "K8", "L8", "G9"]


class TestObjectivePlanning(unittest.TestCase):
    def test_default_is_course_radius_and_exact_caller_options_take_precedence(self):
        board = load_position(["H8"])
        self.assertNotIn("F8", allowed_options(board))
        self.assertIn("G8", allowed_options(board))
        self.assertEqual(allowed_options(board, ["f8"]), ["F8"])
        for options in ([], ["H8"], ["G8", "g8"], ["P1"]):
            with self.subTest(options=options), self.assertRaises(ValueError):
                allowed_options(board, options)

    def test_unsupported_objective_and_negated_text_do_not_pass(self):
        board = load_position(DIAGONAL)
        for text in ("Choose a good move", "Do not create exactly one open three on a diagonal"):
            result = verify_objective(board, ["G6"], text)
            self.assertEqual(result["status"], "unsupported")
            self.assertIsNone(result["candidates"]["G6"]["satisfies"])
        for kind, plies in (("bad", 5), ("defend_vcf", True), ("defend_vcf", 8)):
            with self.assertRaises(ValueError):
                ObjectiveSpec(kind, plies)

    def test_vertical_three_is_not_diagonal_even_with_a_higher_score(self):
        board = load_position(DIAGONAL)
        snapshot = copy.deepcopy(board.__dict__)
        result = verify_objective(board, ["G6", "I6"], ObjectiveSpec("diagonal_three", 5))
        self.assertTrue(result["candidates"]["G6"]["satisfies"])
        self.assertFalse(result["candidates"]["I6"]["satisfies"])
        self.assertEqual(result["candidates"]["I6"]["open_three_axes"], ["column"])
        self.assertEqual(snapshot, board.__dict__)

    def test_counterplay_is_a_conjunction_and_reports_remaining_forks(self):
        board = load_position(TEMPO)
        result = verify_objective(board, ["J6", "F10", "I10"], ObjectiveSpec("counterplay", 5))
        self.assertEqual(result["qualifying_moves"], ["F10"])
        self.assertEqual(result["candidates"]["J6"]["open_three_axes"], [])
        self.assertIn("J6", result["candidates"]["I10"]["opponent_remaining_original_fork_points"])

    def test_vcf_counterexample_and_side_orientation(self):
        # White threatens two horizontal win points; irrelevant Black move loses.
        board = load_position(["O15", "H8", "M15", "I8", "K15", "J8", "I15", "K8"])
        result = verify_objective(board, ["H14"], ObjectiveSpec("defend_vcf", 5))
        facts = result["candidates"]["H14"]
        self.assertFalse(facts["satisfies"])
        self.assertTrue(facts["opponent_vcf_lines"])
        for line in facts["opponent_vcf_lines"].values():
            trial = load_position(["O15", "H8", "M15", "I8", "K15", "J8", "I15", "K8", "H14"] + line)
            self.assertEqual(trial.winner, -1)

    def test_missing_qualified_move_is_added_without_score_or_answers(self):
        board = load_position(DIAGONAL)
        plan = prepare_candidates(board, ["I6"], ["G6", "I6"], ObjectiveSpec("diagonal_three", 5))
        self.assertEqual(plan["candidates"], ["I6", "G6"])
        self.assertEqual(plan["added_candidates"], ["G6"])
        self.assertEqual(plan["candidate_sources"]["G6"], "objective_verifier")
        rejected = prepare_candidates(board, ["F5", "I6"], ["G6", "I6"], "unsupported")
        self.assertEqual(rejected["rejected_outside_options"], ["F5"])
        self.assertEqual(rejected["candidates"], ["I6"])

    def test_shortest_is_over_all_options_not_only_proposal(self):
        board = load_position(["A1", "O15", "B1", "M15", "C1", "K15", "D1", "I15"])
        result = prepare_candidates(board, ["A2"], ["A2", "E1"], ObjectiveSpec("shortest_vcf", 7))
        self.assertEqual(result["verification"]["qualifying_moves"], ["E1"])
        self.assertEqual(result["verification"]["candidates"]["E1"]["own_vcf_line"], ["E1"])

    def test_model_schema_filters_objective_but_no_automatic_argmax(self):
        class Planner:
            def plan(self, moves, proposed, options, objective):
                board = load_position(moves)
                plan = prepare_candidates(board, proposed, options, objective)
                packet = {"view": "decision", "position_id": position_id(board), "side": board.now_playing, "planning": {
                    "allowed_options": options, "objective_status": plan["verification"]["status"]},
                    "candidates": {m: {"score_for_current_player": 9999 if m == "I6" else 7,
                        "objective_check": plan["verification"]["candidates"][m]} for m in plan["candidates"]}}
                return packet, {"transport": "fake_for_boundary_test_only"}
        requests = []
        def reply(system, user, schema, reflect):
            requests.append(schema)
            if "candidates" in schema["properties"]:
                return {"candidates": ["I6", "G6"], "analysis": "propose two shapes"}
            self.assertEqual(schema["properties"]["final_move"]["enum"], ["G6"])
            self.assertIn('"satisfies": false', user)
            return {"final_move": "G6", "rationale": "verified diagonal, not highest estimate"}
        cls = objective_engine_class(GomokuHarnessEngine)
        engine = cls(LLMClient(mock_mode=True, mock_handler=reply), planner=Planner(),
                     enable_fast_path=False, enable_forcing_proof=False,
                     enable_memory=False, enable_skills=False, enable_safety_gate=False)
        board = load_position(DIAGONAL)
        move, trace = engine.choose_move(board, ["I6", "G6"], objective=ObjectiveSpec("diagonal_three", 5))
        self.assertEqual(move, "G6")
        self.assertEqual(trace.model_selected_move, move)
        self.assertEqual(len(requests), 2)
        # A model ignoring the final schema must fail, not become a fabricated hit.
        def invalid(system, user, schema, reflect):
            return {"candidates": ["I6", "G6"], "analysis": "test"} if "candidates" in schema["properties"] else {"final_move": "I6"}
        engine.llm_client = LLMClient(mock_mode=True, mock_handler=invalid)
        with self.assertRaises(ObjectiveSelectionError):
            engine.choose_move(board, ["I6", "G6"], objective=ObjectiveSpec("diagonal_three", 5))

    def test_malformed_or_stale_evidence_cannot_constrain_another_board(self):
        class StalePlanner:
            def plan(self, moves, proposed, options, objective):
                return {"view": "decision", "position_id": "wrong", "side": -1,
                        "planning": {"allowed_options": options}, "candidates": {"G6": {}}}, {}
        def reply(system, user, schema, reflect):
            return {"candidates": ["G6", "I6"], "analysis": "test"}
        engine = objective_engine_class(GomokuHarnessEngine)(
            LLMClient(mock_mode=True, mock_handler=reply), planner=StalePlanner(),
            enable_fast_path=False, enable_forcing_proof=False,
            enable_memory=False, enable_skills=False, enable_safety_gate=False)
        with self.assertRaisesRegex(ObjectiveSelectionError, "different position"):
            engine.choose_move(load_position(DIAGONAL), ["G6", "I6"], objective="test")

    def test_service_keeps_full_audit_and_single_perspective_projection(self):
        provider = Mock()
        provider.analyze.return_value = {"evaluation_available": True, "best_move": "O15",
            "lines": [{"eval": -90, "depth": 4, "totalnodes": 9, "bestline": ["O15"]}]}
        analyzer = RapfiCandidateAnalyzer(provider)
        full = AnalysisService(analyzer).plan_candidates(DIAGONAL, ["I6"], ["I6", "G6"], ObjectiveSpec("diagonal_three", 5))
        packet = decision_view(full)
        self.assertEqual(packet["candidates"]["G6"]["score_for_current_player"], 90)
        self.assertTrue(packet["candidates"]["G6"]["objective_check"]["satisfies"])
        self.assertNotIn("engine_side_score", json.dumps(packet))
        self.assertIn("engine_side_score", json.dumps(full))

    def test_empty_qualifying_set_is_explicit(self):
        plan = prepare_candidates(load_position(DIAGONAL), ["I6"], ["I6"], ObjectiveSpec("diagonal_three", 5))
        self.assertEqual(plan["verification"]["qualifying_moves"], [])
        self.assertFalse(plan["verification"]["candidates"]["I6"]["satisfies"])


if __name__ == "__main__":
    unittest.main()
