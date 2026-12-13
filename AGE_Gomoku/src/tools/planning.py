"""Objective-aware integration around a harness with candidate/review hooks.

The model still proposes and chooses. Proven task predicates constrain its final
schema; no numeric argmax overrides a move. Protocol errors fail explicitly.
"""
from __future__ import annotations

import json

from src.common.board_utils import FastBoard, label
from src.tools.objectives import allowed_options
from src.tools.analysis import position_id


class ObjectiveSelectionError(RuntimeError):
    pass


def planning_prompt(prompt, packet):
    """Task facts first, a single score perspective second; no score citation task."""
    return (prompt + "\n\nVerified task evidence from plan_candidates:\n"
            + json.dumps(packet, ensure_ascii=False)
            + "\nOnly candidates satisfying the checked objective are allowed when that predicate is supported. "
            "Unknown is not satisfied. Rapfi scores estimate general game outcome, not objective compliance. "
            "Use estimates only to compare objective-qualified alternatives. A larger score need not meet the task. "
            "Keep the supplied final_move JSON contract; explain the verified shape or defense fact. "
            "No global win or general safety follows from a finite VCF-family check.")


class ObjectivePlanningMixin:
    """Usable with current core or the explicitly patched original-A snapshot."""

    def __init__(self, *args, planner, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.enable_tools:
            raise ValueError("Objective planning requires candidate tools")
        if self.enable_fast_path or self.enable_forcing_proof:
            raise ValueError("Disable automatic fast/proof paths for objective-constrained decisions")
        if getattr(self, "candidate_analyzer", None) is not None:
            raise ValueError("Planner already supplies external evidence; do not replace A local simulation")
        self.planner = planner
        self.planning_records = []

    def choose_move(self, board, options=None, *, objective=""):
        fb = board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)
        options = allowed_options(fb, options)
        self.planning_records = []
        self.planning_packet = None
        self.planning_options = options
        move, trace = super().choose_move(board, options, objective=objective)
        if self.planning_packet is None:
            raise ObjectiveSelectionError("Final decision bypassed objective planning")
        allowed = self._review_options(list(self.planning_packet["candidates"]), options)
        if move not in allowed or trace.model_selected_move not in allowed:
            raise ObjectiveSelectionError("Model or safety fallback violated the objective-constrained choices")
        return move, trace

    def _prepare_review_candidates(self, board, proposed, options, objective):
        history = [label(p) for p in board.moves]
        # A prioritizes options internally. Keep the caller's canonical list in
        # the tool contract while allowing that harmless internal reordering.
        if set(options) != set(self.planning_options):
            raise ObjectiveSelectionError("A changed the caller's allowed option set")
        packet, record = self.planner.plan(history, list(proposed), list(self.planning_options), objective)
        self.planning_records.append(record)
        if packet.get("view") != "decision" or "planning" not in packet:
            raise ObjectiveSelectionError("Planner must return a decision packet with task evidence")
        if packet.get("position_id") != position_id(board) or packet.get("side") != board.now_playing:
            raise ObjectiveSelectionError("Planner returned evidence for a different position or side")
        if packet["planning"]["allowed_options"] != self.planning_options:
            raise ObjectiveSelectionError("Planner changed caller options")
        if not packet["candidates"] or any(m not in options for m in packet["candidates"]):
            raise ObjectiveSelectionError("Planner returned a candidate outside caller options")
        self.planning_packet = packet
        # Fail before asking for a final answer if the known task is infeasible.
        self._review_options(list(packet["candidates"]), options)
        return list(packet["candidates"])

    def _review_options(self, proposed, ordered_legal):
        packet = self.planning_packet
        if packet is None:
            raise ObjectiveSelectionError("Missing planning evidence")
        if packet["planning"]["objective_status"] != "checked":
            return list(proposed)
        qualifying = [m for m in proposed if packet["candidates"][m]["objective_check"]["satisfies"] is True]
        if not qualifying:
            raise ObjectiveSelectionError("No candidate satisfies the supported objective within allowed options")
        return qualifying

    def _build_call2_prompt(self, *args, **kwargs):
        return planning_prompt(super()._build_call2_prompt(*args, **kwargs), self.planning_packet)


def objective_engine_class(base):
    return type("ObjectivePlanned" + base.__name__, (ObjectivePlanningMixin, base), {})
