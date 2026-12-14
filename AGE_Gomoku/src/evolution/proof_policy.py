"""A bounded post-review decision policy with the core guards taking precedence."""
from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter_ns
from typing import Optional

from src.common.board_utils import FastBoard, label
from src.core.forcing import prove_forcing_moves
from src.core.tools import safety_gate_check

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


@dataclass(frozen=True)
class ProofPolicy:
    preparations: int
    max_plies: int
    min_candidates: int

    @classmethod
    def from_dict(cls, values):
        choices = {"preparations": (3, 5), "max_plies": (3, 5, 7, 9, 11, 13), "min_candidates": (2, 3)}
        if not isinstance(values, dict) or set(values) != choices.keys():
            raise ValueError("Expected preparations, max_plies, and min_candidates.")
        if any(type(values[key]) is not int or values[key] not in options for key, options in choices.items()):
            raise ValueError("Policy trigger is outside the permitted integer values.")
        return cls(**values)


def apply_proof_policy(policy: ProofPolicy, board, options, parent_move, trace):
    """Read only legal shortlist and pre-move state. Any ambiguous result keeps the guarded move."""
    started = perf_counter_ns()
    audit = {"parent_move": parent_move, "preparations": policy.preparations, "proofs": {}}
    move, reason = _resolve(policy, board, options, parent_move, trace, audit)
    audit.update(status=reason, final_move=move, elapsed_ns=perf_counter_ns() - started)
    if isinstance(trace.simulation_table.get(parent_move), dict):
        trace.simulation_table[parent_move]["d_proof_policy"] = audit
    if move != parent_move:
        trace.final_move = move
        trace.rationale = f"D proof policy: {move} has the unique shortest verified line ({len(audit['proofs'][move])} plies)."
    return move, audit


def _resolve(policy, board, options, parent_move, trace, audit):
    if (trace.fast_path or trace.safety_retried or trace.safety_reason
            or trace.forcing_proofs or trace.forcing_guard_move):
        return parent_move, "existing_guard"
    shortlist = list(dict.fromkeys(trace.model_proposed_moves))
    if (len(shortlist) < policy.min_candidates or parent_move != trace.model_selected_move
            or parent_move not in shortlist
            or not all(isinstance(trace.simulation_table.get(move), dict) for move in shortlist)):
        return parent_move, "missing_shortlist_evidence"
    fb = board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)
    legal = set(options) if options is not None else set(fb.legal_candidates(radius=14))
    if not set(shortlist) <= legal:
        return parent_move, "missing_shortlist_evidence"

    proofs = prove_forcing_moves([label(point) for point in fb.moves], shortlist, preparations=policy.preparations)
    audit["proofs"] = proofs
    ranked = sorted((len(line), candidate) for candidate, line in proofs.items() if len(line) <= policy.max_plies)
    if not ranked:
        return parent_move, "no_proof"
    length, candidate = ranked[0]
    if len(ranked) > 1 and ranked[1][0] == length:
        return parent_move, "tied_shortest_proof"
    if candidate == parent_move:
        return parent_move, "parent_already_proven"
    safe, explanation = safety_gate_check(fb, candidate)
    if not safe:
        audit["safety_veto"] = explanation
        return parent_move, "safety_veto"
    return candidate, "selected_unique_proof"


class ProofPolicyEngine:
    """Apply the sandboxed policy to both puzzle and arena decisions."""

    def __init__(self, engine, policy: Optional[ProofPolicy]):
        self.engine = engine
        self.policy = policy
        self.name = engine.name

    def choose_move(self, board, options=None, *, objective=""):
        move, trace = self.engine.choose_move(board, options, objective=objective)
        if self.policy is not None:
            move, audit = apply_proof_policy(self.policy, board, options, move, trace)
            trace.latency_ms += audit["elapsed_ns"] // 1_000_000
        return move, trace

    def choose_move_for_objective(self, board, options, objective):
        return self.choose_move(board, options, objective=objective)

    def reset_traces(self):
        self.engine.reset_traces()
