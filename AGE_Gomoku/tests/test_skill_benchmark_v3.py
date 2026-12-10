"""Review the public-game benchmark and reject the three known fork-chain mistakes."""

import json
import unittest
from collections import Counter

from benchmarks.puzzles.build_match_benchmark import archives, canonical_position
from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
from benchmarks.puzzles.skill_experiment import BENCHMARKS
from src.core.engine import GomokuHarnessEngine
from src.core.forcing import forcing_lines, point, prove_forcing_moves
from src.core.llm_client import LLMClient
from src.core.perception import build_board_context
from src.skills.router import SkillRouter


class TestSkillBenchmarkV3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = json.loads(BENCHMARKS["v2"].read_text(encoding="utf-8"))["puzzles"]
        cls.new = json.loads(BENCHMARKS["v3"].read_text(encoding="utf-8"))["puzzles"]

    def test_benchmark_provenance_and_urgent_skill(self):
        games = {source["game_id"]: (moves, source) for moves, source in archives()}
        old_ids = {case["source"]["game_id"] for case in self.old}
        self.assertEqual(len(self.new), 50)
        self.assertEqual(len({case["source"]["game_id"] for case in self.new}), 50)
        self.assertEqual({case["difficulty"] for case in self.new}, {"easy", "medium", "hard"})
        self.assertEqual(len({case["puzzle_id"] for case in self.new}), 50)
        self.assertTrue(all(case["source"]["game_id"] not in old_ids for case in self.new))
        positions = set()
        defense = 0
        router = SkillRouter(mode="dynamic")
        for case in self.new:
            with self.subTest(puzzle=case["puzzle_id"]):
                moves, origin = games[case["source"]["game_id"]]
                self.assertEqual({k: case["source"][k] for k in origin}, origin)
                ply = case["source"]["played_ply"] - 1
                self.assertEqual([f"{x.upper()}{ord(y)-96}" for _, x, y in moves[:ply]], case["moves"])
                self.assertEqual(f"{moves[ply][1].upper()}{ord(moves[ply][2])-96}", case["source"]["played_move"])
                position = canonical_position(moves[:ply])
                self.assertNotIn(position, positions)
                positions.add(position)
                board = replay_board(case["moves"])
                options = board_candidates(board)
                ctx = build_board_context(board, allowed_options=options, radius=2)
                self.assertFalse(ctx.threats.my_win_moves)
                self.assertFalse(ctx.threats.opp_win_moves)
                self.assertIn(case["source"]["played_move"], case["best_moves"])
                if case["category"] != "urgent_defense":
                    continue
                defense += 1
                self.assertIn("urgent_defense", router.route(ctx).selected_ids)
                self.assertFalse(prove_forcing_moves(case["moves"], options))
                black = sum(point(x) for x in case["moves"][::2])
                white = sum(point(x) for x in case["moves"][1::2])
                own, opp = (black, white) if board.now_playing == 1 else (white, black)
                budget = (case["proof_plies"] - 1) // 2
                self.assertTrue(forcing_lines(opp, own, budget))
                safe = [move for move in options if not forcing_lines(opp, own | point(move), budget)]
                self.assertEqual(set(safe), set(case["best_moves"]))
        self.assertEqual(defense, 26)

    def test_three_previous_misses_and_six_unseen_analogues(self):
        mistakes = {"gp_hard_b01": "I6", "gp_hard_b03": "L4", "gp_hard_w04": "H4"}
        analogues = [case for case in self.new if case.get("regression_group")]
        self.assertEqual(set(Counter(case["regression_group"] for case in analogues).values()), {2})
        self.assertEqual(len(analogues), 6)
        for case in [x for x in self.old if x["puzzle_id"] in mistakes] + analogues:
            with self.subTest(puzzle=case["puzzle_id"]):
                board = replay_board(case["moves"])
                options = board_candidates(board)
                wrong = mistakes.get(case["puzzle_id"]) or next(x for x in options if x not in case["best_moves"])

                def choose(system, user, schema, reflect):
                    if "candidates" in schema["properties"]:
                        return {"candidates": [wrong], "analysis": "prefer the decoy"}
                    return {"final_move": wrong, "rationale": "choose the decoy"}

                engine = GomokuHarnessEngine(
                    LLMClient(mock_mode=True, mock_handler=choose), skill_router=SkillRouter(),
                    enable_forcing_proof=True,
                )
                chosen, trace = engine.choose_move(board, options)
                self.assertEqual(trace.model_selected_move, wrong)
                self.assertIn(chosen, case["best_moves"])
                self.assertEqual(trace.forcing_guard_move, chosen)
                self.assertEqual(len(trace.forcing_proofs[chosen]), 7)
                self.assertEqual(trace.api_calls, 2)
