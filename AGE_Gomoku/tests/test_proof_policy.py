"""D2 regression tests for the proof policy and restricted proposal repair."""
import json
from pathlib import Path
import unittest

from benchmarks.puzzles.puzzle_runner import replay_board
from src.common.board_utils import FastBoard
from src.common.schemas import TurnTrace
from src.evolution.policy_proposer import ACTIONS, PolicyProposer
from src.evolution.proof_policy import ProofPolicy, apply_proof_policy

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


class ProofPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "outputs/member_d/arena/M4/games/series_g01_B.json"
        cls.game = json.loads(path.read_text())

    def test_same_position_different_budgets_preserve_ties_and_current_guards(self):
        for shortlist, protected, budget, expected in [
            (["M11", "D8", "F8"], False, 3, ("M11", "no_proof")),
            (["M11", "D8", "F8"], False, 5, ("M11", "tied_shortest_proof")),
            (["M11", "F8"], False, 5, ("F8", "selected_unique_proof")),
            (["M11", "F8"], True, 5, ("M11", "existing_guard")),
            (["M11"], False, 5, ("M11", "missing_shortlist_evidence")),
        ]:
            with self.subTest(shortlist=shortlist, protected=protected, budget=budget):
                trace = TurnTrace.from_dict(json.loads(json.dumps(self.game["turns"][58])))
                trace.model_proposed_moves = shortlist
                trace.safety_retried = protected
                board = replay_board(self.game["moves"][:58])
                options = FastBoard.from_chessboard(board).legal_candidates(radius=2)
                move, audit = apply_proof_policy(ProofPolicy(budget, 11, 2), board, options, "M11", trace)
                self.assertEqual((move, audit["status"]), expected)
                self.assertEqual(move, trace.final_move)
                self.assertEqual(audit, trace.simulation_table["M11"]["d_proof_policy"])

    def test_format_repair_has_only_original_and_error_and_cannot_change_policy(self):
        evidence = {"id": "development-fixture", "verified": "synthetic"}
        obj = {**ACTIONS, "evidence_id": evidence["id"],
               "when": {"preparations": 5, "max_plies": 11, "min_candidates": 2}}
        original = "```json\n" + json.dumps(obj) + "\n```"

        for changed in (False, True):
            with self.subTest(changed=changed):
                calls = []
                corrected = {**obj, "when": {**obj["when"], "preparations": 3 if changed else 5}}

                def request(_system, prompt):
                    calls.append(json.loads(prompt))
                    return (original if len(calls) == 1 else json.dumps(corrected)), {"total_tokens": 4}

                audit = {}
                proposer = PolicyProposer(evidence, request)
                if changed:
                    with self.assertRaisesRegex(ValueError, "Repair altered"):
                        proposer.propose(None, 1, audit)
                else:
                    self.assertEqual(proposer.propose(None, 1, audit), ProofPolicy(5, 11, 2))
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0], {"development_evidence": evidence, "parent_when": None})
                self.assertEqual(set(calls[1]), {"original_output", "format_error"})
                self.assertEqual(calls[1]["original_output"], original)
                self.assertEqual(audit["repair_semantics_equal"], not changed)
                self.assertEqual([row["usage"]["total_tokens"] for row in audit["calls"]], [4, 4])

    def test_unverifiable_original_does_not_get_a_second_proposal(self):
        replies = iter([("{", {})])
        audit = {}
        proposer = PolicyProposer({"id": "development-fixture"}, lambda *_: next(replies))
        with self.assertRaisesRegex(ValueError, "cannot be independently recovered"):
            proposer.propose(None, 1, audit)
        self.assertEqual(len(audit["calls"]), 1)
