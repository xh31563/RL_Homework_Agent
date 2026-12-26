"""Member A final acceptance: direct, independent scanner fixtures."""
import unittest
from src.common.board_utils import FastBoard
from src.core.tools import scan_threats

__author__ = "Member A (Core Engine & Tools)"

class TestAThreatScanner(unittest.TestCase):
    def board(self, black, white=()):
        black=list(black); white=list(white)
        fillers=["A15","C15","E15","G15","I15","K15","M15","O15","A13","C13"]
        used=set(black+white)
        while len(white)<len(black):
            pt=next(x for x in fillers if x not in used)
            used.add(pt); white.append(pt)
        self.assertEqual(len(black),len(white))
        fb=FastBoard.from_move_labels([m for pair in zip(black,white) for m in pair])
        self.assertEqual(fb.winner,0)
        return fb

    def check_point(self, black, field, move, white=(), present=True):
        fb=self.board(black,white)
        before=(fb.get_state(),list(fb.moves),fb.now_playing,fb.winner)
        facts=scan_threats(fb,side=1)
        if present:
            self.assertIn(move,getattr(facts,field))
        else:
            self.assertNotIn(move,getattr(facts,field))
        self.assertEqual(before,(fb.get_state(),list(fb.moves),fb.now_playing,fb.winner))
        # Perspective inversion must preserve the same tactical facts.
        other=scan_threats(fb,side=-1)
        self.assertEqual(set(getattr(facts,field)),set(getattr(other,field.replace("my_","opp_",1))))

    def test_horizontal_win(self):
        self.check_point(["E8","F8","G8","H8"],"my_win_moves","I8")

    def test_vertical_win(self):
        self.check_point(["H5","H6","H7","H8"],"my_win_moves","H9")

    def test_main_diagonal_jump_four(self):
        self.check_point(["E5","F6","G7","I9"],"my_win_moves","H8")

    def test_anti_diagonal_split_four(self):
        self.check_point(["E10","F9","H7","I6"],"my_win_moves","G8")

    def test_overline_is_win(self):
        self.check_point(["E8","F8","G8","I8","J8"],"my_win_moves","H8")

    def test_corner_win(self):
        self.check_point(["B2","C3","D4","E5"],"my_win_moves","A1")

    def test_boundary_rush_four(self):
        self.check_point(["A8","B8","C8"],"my_rush_fours","D8")

    def test_boundary_not_open_four(self):
        self.check_point(["A8","B8","C8"],"my_open_fours","D8",present=False)

    def test_vertical_open_four(self):
        self.check_point(["H5","H6","H7"],"my_open_fours","H8")

    def test_blocked_end_rush_four(self):
        self.check_point(["E8","F8","G8"],"my_rush_fours","H8",["D8"])

    def test_internal_gap_rush_four(self):
        self.check_point(["E8","F8","I8"],"my_rush_fours","G8")

    def test_straight_open_three(self):
        self.check_point(["F8","G8"],"my_open_threes","H8")

    def test_jump_open_three(self):
        self.check_point(["F8","I8"],"my_open_threes","G8")

    def test_diagonal_jump_open_three(self):
        self.check_point(["F6","I9"],"my_open_threes","G7")

    def test_edge_three_not_open(self):
        self.check_point(["A8","B8"],"my_open_threes","C8",present=False)

    def test_both_ends_blocked_not_open_four(self):
        self.check_point(["F8","G8","H8"],"my_open_fours","I8",["E8","J8"],present=False)

    def test_double_three(self):
        self.check_point(["F8","G8","H6","H7"],"my_fork_points","H8")

    def test_four_three(self):
        self.check_point(["F8","G8","H5","H6","H7"],"my_fork_points","H8")

    def test_double_four(self):
        self.check_point(["E8","F8","G8","H5","H6","H7"],"my_fork_points","H8")

    def test_white_immediate_win(self):
        fb=self.board(["A1","C1","E1","G1"],["H5","H6","H7","H8"])
        self.assertEqual(set(scan_threats(fb,side=1).opp_win_moves),{"H4","H9"})
        self.assertEqual(set(scan_threats(fb,side=-1).my_win_moves),{"H4","H9"})
