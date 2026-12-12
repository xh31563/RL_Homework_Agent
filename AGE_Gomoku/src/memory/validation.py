"""Check transferred advice on the current board, with explicitly bounded evidence.

Author: Member C / memory enhancement. Similarity is not tactical confidence.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from src.common.board_utils import FastBoard
from src.common.schemas import BoardContext, MemoryCase
from src.core.tools import safety_gate_check, simulate_candidates


def _condition(case: MemoryCase, ctx: BoardContext) -> Optional[str]:
    t = ctx.threats
    required = {
        "missed_win": bool(t.my_win_moves),
        "missed_block_four": bool(t.opp_win_moves),
        "missed_block_open_three": bool(t.opp_open_fours or t.opp_open_threes),
        "missed_block_fork": bool(t.opp_fork_points),
        "missed_open_four": bool(t.my_open_fours),
        "missed_fork": bool(t.my_fork_points),
    }
    for tag, present in required.items():
        if tag in case.threat_tags and not present:
            return "missing_current_condition:" + tag
    if "forced_loss_endgame" in case.threat_tags:
        return "historical_forced_loss_is_not_actionable"
    return None


def verify_advice(ctx: BoardContext, case: MemoryCase, bad: Optional[str],
                  better: Optional[str], cache: Dict[str, Any]) -> Dict[str, Any]:
    reason = _condition(case, ctx)
    if reason:
        return {"accepted": False, "reason": reason}
    if ctx.threats.my_win_moves and better not in ctx.threats.my_win_moves:
        return {"accepted": False, "reason": "current_immediate_win_has_priority"}
    board = cache.get("board")
    if board is None:
        board = FastBoard(size=ctx.board_size)
        board.board = [col[:] for col in ctx.board_matrix]
        board.now_playing = ctx.side
        board.moves = list(ctx.moves)
        cache["board"] = board

    def inspect(move):
        if move not in cache:
            facts = simulate_candidates(board, [move], depth=2)[move]
            safe, safety_reason = safety_gate_check(board, move)
            cache[move] = {"facts": facts, "safe": safe, "safety_reason": safety_reason}
        return cache[move]

    bad_result = inspect(bad) if bad else None
    good_result = inspect(better) if better else None
    if good_result and not good_result["safe"]:
        better = None
    if bad_result:
        f = bad_result["facts"]
        if not f.get("legal") or f.get("immediate_win") or bad_result["safe"]:
            # Do not issue an absolute AVOID for a merely heuristic preference.
            bad = None
    if better and good_result:
        f = good_result["facts"]
        requirements = {
            "missed_win": f.get("immediate_win"),
            "missed_open_four": f.get("creates_unstoppable_open_four"),
            "missed_fork": f.get("creates_fork"),
        }
        if any(tag in case.threat_tags and not met for tag, met in requirements.items()):
            better = None
    if not bad and not better:
        return {"accepted": False, "reason": "no_currently_supported_action"}

    evidence = {"scope": "depth_2_tactical_probe_and_safety_check_not_full_game_proof"}
    keys = ("immediate_win", "creates_fork", "creates_unstoppable_open_four",
            "opp_immediate_wins", "opp_reply_wins", "opp_reply_creates_unstoppable")
    for name, move, inspected in (("avoid", bad, bad_result), ("consider", better, good_result)):
        if move and inspected:
            evidence[name] = {"move": move, "safety_check_passed": inspected["safe"],
                              **{k: inspected["facts"].get(k) for k in keys}}
    return {"accepted": True, "bad": bad, "better": better, "evidence": evidence}
