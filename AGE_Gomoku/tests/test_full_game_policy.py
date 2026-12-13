import unittest
from src.tools.game_evidence_policy import preferred

class FullGamePolicyTests(unittest.TestCase):
    def test_verified_win_beats_searched_score_without_comparing_none(self):
        p={"candidates":{"H8":{"verified_immediate_outcome":"win","score_for_current_player":None},
                         "I8":{"verified_immediate_outcome":None,"score_for_current_player":29999}}}
        self.assertEqual(preferred(p),"H8")

    def test_avoid_verified_loss_before_losing_search_score(self):
        p={"candidates":{"H8":{"verified_immediate_outcome":"loss","score_for_current_player":None},
                         "I8":{"verified_immediate_outcome":None,"score_for_current_player":-29999}}}
        self.assertEqual(preferred(p),"I8")

    def test_all_verified_losses_remain_defined(self):
        p={"candidates":{"H8":{"verified_immediate_outcome":"loss","score_for_current_player":None}}}
        self.assertEqual(preferred(p),"H8")

if __name__=="__main__":unittest.main()
