"""Independently replay the real-game sources and bounded tactical proofs."""

import json
import unittest
from collections import Counter

from benchmarks.puzzles.build_match_benchmark import archives, canonical_position
from benchmarks.puzzles.puzzle_runner import board_candidates, coord_to_xy, find_win_moves, replay_board
from benchmarks.puzzles.skill_experiment import BENCHMARKS, select_puzzles


class TestMatchBenchmark(unittest.TestCase):
    def test_source_provenance_and_every_scored_move(self):
        suite = json.loads(BENCHMARKS["v2"].read_text(encoding="utf-8"))
        games = {source["game_id"]: (moves, source) for moves, source in archives()}
        counts = Counter()
        positions = set()
        game_ids = set()
        for case in suite["puzzles"]:
            with self.subTest(puzzle=case["puzzle_id"]):
                source = case["source"]
                game, archive_source = games[source["game_id"]]
                self.assertEqual({key: source[key] for key in archive_source}, archive_source)
                self.assertNotIn(source["game_id"], game_ids)
                game_ids.add(source["game_id"])
                ply = source["played_ply"] - 1
                original = [f"{x.upper()}{ord(y) - 96}" for _, x, y in game[:ply + 1]]
                self.assertEqual(original, case["moves"] + [source["played_move"]])
                self.assertIn(source["played_move"], case["best_moves"])
                position = canonical_position(game[:ply])
                self.assertNotIn(position, positions)
                positions.add(position)
                counts[case["difficulty"], case["side_to_move"], case["split"]] += 1

                board = replay_board(case["moves"])
                self.assertEqual(board.now_playing, case["side_to_move"])
                matrix = board.get_state()
                self.assertFalse(find_win_moves(matrix, 1))
                self.assertFalse(find_win_moves(matrix, -1))
                self.assertGreater(len(board_candidates(board)), 1)
                answers = set(case["best_moves"] + case["acceptable_moves"])
                self.assertLessEqual(answers, set(board_candidates(board)))
                self.assertEqual(answers, set(case["proofs"]))
                self.assertEqual(case["proof_plies"], {"easy": 3, "medium": 5, "hard": 7}[case["difficulty"]])
                for move, line in case["proofs"].items():
                    self.assertEqual(line[0], move)
                    if move in case["best_moves"]:
                        self.assertEqual(len(line), case["proof_plies"])
                    else:
                        self.assertGreater(len(line), case["proof_plies"])
                    self.replay_proof(case, line)
        self.assertEqual(len(game_ids), 42)
        for difficulty in ("easy", "medium", "hard"):
            for color in (1, -1):
                self.assertEqual(counts[difficulty, color, "dev"], 2)
                self.assertEqual(counts[difficulty, color, "holdout"], 5)

    def replay_proof(self, case, line):
        board = replay_board(case["moves"])
        attacker = board.now_playing
        for index in range(0, len(line) - 1, 2):
            self.assertEqual(board.now_playing, attacker)
            attack, reply = map(coord_to_xy, line[index:index + 2])
            self.assertTrue(board.is_legal(attack))
            board.play_stone(attack)
            self.assertFalse(board.is_ended())
            matrix = board.get_state()
            threats = find_win_moves(matrix, attacker)
            self.assertIn(reply, threats)
            self.assertFalse(find_win_moves(matrix, -attacker))
            if len(threats) > 1:
                # One reply cannot cover both points, so the next move wins
                # regardless of what the defender plays.
                self.assertEqual(index, len(line) - 3)
                self.assertIn(coord_to_xy(line[-1]), set(threats) - {reply})
            board.play_stone(reply)
        final_move = coord_to_xy(line[-1])
        self.assertTrue(board.is_legal(final_move))
        board.play_stone(final_move)
        self.assertTrue(board.is_ended())
        self.assertEqual(board.winner, attacker)

    def test_new_benchmark_splits(self):
        dev = {case.puzzle_id for case in select_puzzles("dev", benchmark="v2")}
        holdout = {case.puzzle_id for case in select_puzzles("holdout", benchmark="v2")}
        self.assertEqual((len(dev), len(holdout)), (12, 30))
        self.assertFalse(dev & holdout)
        self.assertEqual(dev | holdout, {case.puzzle_id for case in select_puzzles("all", benchmark="v2")})
