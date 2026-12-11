"""A-04: branch coverage, risk evidence and backward compatibility."""
import unittest
from unittest.mock import patch
from src.common.board_utils import FastBoard, xy
from src.common.schemas import ThreatSummary
from src.core.tools import _a_reply_pool, simulate_candidates, scan_threats

class TestALookahead(unittest.TestCase):
    def test_urgent_replies_are_not_truncated(self):
        b=FastBoard.from_move_labels(["H8","H7"])
        moves=["A1","B1","C1","D1","E1"]
        self.assertEqual(_a_reply_pool(b,ThreatSummary(my_win_moves=moves),4),moves)
        self.assertEqual(_a_reply_pool(b,ThreatSummary(opp_win_moves=moves),4),moves)

    def test_expands_tactical_width_with_bound(self):
        b=FastBoard.from_move_labels(["H8","H7"])
        moves=[f"{c}1" for c in "ABCDEFGHIJKLMNO"]
        t=ThreatSummary(my_open_fours=moves[:6],opp_fork_points=moves[6:])
        self.assertEqual(len(_a_reply_pool(b,t,4)),12)

    def test_dangerous_reply_evidence(self):
        b=FastBoard.from_move_labels(["A1","F10","A2","G10","C1","H10","D1","I10"])
        row=simulate_candidates(b,["M13"],2,enhanced_lookahead=True)["M13"]
        a=row["a_lookahead"]
        self.assertEqual(set(a["dangerous_replies"]),{"E10","J10"})
        self.assertEqual(a["reply_nodes"],2)
        self.assertTrue(all(x["wins_now"] for x in a["reply_evidence"]))

    def test_short_win_certificate_and_counterattack(self):
        b=FastBoard.from_move_labels(["F7","A1","G7","A3","H7","A5"])
        a=simulate_candidates(b,["I7"],2,enhanced_lookahead=True)["I7"]
        self.assertTrue(a["a_lookahead"]["forced_win_in_3"])
        b=FastBoard.from_move_labels(["F7","A1","G7","A2","H7","A3","C3","A4"])
        a=simulate_candidates(b,["I7"],2,enhanced_lookahead=True)["I7"]
        self.assertFalse(a["a_lookahead"]["forced_win_in_3"])
        self.assertIn("A5",a["opp_immediate_wins"])

    def test_depth_three_and_no_mutation(self):
        b=FastBoard.from_move_labels(["H8","H7","G7","I8"])
        before=(b.get_state(),list(b.moves),b.now_playing,b.winner)
        row=simulate_candidates(b,["F6"],3,enhanced_lookahead=True)["F6"]
        self.assertGreater(row["a_lookahead"]["followup_nodes"],0)
        self.assertEqual(before,(b.get_state(),list(b.moves),b.now_playing,b.winner))
        self.assertEqual(row["a_lookahead"]["reply_nodes"],len(row["a_lookahead"]["reply_evidence"]))

    def test_default_and_environment_override(self):
        b=FastBoard.from_move_labels(["H8","H7"])
        with patch.dict("os.environ",{"GOMOKU_A_LOOKAHEAD":"0"}):
            self.assertNotIn("a_lookahead",simulate_candidates(b,["G7"])["G7"])
        with patch.dict("os.environ",{"GOMOKU_A_LOOKAHEAD":"1"}):
            self.assertIn("a_lookahead",simulate_candidates(b,["G7"])["G7"])
            self.assertNotIn("a_lookahead",simulate_candidates(b,["G7"],enhanced_lookahead=False)["G7"])

    def test_depth_one_does_not_claim_reply_search(self):
        b=FastBoard.from_move_labels(["H8","H7"])
        row=simulate_candidates(b,["G7"],1,enhanced_lookahead=True)["G7"]
        self.assertEqual(row["a_lookahead"]["reply_nodes"],0)
        self.assertEqual(row["a_lookahead"]["reply_evidence"],[])
