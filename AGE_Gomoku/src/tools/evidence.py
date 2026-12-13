"""Compact, single-perspective decision view of audited Gomoku tool evidence.

This changes presentation only: no sorting, candidate addition, answer access or
automatic move selection. The complete packet remains in the server audit.
"""
from __future__ import annotations

import math


def decision_view(packet):
    side = packet.get("side")
    if side not in (1, -1):
        raise ValueError("Missing original side to move")
    candidates = {}
    for move, facts in packet["candidates"].items():
        if "external_search" not in facts:
            raise ValueError("decision view requires Rapfi external-search evidence")
        search = facts["external_search"]
        score = search.get("root_score")
        if score is not None and (type(score) not in (int, float) or not math.isfinite(score)):
            raise ValueError("Non-finite or invalid original-side score")
        status = search["status"]
        if status == "searched" and score is None:
            raise ValueError("Searched result is missing its score")
        if status not in ("searched", "terminal_verified_locally", "opponent_win_in_one_verified_locally"):
            raise ValueError("Unknown analysis status")
        winner = search.get("terminal_winner")
        outcome = ("win" if winner == side else "loss" if winner == -side else "draw") if winner is not None else None
        candidates[move] = {
            "score_for_current_player": score,
            "verified_immediate_outcome": outcome,
            "opponent_reply": search.get("opponent_best_reply"),
        }
        for field in ("objective_check", "candidate_source"):
            if field in facts:
                from copy import deepcopy
                candidates[move][field] = deepcopy(facts[field])
    result = {"view": "decision", "position_id": packet["position_id"], "side": side,
            "perspective": "original player BEFORE placing the candidate",
            "scoring": "larger is better for that player; positive favors that player, negative favors opponent; not a probability",
            "candidates": candidates,
            "limitation": "finite-search estimate, not a global forced-win proof; check the task objective first"}
    if "planning" in packet:
        from copy import deepcopy
        result["planning"] = deepcopy(packet["planning"])
    return result
