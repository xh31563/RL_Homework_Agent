"""A-05 offline integration tests for the adaptive budget policy."""
import unittest
from unittest.mock import patch
from src.common.board_utils import FastBoard
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient

class TestAAdaptive(unittest.TestCase):
    def engine(self, candidates, **kwargs):
        self.prompts=[]
        def handler(system,user,schema,reflect):
            self.prompts.append(user)
            if "candidates" in schema["properties"]:
                return {"candidates":candidates,"analysis":"test proposal"}
            return {"final_move":candidates[0],"rationale":"test review"}
        return GomokuHarnessEngine(LLMClient(mock_mode=True,mock_handler=handler),
            enable_adaptive_budget=True,**kwargs)

    def test_original_fast_path(self):
        eng=self.engine(["H8"])
        move,t=eng.choose_move(FastBoard())
        self.assertEqual((move,t.api_calls,t.fast_path),("H8",0,"opening_center"))

    def test_verified_proof_reuse(self):
        b=FastBoard.from_move_labels(["F7","A1","G7","A3","H7","A5"])
        eng=self.engine(["I7"],enable_forcing_proof=True)
        with patch("src.core.engine.prove_forcing_moves",return_value={"I7":["I7","E7","J7"]}):
            move,t=eng.choose_move(b)
        self.assertEqual((move,t.api_calls,t.fast_path),("I7",0,"adaptive_verified_forcing"))

    def test_one_call_real_local_simulation(self):
        b=FastBoard.from_move_labels(["H12","L10","H6","I6","J7","F10"])
        eng=self.engine(["H7","F11","E10"],enable_fast_path=False)
        before=b.get_state()
        move,t=eng.choose_move(b)
        self.assertEqual((move,t.api_calls),("H7",1))
        self.assertIn("Adaptive 1-call",t.rationale)
        self.assertEqual(b.get_state(),before)
        self.assertEqual(len(self.prompts),1)

    def test_complex_keeps_review_and_actual_depth(self):
        b=FastBoard.from_move_labels(["F7","A1","G7","A3","H7","A5"])
        eng=self.engine(["I7","E7","J7"],enable_fast_path=False,enable_context_replay=True)
        move,t=eng.choose_move(b)
        self.assertEqual(t.api_calls,2)
        self.assertIn("depth=3",self.prompts[1])
        self.assertIn("Shared decision context:",self.prompts[1])

    def test_no_exit_on_objective(self):
        b=FastBoard.from_move_labels(["H12","L10","H6","I6","J7","F10"])
        eng=self.engine(["H7","F11","E10"],enable_fast_path=False)
        _,t=eng.choose_move(b,objective="Compare positional candidates.")
        self.assertEqual(t.api_calls,2)
        self.assertIn("depth=2",self.prompts[1])

    def test_switch_off_preserves_two_calls(self):
        b=FastBoard.from_move_labels(["H12","L10","H6","I6","J7","F10"])
        eng=self.engine(["H7","F11","E10"],enable_fast_path=False)
        eng.enable_adaptive_budget=False
        _,t=eng.choose_move(b)
        self.assertEqual(t.api_calls,2)

    def test_disagreement_keeps_review(self):
        b=FastBoard.from_move_labels(["H12","L10","H6","I6","J7","F10"])
        eng=self.engine(["F11","H7","E10"],enable_fast_path=False)
        _,t=eng.choose_move(b)
        self.assertGreaterEqual(t.api_calls,2)
