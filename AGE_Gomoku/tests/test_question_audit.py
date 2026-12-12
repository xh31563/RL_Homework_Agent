"""Sanity-check the independent source-audit line/set analyzer."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.memory.audit_questions import pos, gaps, vcf, pattern, is_fork


def stones(*moves):
    return frozenset(map(pos, moves))


class TestIndependentQuestionAnalyzer(unittest.TestCase):
    def test_immediate_win_at_board_edge(self):
        own = stones("A1", "B1", "C1", "D1")
        self.assertEqual(gaps(own, frozenset(), 1), stones("E1"))
        self.assertEqual(dict(vcf(own, frozenset(), 0)), {pos("E1"): 1})

    def test_open_three_has_three_ply_continuous_four_win(self):
        own = stones("F8", "G8", "H8")
        proofs = dict(vcf(own, frozenset(), 1))
        self.assertEqual(proofs[pos("E8")], 3)
        self.assertEqual(proofs[pos("I8")], 3)

    def test_open_three_axes_and_fork_are_distinguished(self):
        threes, _, _, _ = pattern(stones("F8", "G8"), frozenset(), pos("H8"))
        self.assertEqual(threes, ((1, 0),))
        self.assertFalse(is_fork(stones("F8", "G8"), frozenset(), pos("H8")))
        own = stones("F8", "G8", "H6", "H7")
        self.assertTrue(is_fork(own, frozenset(), pos("H8")))
        self.assertEqual(len(pattern(own, frozenset(), pos("H8"))[0]), 2)

    def test_edge_blocked_three_is_not_open_three(self):
        self.assertEqual(pattern(stones("A1", "B1"), frozenset(), pos("C1"))[0], ())

    def test_mutually_exclusive_blocked_cells_do_not_form_win(self):
        own = stones("A1", "B1", "D1", "E1")
        self.assertFalse(gaps(own, stones("C1"), 1))


if __name__ == "__main__":
    unittest.main()
