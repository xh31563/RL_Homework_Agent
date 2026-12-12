"""Behavioral checks for transferred memory instructions and applicability.

Author: Member C / memory enhancement.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.board_utils import label
from src.common.schemas import BoardContext, MemoryCase, ThreatSummary
from src.memory.rendering import render_lesson
from src.memory.store import EpisodicMemoryStore
from src.memory.symmetry_d4 import canonicalize_patch, extract_patch, transform_local_coord
from src.memory.validation import verify_advice
from src.common.schemas import MemoryHint
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.memory.lessons import conditional_lessons
from dataclasses import replace


def transferred(sym=0):
    pattern = [((-1, -1), 1), ((0, 0), 1), ((1, 1), 1), ((-1, 1), -1), ((0, -2), -1)]
    old = [[0] * 15 for _ in range(15)]
    new = [[0] * 15 for _ in range(15)]
    for (dx, dy), color in pattern:
        old[4 + dx][4 + dy] = color
        tx, ty = transform_local_coord(dx, dy, sym)
        new[10 + tx][10 + ty] = color
    key, transform = canonicalize_patch(extract_patch(old, (4, 4), -1, 9))
    case = MemoryCase("transfer", "source-only", 6, key, 9,
                      ["missed_block_open_three", "urgent_defense"],
                      transform_local_coord(2, -1, transform), transform_local_coord(2, 2, transform),
                      "Played G4 instead of G7.", "Consider G7 on the original left axis.")
    bad_offset = transform_local_coord(2, -1, sym)
    good_offset = transform_local_coord(2, 2, sym)
    bad = label((10 + bad_offset[0], 10 + bad_offset[1]))
    good = label((10 + good_offset[0], 10 + good_offset[1]))
    ctx = BoardContext(15, new, [], -1, "K11", [bad, good], [good], "", "",
                       ThreatSummary(opp_open_fours=[good], phase="urgent_defense"))
    return case, ctx, bad, good


class TestTransferredInstructions(unittest.TestCase):
    def test_all_eight_transforms_render_current_actions_without_old_coordinates(self):
        for sym in range(8):
            with self.subTest(sym=sym):
                case, ctx, bad, good = transferred(sym)
                store = EpisodicMemoryStore()
                store.add_cases([case])
                hint = store.retrieve(ctx)
                self.assertIn("AVOID " + bad, hint.prompt_text)
                self.assertIn("CONSIDER " + good, hint.prompt_text)
                self.assertNotIn("G4", hint.prompt_text)
                self.assertNotIn("G7", hint.prompt_text)

    def test_current_candidate_restriction_is_respected(self):
        case, ctx, bad, good = transferred()
        ctx.candidates = [bad]
        store = EpisodicMemoryStore()
        store.add_cases([case])
        hint = store.retrieve(ctx)
        self.assertIn("AVOID " + bad, hint.prompt_text)
        self.assertNotIn(good, hint.prompt_text)

    def test_no_action_in_current_pool_abstains(self):
        case, ctx, _, _ = transferred()
        ctx.candidates = ["A1"]
        store = EpisodicMemoryStore()
        store.add_cases([case])
        hint = store.retrieve(ctx)
        self.assertEqual(hint.matched_case_ids, [])
        self.assertEqual(hint.prompt_text, "")

    def test_unstructured_spatial_prose_is_not_blindly_rewritten(self):
        case, _, _, _ = transferred()
        case.threat_tags = []
        reason, rule = render_lesson(case, "M10", "M13")
        self.assertNotIn("G4", reason)
        self.assertNotIn("G7", reason + rule)
        self.assertNotIn("left", rule)

    def test_persisted_source_prose_is_unchanged(self):
        case, ctx, _, _ = transferred()
        original = case.to_dict()
        store = EpisodicMemoryStore()
        store.add_cases([case])
        store.retrieve(ctx)
        self.assertEqual(case.to_dict(), original)


class TestCurrentApplicability(unittest.TestCase):
    def test_local_match_without_current_threat_abstains(self):
        case, ctx, _, _ = transferred()
        ctx.threats = ThreatSummary(phase="midgame")
        store = EpisodicMemoryStore(verify_current=True)
        store.add_cases([case])
        self.assertEqual(store.retrieve(ctx).matched_case_ids, [])
        self.assertTrue(store.last_diagnostics["rejected"][0]["reason"].startswith("missing_current_condition"))

    def test_immediate_win_cannot_be_overridden_by_old_defensive_lesson(self):
        case, ctx, bad, good = transferred()
        ctx.threats.my_win_moves = ["A1"]
        result = verify_advice(ctx, case, bad, good, {})
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "current_immediate_win_has_priority")

    def test_bounded_evidence_does_not_claim_full_game_proof(self):
        case, ctx, bad, good = transferred()
        result = verify_advice(ctx, case, bad, good, {})
        self.assertTrue(result["accepted"])
        self.assertIn("not_full_game_proof", result["evidence"]["scope"])
        self.assertEqual(result["better"], good)

    def test_source_and_query_board_are_not_mutated_by_verification(self):
        case, ctx, bad, good = transferred()
        before = [col[:] for col in ctx.board_matrix]
        source = case.to_dict()
        verify_advice(ctx, case, bad, good, {})
        self.assertEqual(ctx.board_matrix, before)
        self.assertEqual(case.to_dict(), source)


class TestFinalDecisionMemory(unittest.TestCase):
    def test_final_prompt_contains_current_memory_and_simulation(self):
        _, ctx, _, good = transferred()
        engine = GomokuHarnessEngine(LLMClient(mock_mode=True))
        hint = MemoryHint(["source_case"], ["CONSIDER " + good], "CONSIDER " + good + "; bounded check")
        prompt = engine._build_call2_prompt(ctx, 6, [good], "proposal", {good: {"legal": True}}, memory_hint=hint)
        self.assertIn(hint.prompt_text, prompt)
        self.assertIn("Objective Counterfactual Simulation Evidence", prompt)
        self.assertIn("not a forced move", prompt)

    def test_empty_memory_does_not_change_final_prompt(self):
        _, ctx, _, good = transferred()
        engine = GomokuHarnessEngine(LLMClient(mock_mode=True))
        baseline = engine._build_call2_prompt(ctx, 6, [good], "proposal", {})
        empty = engine._build_call2_prompt(ctx, 6, [good], "proposal", {}, memory_hint=MemoryHint())
        self.assertEqual(baseline, empty)

    def test_two_independent_model_calls_both_receive_memory(self):
        from src.common.board_utils import FastBoard, xy
        seen = []

        def handler(system, user, schema, reflect):
            seen.append(user)
            props = schema["properties"]
            if "candidates" in props:
                return {"candidates": props["candidates"]["items"]["enum"][:3], "analysis": "check candidates"}
            return {"final_move": props["final_move"]["enum"][0], "rationale": "choose"}

        class Memory:
            def retrieve(self, ctx):
                return MemoryHint(["unit_case"], ["unit_memory_fact"], "unit_memory_fact")

        board = FastBoard()
        for move in ["H8", "I8", "H9", "I9"]:
            board.play_stone(xy(move))
        engine = GomokuHarnessEngine(LLMClient(mock_mode=True, mock_handler=handler),
                                     memory_store=Memory(), enable_safety_gate=False)
        engine.choose_move(board)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all("unit_memory_fact" in prompt for prompt in seen))


class TestConditionalLessonRetrieval(unittest.TestCase):
    def test_unrelated_geometry_reuses_condition_without_old_action_coordinates(self):
        case, ctx, _, _ = transferred()
        independent = replace(case, case_id="other_case", game_id="independent_game")
        case.canonical_key = "M" * 81
        independent.canonical_key = "O" * 81
        store = EpisodicMemoryStore()
        store.add_cases([case, independent])
        hint = store.retrieve_verified(ctx)
        self.assertTrue(hint.matched_case_ids)
        self.assertEqual(store.last_diagnostics["retrieval_kind"], "conditional_lesson")
        self.assertIn("no geometric case match", hint.prompt_text)
        self.assertNotIn("G4", hint.prompt_text)
        self.assertNotIn("G7", hint.prompt_text)
        self.assertNotIn("CONSIDER", hint.prompt_text)

    def test_generic_phase_without_specific_tactical_condition_does_not_match(self):
        case, ctx, _, _ = transferred()
        ctx.threats = ThreatSummary(phase="urgent_defense")
        hint, _ = conditional_lessons(ctx, [case, replace(case, game_id="independent")])
        self.assertFalse(hint.matched_case_ids)

    def test_repeated_cases_from_one_game_do_not_fake_independent_support(self):
        case, ctx, _, _ = transferred()
        hint, _ = conditional_lessons(ctx, [case, replace(case, case_id="same_game_other_turn", turn=8)])
        self.assertFalse(hint.matched_case_ids)

    def test_empty_library_or_inapplicable_condition_abstains(self):
        case, ctx, _, _ = transferred()
        self.assertFalse(conditional_lessons(ctx, [])[0].matched_case_ids)
        case.threat_tags = ["missed_win"]
        self.assertFalse(conditional_lessons(ctx, [case, replace(case, game_id="other")])[0].matched_case_ids)


if __name__ == "__main__":
    unittest.main()
