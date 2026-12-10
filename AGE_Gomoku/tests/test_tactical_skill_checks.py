"""Check that the revised cards attach independent candidate facts without forcing the final move."""

import unittest
from pathlib import Path

from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
from benchmarks.puzzles.skill_experiment import select_puzzles
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient
from src.skills.loader import SkillLibrary
from src.skills.router import SkillRouter


class TestTacticalSkillChecks(unittest.TestCase):
    def test_both_skill_modes_improve_candidate_review_and_none_stays_unchanged(self):
        library = SkillLibrary(str(Path(__file__).resolve().parents[1] / "src/skills/library_tactical_v3"))
        cases = {
            "gp4_diagonal_pressure_01": ("diagonal_awareness", "check_diagonal_lines"),
            "gp4_tempo_counterplay_01": ("tempo_control", "check_counterplay"),
        }
        for puzzle in select_puzzles("dev", puzzle_ids=list(cases), benchmark="v4"):
            skill, check = cases[puzzle.puzzle_id]
            board = replay_board(puzzle.moves)
            options = board_candidates(board)
            decoy = next(move for move in options if move not in puzzle.best_moves)
            before = [column[:] for column in board.get_state()]
            for mode in ("none", "all", "dynamic"):
                with self.subTest(puzzle=puzzle.puzzle_id, mode=mode):
                    prompts = []

                    def reply(system, user, schema, reflect):
                        prompts.append(user)
                        if "candidates" in schema["properties"]:
                            return {"candidates": [decoy], "analysis": "initial candidate"}
                        return {"final_move": decoy, "rationale": "model chooses the decoy"}

                    engine = GomokuHarnessEngine(
                        LLMClient(mock_mode=True, mock_handler=reply), skill_router=SkillRouter(library, mode),
                        enable_safety_gate=False,
                    )
                    result, trace = engine.choose_move_for_objective(board, options, puzzle.objective)
                    self.assertEqual(result, decoy)
                    self.assertEqual(board.get_state(), before)
                    if mode == "none":
                        self.assertEqual(trace.skill_candidate_checks, [])
                        self.assertNotIn("Skill checks found", prompts[0])
                        continue
                    self.assertIn(skill, trace.active_skills)
                    self.assertEqual(trace.skill_candidate_checks, [check])
                    self.assertTrue(set(puzzle.best_moves) & set(trace.proposed_moves))
                    self.assertTrue(set(trace.skill_checked_candidates) <= set(puzzle.best_moves))
                    self.assertTrue(all("Skill checks found" in prompt for prompt in prompts))
