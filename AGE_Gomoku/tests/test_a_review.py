"""A module regression tests: context replay and evidence-bound Call 2.

These are offline contract tests, not evidence of stronger real-LLM play.
"""
import os
import unittest
from unittest.mock import patch

from src.common.board_utils import FastBoard
from src.common.schemas import SkillInjection, MemoryHint
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.core.tools import safety_gate_check


class TestAReview(unittest.TestCase):
    def make_engine(self, handler, **kwargs):
        return GomokuHarnessEngine(
            LLMClient(mock_mode=True, mock_handler=handler),
            enable_fast_path=False, **kwargs
        )

    def test_baseline_defaults_preserved(self):
        with patch.dict(os.environ, {
            "GOMOKU_A_CONTEXT_REPLAY": "0",
            "GOMOKU_A_EVIDENCE_BOUND": "0",
        }):
            prompts = []
            def handler(system, user, schema, reflect):
                prompts.append(user)
                if "candidates" in schema["properties"]:
                    return {"candidates": ["G7", "I7", "G8"], "analysis": "proposal"}
                return {"final_move": "I8", "rationale": "alternative"}
            engine = self.make_engine(handler, enable_safety_gate=False)
            move, trace = engine.choose_move(FastBoard.from_move_labels(["H8", "H7"]))
            self.assertEqual(move, "I8")
            self.assertNotIn(move, trace.simulation_table)
            self.assertNotIn("Shared decision context:", prompts[1])
            self.assertNotIn("Board (2D ASCII", prompts[1])

    def test_context_replay_preserves_plugins_and_board(self):
        prompts = []
        def handler(system, user, schema, reflect):
            prompts.append(user)
            if "candidates" in schema["properties"]:
                return {"candidates": ["G7", "I7", "G8"], "analysis": "proposal"}
            return {"final_move": "G7", "rationale": "reviewed"}
        engine = self.make_engine(
            handler, enable_safety_gate=False,
            enable_context_replay=True, enable_evidence_bound=False,
            skill_router=lambda ctx: SkillInjection(selected_ids=["test_skill"], prompt_text="SKILL_SENTINEL"),
            memory_store=lambda ctx: MemoryHint(matched_case_ids=["test_memory"], prompt_text="MEMORY_SENTINEL"),
        )
        move, trace = engine.choose_move(FastBoard.from_move_labels(["H8", "H7"]))
        self.assertEqual(trace.api_calls, 2)
        for term in ("Board (2D ASCII", "4-Direction 1D Ray Views", "Objective Threat Summary",
                     "SKILL_SENTINEL", "MEMORY_SENTINEL"):
            self.assertIn(term, prompts[1])
        self.assertNotIn("Task (Step 1 - Candidate Proposal)", prompts[1])
        self.assertIn("Task (Step 2 - Final Decision)", prompts[1])

    def test_evidence_bound_rejects_unreviewed_response(self):
        schemas = []
        def handler(system, user, schema, reflect):
            schemas.append(schema)
            if "candidates" in schema["properties"]:
                return {"candidates": ["G7", "I7", "G8"], "analysis": "proposal"}
            return {"final_move": "I8", "rationale": "unreviewed"}
        engine = self.make_engine(
            handler, enable_safety_gate=False,
            enable_context_replay=False, enable_evidence_bound=True,
        )
        board = FastBoard.from_move_labels(["H8", "H7"])
        before = (board.get_state(), list(board.moves), board.now_playing, board.winner)
        move, trace = engine.choose_move(board)
        self.assertEqual(trace.model_selected_move, "I8")
        self.assertNotIn("I8", schemas[1]["properties"]["final_move"]["enum"])
        self.assertIn(move, trace.simulation_table)
        self.assertIn("Evidence-bound fallback", trace.rationale)
        self.assertEqual(trace.api_calls, 2)
        self.assertEqual(before, (board.get_state(), list(board.moves), board.now_playing, board.winner))

    def test_valid_reviewed_model_choice_is_preserved(self):
        def handler(system, user, schema, reflect):
            if "candidates" in schema["properties"]:
                return {"candidates": ["G7", "I7", "G8"], "analysis": "proposal"}
            return {"final_move": "I7", "rationale": "chosen by model"}
        engine = self.make_engine(
            handler, enable_safety_gate=False,
            enable_context_replay=True, enable_evidence_bound=True,
        )
        move, trace = engine.choose_move(FastBoard.from_move_labels(["H8", "H7"]))
        self.assertEqual(move, "I7")
        self.assertEqual(trace.model_selected_move, move)
        self.assertEqual(trace.rationale, "chosen by model")

    def test_all_unsafe_proposals_get_defensive_alternative(self):
        board = FastBoard.from_move_labels(["A1", "F10", "A2", "G10", "C1", "H10"])
        bad = ["M13", "B2", "M12"]
        options = bad + ["E10", "I10"]
        self.assertTrue(all(not safety_gate_check(board, m)[0] for m in bad))
        def handler(system, user, schema, reflect):
            if "candidates" in schema["properties"]:
                return {"candidates": bad, "analysis": "three unsafe proposals"}
            allowed = schema["properties"]["final_move"]["enum"]
            defense = next(m for m in allowed if m not in bad)
            return {"final_move": defense, "rationale": "defend"}
        engine = self.make_engine(
            handler, enable_safety_gate=True,
            enable_context_replay=True, enable_evidence_bound=True,
        )
        move, trace = engine.choose_move(board, options)
        self.assertEqual(trace.model_proposed_moves, bad)
        self.assertEqual(len(trace.proposed_moves), 4)
        self.assertIn(move, {"E10", "I10"})
        self.assertIn(move, trace.simulation_table)
        self.assertTrue(safety_gate_check(board, move)[0])
        self.assertEqual(trace.api_calls, 2)

    def test_environment_flags_and_explicit_override(self):
        with patch.dict(os.environ, {
            "GOMOKU_A_CONTEXT_REPLAY": "1",
            "GOMOKU_A_EVIDENCE_BOUND": "1",
        }):
            client = LLMClient(mock_mode=True)
            engine = GomokuHarnessEngine(client)
            self.assertTrue(engine.enable_context_replay)
            self.assertTrue(engine.enable_evidence_bound)
            engine = GomokuHarnessEngine(client, enable_context_replay=False, enable_evidence_bound=False)
            self.assertFalse(engine.enable_context_replay)
            self.assertFalse(engine.enable_evidence_bound)


if __name__ == "__main__":
    unittest.main()
