"""General-play advisor accepts partial real search and labels terminal tactics."""
import unittest
from unittest.mock import Mock

from src.tools.gomocup_server import advise
from src.tools.analysis import RapfiCandidateAnalyzer
from src.common.board_utils import FastBoard, candidates


class TestGomocupAdvisor(unittest.TestCase):
    def test_partial_root_multipv_does_not_discard_valid_recommendations(self):
        provider = Mock()
        history = ["H8", "I8", "H9", "I9"]
        root = {"best_move": "H10", "lines": [{"bestline": ["H10"], "depth": 6, "totalnodes": 12, "eval": 5}],
                "complete_multipv_depth": None, "evaluation_available": True}
        continuation = {"best_move": "A15", "lines": [{"bestline": ["A15"], "depth": 6, "totalnodes": 9, "eval": -25}],
                        "evaluation_available": True}
        provider.analyze.side_effect = [root, continuation, continuation]
        result, audit = advise(RapfiCandidateAnalyzer(provider, depth=6), history, ["G8"], ["G8", "H10"])
        self.assertEqual(result["returned_evaluated_root_lines"], 1)
        self.assertEqual(result["analyzed_candidates"], ["G8", "H10"])
        self.assertEqual(result["candidates"]["H10"]["score_for_current_player"], 25)

    def test_immediate_win_is_a_local_fact_not_fabricated_root_search(self):
        provider = Mock()
        history = ["A1", "O15", "B1", "M15", "C1", "K15", "D1", "I15"]
        result, audit = advise(RapfiCandidateAnalyzer(provider), history, ["E1"], ["E1"])
        self.assertEqual(audit["root_record"]["status"], "local_immediate_tactics")
        self.assertEqual(result["candidates"]["E1"]["verified_immediate_outcome"], "win")
        provider.analyze.assert_not_called()

    def test_root_zero_search_is_not_accepted_as_a_measured_score(self):
        provider = Mock()
        provider.analyze.return_value = {"lines": [{"bestline": ["H10"], "depth": 0, "totalnodes": 0}]}
        with self.assertRaisesRegex(RuntimeError, "effective search"):
            advise(RapfiCandidateAnalyzer(provider), ["H8", "I8", "H9", "I9"], ["G8"], ["G8", "H10"])

    def test_caller_options_are_enforced_before_engine(self):
        provider = Mock()
        with self.assertRaises(ValueError):
            advise(RapfiCandidateAnalyzer(provider), ["H8", "I8"], ["A1"], ["G8"])
        provider.analyze.assert_not_called()


if __name__ == "__main__":
    unittest.main()
