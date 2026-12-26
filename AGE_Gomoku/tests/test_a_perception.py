
"""Member A: enhanced perception regression and coordinate checks."""
import os
import re
import unittest
from unittest.mock import patch
from src.common.board_utils import FastBoard, xy
from src.common.schemas import ThreatSummary
from src.core.perception import build_board_context, _compact_ray_views

class TestAPerception(unittest.TestCase):
    def test_default_and_explicit_override(self):
        fb=FastBoard.from_move_labels(["H8","H7","G7"])
        with patch.dict(os.environ, {"GOMOKU_A_PERCEPTION":"0"}):
            self.assertEqual(build_board_context(fb).board_ascii,fb.to_ascii())
        with patch.dict(os.environ, {"GOMOKU_A_PERCEPTION":"1"}):
            self.assertIn("Recent moves",build_board_context(fb).board_ascii)
            self.assertEqual(build_board_context(fb,enhanced_perception=False).board_ascii,fb.to_ascii())

    def test_recent_three_and_alignment(self):
        fb=FastBoard.from_move_labels(["H8","H7","G7","I8"])
        ctx=build_board_context(fb,enhanced_perception=True)
        lines=ctx.board_ascii.splitlines()
        self.assertTrue(all(len(x)==48 for x in lines[:16]))
        self.assertIn("1:I8=O, 2:G7=X, 3:H7=O",lines[-1])
        self.assertEqual(lines[8][3+8*3:3+9*3],"[O]")
        self.assertEqual(lines[7][3+6*3:3+7*3],"X2 ")
        self.assertEqual(lines[7][3+7*3:3+8*3],"O3 ")
        self.assertEqual(lines[8][3+7*3:3+8*3]," X ")

    def test_compact_rays_coordinate_and_boundary(self):
        fb=FastBoard.from_move_labels(["A1","B2","O15","A2","O14"])
        ctx=build_board_context(fb,enhanced_perception=True)
        anchor=None; count=0
        for line in ctx.ray_views.splitlines():
            match=re.match(r"\[Anchor ([A-O]\d+)",line)
            if match: anchor=xy(match.group(1)); count+=1
            match=re.match(r"  ([HVDA]) ([A-O]\d+): ([XO.#]{9})$",line)
            if match:
                name,start,cells=match.groups()
                dx,dy={"H":(1,0),"V":(0,1),"D":(1,1),"A":(1,-1)}[name]
                valid=[]
                for k,c in zip(range(-4,5),cells):
                    x,y=anchor[0]+k*dx,anchor[1]+k*dy
                    if 0<=x<15 and 0<=y<15:
                        valid.append((x,y))
                        self.assertEqual(c,{1:"X",-1:"O",0:"."}[fb.board[x][y]])
                    else: self.assertEqual(c,"#")
                self.assertEqual(xy(start),valid[0])
        self.assertGreaterEqual(count,1)
        self.assertIn("#",ctx.ray_views)

    def test_balanced_urgent_anchors_and_budget(self):
        fb=FastBoard.from_move_labels(["H8","H7"])
        t=ThreatSummary(my_win_moves=["A1","B1","C1","D1","E1","F1"],opp_win_moves=["O15"])
        rays=_compact_ray_views(fb,t)
        self.assertIn("[Anchor O15 (opp_win)]",rays)
        self.assertEqual(rays.count("[Anchor "),6)
        self.assertIn("omitted=",rays)

    def test_shared_contract_and_board_unchanged(self):
        fb=FastBoard.from_move_labels(["H8","H7","G7","I8"])
        a=build_board_context(fb,["F6","H8","F6","Z99"],enhanced_perception=False)
        b=build_board_context(fb,["F6","H8","F6","Z99"],enhanced_perception=True)
        da,db=a.to_dict(),b.to_dict()
        for k in ("board_ascii","ray_views"): da.pop(k); db.pop(k)
        self.assertEqual(da,db)
        self.assertEqual(a.candidates,["F6"])
        self.assertEqual(len(fb.moves),4)

    def test_empty_and_short_history(self):
        for moves in ([],["A1"],["A1","O15"]):
            fb=FastBoard.from_move_labels(moves)
            ctx=build_board_context(fb,enhanced_perception=True)
            self.assertIn("Recent moves",ctx.board_ascii)
            self.assertEqual(ctx.last_move,moves[-1] if moves else None)
