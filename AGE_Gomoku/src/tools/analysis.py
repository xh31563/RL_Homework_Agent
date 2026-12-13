"""Candidate-conditioned analysis, reusing the project's board and search code.

Author: tool-planning iteration, 2026-12-12 (AI-assisted implementation).
Rapfi is an external engine, not an algorithm implemented by this module.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List

from src.common.board_utils import FastBoard, board_text, label, xy
from src.core.tools import scan_threats, simulate_candidates


def load_position(moves: List[str]) -> FastBoard:
    """Replay a chronological, alternating history under the assignment's rules."""
    if not isinstance(moves, list) or len(moves) > 225:
        raise ValueError("moves must be a list of at most 225 coordinates")
    board = FastBoard()
    for index, move in enumerate(moves):
        if board.is_ended():
            raise ValueError(f"History continues after terminal position at ply {index}")
        board.play_stone(xy(move))
    return board


def history_of(board: FastBoard) -> List[str]:
    return [label(point) for point in board.moves]


def position_id(board: FastBoard) -> str:
    payload = json.dumps(history_of(board), separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def inspect_position(moves: List[str]) -> Dict[str, Any]:
    board = load_position(moves)
    ended = board.is_ended()
    return {
        "rules": "freestyle_15x15_five_or_more",
        "position_id": position_id(board),
        "side_to_move": board.now_playing,
        "terminal": ended,
        "winner": board.winner,
        "board_ascii": board_text(board),
        "moves": history_of(board),
        "legal_moves": [] if ended else [label((x, y)) for x in range(15)
                                         for y in range(15) if board.is_legal((x, y))],
        "threats": {} if ended else scan_threats(board).to_dict(),
    }


def simulate_line(moves: List[str], line: List[str]) -> Dict[str, Any]:
    if not isinstance(line, list) or not 1 <= len(line) <= 32:
        raise ValueError("line must contain 1..32 alternating moves")
    board = load_position(moves)
    initial_id = position_id(board)
    steps = []
    for move in line:
        if board.is_ended():
            raise ValueError("Cannot continue a terminal line")
        side = board.now_playing
        board.play_stone(xy(move))
        terminal = board.is_ended()
        steps.append({"move": label(board.moves[-1]), "side": side,
                      "terminal": terminal, "winner": board.winner,
                      "threats": {} if terminal else scan_threats(board).to_dict()})
    return {"position_id": initial_id, "steps": steps, "board_ascii": board_text(board),
            "terminal": board.is_ended(), "winner": board.winner,
            "scope": "one_requested_line_not_a_forced_win_proof"}


def checked_candidates(board: FastBoard, candidates: List[str]) -> List[str]:
    if board.size != 15 or board.win_len != 5:
        raise ValueError("Only assignment freestyle 15x15 / five-or-more is supported")
    if board.clone().is_ended():
        raise ValueError("Cannot analyze candidates after game end")
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 8:
        raise ValueError("Provide 1..8 candidate moves")
    normalized = [label(xy(move)) for move in candidates]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate candidate moves")
    if any(not board.is_legal(xy(move)) for move in normalized):
        raise ValueError("Candidate is occupied or out of bounds")
    return normalized


class LocalCandidateAnalyzer:
    """Expose the EXISTING AGE 3-ply + budgeted continuation as a baseline."""

    guidance = ("local_continuation uses selective tactical replies, not all legal replies. "
                "Only completed iterations provide a score; visited depth is not completed depth. "
                "A high score is not a global forced-win proof.")

    def __init__(self, node_budget: int = 48, max_plies: int = 6):
        if type(node_budget) is not int or not 0 <= node_budget <= 4096:
            raise ValueError("local node_budget must be in 0..4096 per candidate")
        if type(max_plies) is not int or not 4 <= max_plies <= 12:
            raise ValueError("max_plies must be in 4..12")
        self.node_budget = node_budget
        self.max_plies = max_plies
        self.last_budget: Dict[str, Any] = {}
        self.last_records: Dict[str, Any] = {}

    def __call__(self, board: FastBoard, candidates: List[str]) -> Dict[str, Any]:
        candidates = checked_candidates(board, candidates)
        started = time.perf_counter()
        table = simulate_candidates(board, candidates, depth=3, include_branches=True)
        # Terminal candidates need no continuation. This also avoids searching after a win.
        ongoing = [move for move in candidates if not table[move]["immediate_win"]
                   and len(board.moves) < 224]
        if self.node_budget and ongoing:
            from src.core.continuations import extend_candidates
            extensions = extend_candidates(board, ongoing, node_budget=self.node_budget,
                                           max_total_plies=self.max_plies)
            for move, evidence in extensions.items():
                table[move]["local_continuation"] = evidence
        self.last_budget = {"backend": "existing_age_local", "base_plies": 3,
                            "extra_node_cap_per_candidate": self.node_budget,
                            "requested_total_plies": self.max_plies,
                            "actual_candidates": len(candidates),
                            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}
        self.last_records = {}
        return table


class RapfiCandidateAnalyzer:
    """Analyze EACH candidate from the opponent's turn, then negate its score.

    provider exposes the existing Rapfi.analyze interface. It is injected, keeping
    engine paths/configuration and process management outside these pure tools.
    No fallback to the local baseline on engine failure.
    """

    guidance = ("external_search.root_score is from YOUR original side; positive favors you. "
                "principal_variation starts with your candidate, then opponent replies. "
                "Locally verified terminal outcomes outrank heuristic scores. "
                "Rapfi and the local score_delta have different scales; do not compare magnitudes. "
                "Check the task constraints before using an estimate. Nodes, timing and PV length "
                "are diagnostics, not move quality. "
                "Search is finite and heuristic: even a winning principal variation is NOT a "
                "proof against all legal replies. Missing evidence is an error, not a safe move.")

    def __init__(self, provider: Any, nodes: int = 10000, depth: int = 4,
                 timeout: int = 15):
        if type(nodes) is not int or not 0 <= nodes <= 1000000:
            raise ValueError("nodes must be in 0..1000000 per candidate (0 = depth-limited)")
        if type(depth) is not int or not 1 <= depth <= 16:
            raise ValueError("depth must be in 1..16 after the candidate")
        if type(timeout) is not int or not 1 <= timeout <= 60:
            raise ValueError("timeout must be in 1..60 seconds per candidate")
        self.provider = provider
        self.nodes, self.depth, self.timeout = nodes, depth, timeout
        self.last_budget: Dict[str, Any] = {}
        self.last_records: Dict[str, Any] = {}

    def __call__(self, board: FastBoard, candidates: List[str]) -> Dict[str, Any]:
        candidates = checked_candidates(board, candidates)
        self.last_records = {}
        self.last_budget = {}
        started = time.perf_counter()
        # Keep established immediate-threat fields available to the final LLM prompt.
        table = simulate_candidates(board, candidates, depth=1)
        for move in candidates:
            trial = board.clone()
            trial.play_stone(xy(move))
            if trial.is_ended():
                table[move]["external_search"] = {
                    "status": "terminal_verified_locally", "root_score": None,
                    "terminal_winner": trial.winner, "principal_variation": [move],
                    "completed_depth_after_candidate": 0, "nodes_used": 0,
                    "global_forced_win_proof": False}
                continue
            # Rapfi can legitimately return mate-in-one with zero tree nodes.
            # Verify this exact fact locally and label it as such, not a search.
            winning_replies = table[move].get("opp_immediate_wins", [])
            if winning_replies:
                reply = winning_replies[0]
                trial.play_stone(xy(reply))
                if trial.winner != -board.now_playing:
                    raise RuntimeError(f"{move}: local winning-reply verification failed")
                table[move]["external_search"] = {
                    "status": "opponent_win_in_one_verified_locally", "root_score": None,
                    "terminal_winner": trial.winner, "opponent_best_reply": reply,
                    "principal_variation": [move, reply],
                    "completed_depth_after_candidate": 0, "nodes_used": 0,
                    "global_forced_win_proof": False}
                continue
            record = self.provider.analyze(history_of(trial), nodes=self.nodes,
                                           multipv=1, timeout=self.timeout,
                                           require_evaluation=True, max_depth=self.depth,
                                           start_depth=1)
            self.last_records[move] = record
            lines = record.get("lines", [])
            if not record.get("evaluation_available") or not lines:
                raise RuntimeError(f"{move}: engine returned no evaluation")
            pv = lines[0]
            depth, used = pv.get("depth"), pv.get("totalnodes")
            score = pv.get("eval")
            if type(depth) is not int or depth < 1 or type(used) is not int or used < 1:
                raise RuntimeError(f"{move}: engine did not complete a positive-depth search")
            if type(score) not in (int, float):
                raise RuntimeError(f"{move}: engine score missing")
            continuation = pv.get("bestline", [])
            if (not continuation or not isinstance(continuation, list)
                    or continuation[0] != record.get("best_move")):
                raise RuntimeError(f"{move}: inconsistent principal variation")
            # Verify every PV move under our exact rules, including terminal boundaries.
            for response in continuation:
                if trial.is_ended() or not trial.is_legal(xy(response)):
                    raise RuntimeError(f"{move}: illegal or post-terminal principal variation")
                trial.play_stone(xy(response))
            table[move]["external_search"] = {
                "status": "searched", "root_score": -score,
                "engine_side_score": score, "score_unit": "rapfi_evaluation_not_probability",
                "opponent_best_reply": record["best_move"],
                "principal_variation": [move] + continuation,
                "completed_depth_after_candidate": depth,
                "nodes_used": used, "requested_node_cap": self.nodes,
                "requested_depth_after_candidate": self.depth,
                "elapsed_ms": record.get("elapsed_ms"),
                "pv_terminal_winner": trial.winner,
                "global_forced_win_proof": False,
            }
        self.last_budget = {
            "backend": "rapfi_candidate_conditioned", "local_base_plies": 1,
            "node_cap_per_candidate": self.nodes,
            "requested_depth_after_candidate": self.depth,
            "timeout_seconds_per_candidate": self.timeout,
            "actual_candidates": len(candidates), "engine_calls": len(self.last_records),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        }
        return table


class AnalysisService:
    """The same stateless surface is used by Python, CLI and MCP."""

    def __init__(self, analyzer: Any):
        self.analyzer = analyzer

    def analyze_candidates(self, moves: List[str], candidates: List[str]) -> Dict[str, Any]:
        board = load_position(moves)
        table = self.analyzer(board, candidates)
        return {"position_id": position_id(board), "side": board.now_playing,
                "candidates": table, "budget": self.analyzer.last_budget,
                "engine_provenance": getattr(self.analyzer, "runtime_provenance", {}),
                "interpretation": self.analyzer.guidance}

    def plan_candidates(self, moves, candidates, options, objective, limit=8):
        """Verify objective facts and supplement proposals within caller options.

        Unlike analyze_candidates this is an explicitly different intervention:
        runtime tactical verification + candidate expansion + external estimates.
        """
        from src.tools.objectives import allowed_options, prepare_candidates
        board = load_position(moves)
        options = allowed_options(board, options)
        plan = prepare_candidates(board, candidates, options, objective, limit)
        packet = self.analyze_candidates(moves, plan["candidates"])
        verification = plan["verification"]
        for move, facts in packet["candidates"].items():
            facts["objective_check"] = verification["candidates"][move]
            facts["candidate_source"] = plan["candidate_sources"][move]
        packet["planning"] = {k: v for k, v in plan.items() if k != "verification"}
        packet["planning"].update(allowed_options=options,
            objective_status=verification["status"], objective_spec=verification["spec"],
            verification_scope=verification["scope"],
            qualifying_moves_in_allowed_options=verification["qualifying_moves"],
            no_qualifying_move=verification["status"] == "checked" and not verification["qualifying_moves"])
        return packet
