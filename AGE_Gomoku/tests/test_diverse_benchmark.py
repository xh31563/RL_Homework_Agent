"""Verify v4 case provenance, score boundaries and prompt wiring."""

import json
import unittest
from collections import Counter

from benchmarks.puzzles.build_diverse_benchmark import QUOTAS, answers, matrix_key
from benchmarks.puzzles.puzzle_runner import board_candidates, evaluate_puzzles, find_fork_points, replay_board
from benchmarks.puzzles.skill_experiment import BENCHMARKS, select_puzzles
from src.core.engine import GomokuHarnessEngine
from src.core.forcing import point, prove_forcing_moves
from src.core.llm_client import LLMClient
from src.core.perception import build_board_context
from src.skills.router import SkillRouter


class TestDiverseBenchmark(unittest.TestCase):
    def test_main_suite_cannot_receive_forced_win_overrides(self):
        suite = json.loads(BENCHMARKS["v4"].read_text(encoding="utf-8"))["puzzles"]
        main = [case for case in suite if case["split"] != "regression"]
        self.assertEqual(len(suite), 50)
        self.assertEqual(len({case["source"]["game_id"] for case in suite}), 50)
        self.assertEqual(len({matrix_key(case["moves"]) for case in suite}), 50)
        self.assertEqual(Counter(case["category"] for case in main), QUOTAS)
        self.assertEqual(len(select_puzzles("regression", benchmark="v4")), 6)
        self.assertGreaterEqual(sum(case["heuristic_first"] not in case["best_moves"] for case in main), 8)
        self.assertGreaterEqual(sum(case["category"] == "urgent_defense"
                                    and case["heuristic_first"] not in case["best_moves"] for case in main), 2)
        for case in main:
            with self.subTest(puzzle=case["puzzle_id"]):
                board = replay_board(case["moves"])
                options = board_candidates(board)
                self.assertFalse(prove_forcing_moves(case["moves"], options))
                self.assertIn(case["source"]["played_move"], case["best_moves"])
                self.assertLessEqual(set(case["best_moves"]), set(options))
                if case["category"] == "urgent_defense":
                    context = build_board_context(board, allowed_options=options, radius=2)
                    self.assertIn("urgent_defense", SkillRouter(mode="dynamic").route(context).selected_ids)
                    continue
                matrix, side = board.get_state(), board.now_playing
                black = sum(point(move) for move in case["moves"][::2])
                white = sum(point(move) for move in case["moves"][1::2])
                own, other = (black, white) if side == 1 else (white, black)
                self.assertEqual(case["best_moves"], answers(
                    matrix, options, side, own, other, case["category"], find_fork_points(matrix, -side),
                ))

    def test_engine_receives_same_annotated_objective_on_both_calls(self):
        puzzle, = select_puzzles("smoke", benchmark="v4")
        sent = []

        def reply(system, user, schema, reflect):
            sent.append(user)
            if "candidates" in schema["properties"]:
                return {"candidates": puzzle.best_moves[:2], "analysis": "check the threat"}
            return {"final_move": puzzle.best_moves[0], "rationale": "best response"}

        engine = GomokuHarnessEngine(
            LLMClient(mock_mode=True, mock_handler=reply),
            skill_router=SkillRouter(), enable_safety_gate=False, enable_forcing_proof=True,
        )
        row, = evaluate_puzzles(engine, puzzles=[puzzle])["results"]
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(puzzle.objective in prompt for prompt in sent))
        self.assertEqual(row["active_skills"].count("urgent_defense"), 1)
        self.assertIsNone(row["forcing_guard_move"])
