"""Check that data expansion preserves evidence and counts real independent games."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.memory.scale_experience import add_observed_cases, encoded_moves, source_rank
from src.common.schemas import GameRecord, MemoryCase
from src.memory.store import EpisodicMemoryStore


class TestMemoryScaling(unittest.TestCase):
    def test_both_sides_are_analyzed_without_overwriting_original_evidence(self):
        record = GameRecord("new_game", "black", "white", 1, 9,
                            moves=["H8", "H7", "I8", "I7", "J8", "B2", "K8", "G8", "L8"],
                            metadata={"source": {"game_id": "new_game"}})
        base = MemoryCase("base", "old_game", 4, "." * 81, 9, ["missed_fork"], (1, 0), (0, 1))
        store = EpisodicMemoryStore()
        store.add_cases([base])
        sides = []

        class Critic:
            def reflect_and_extract(self, rec, losing_side, top_k):
                sides.append(losing_side)
                return [MemoryCase("case_" + str(losing_side), rec.game_id, 5, "M" * 81, 9,
                                   ["missed_win"], (losing_side, 0), (0, 1)),
                        MemoryCase("forced_" + str(losing_side), rec.game_id, 7, "O" * 81, 9,
                                   ["forced_loss_endgame"], (losing_side, 0))]

        provenance = {}
        added = add_observed_cases(store, record, Critic(), provenance)
        self.assertEqual(sides, [1, -1])
        self.assertEqual(added, 2)
        self.assertEqual(store.cases[0], base)
        self.assertEqual(len(store), 3)
        self.assertFalse(any("forced_loss_endgame" in c.threat_tags for c in store.cases))
        self.assertEqual({row["source"]["game_id"] for row in provenance.values()}, {"new_game"})

    def test_source_rank_is_stable_and_unrelated_to_labels(self):
        self.assertEqual(source_rank("game-a"), source_rank("game-a"))
        self.assertNotEqual(source_rank("game-a"), source_rank("game-b"))
        self.assertEqual(encoded_moves(["H8", "A15"]), [("B", "h", "h"), ("W", "a", "o")])


if __name__ == "__main__":
    unittest.main()
