"""Opt-in V2 MCP verification; does not change the original advisor or engine.

A submitted continuation is a hypothesis, never a forced-win proof. Only its
first opponent response is conditioned on; search chooses subsequent replies.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import time

from src.tools.analysis import AnalysisService, load_position, simulate_line
from src.tools.evidence import decision_view
from src.tools.runtime import add_backend_arguments, make_analyzer
from src.common.board_utils import xy
from src.tools.objectives import allowed_options


def validate_counterline(moves, recommended, line):
    if not isinstance(line, list) or not 2 <= len(line) <= 6:
        return {"legal": False, "reason": "Need 2..6 plies beginning with the recommended move and an opponent reply."}
    if line[0] != recommended:
        return {"legal": False, "reason": "Line must start with the recommendation being challenged."}
    try:
        board = load_position(moves)
        for move in line:
            if board.is_ended() or move not in allowed_options(board, None):
                raise ValueError("Line leaves the course legal domain or continues after game end")
            board.play_stone(xy(move))
        result = simulate_line(moves, line)
        return {"legal": True, "terminal": result["terminal"], "winner": result["winner"],
                "scope": "Legal submitted line only; opponent cooperation is not established."}
    except (ValueError, TypeError, IndexError):
        return {"legal": False, "reason": "Illegal coordinate, occupancy, turn continuation, or course option."}


def support_decision(line_check, recommended_score, alternative_score, reply_score):
    """A finite-search support criterion, explicitly not a mathematical proof."""
    return bool(line_check["legal"] and reply_score is not None
                and alternative_score > recommended_score
                and reply_score <= recommended_score + 50)


def verify(analyzer, moves, recommended, alternative, counterline, options):
    board = load_position(moves)
    options = allowed_options(board, options)
    if recommended == alternative or any(m not in options for m in [recommended, alternative]):
        raise ValueError("Need two different permitted candidates")
    full = AnalysisService(analyzer).analyze_candidates(moves, [recommended, alternative])
    records = deepcopy(analyzer.last_records)
    packet = decision_view(full)
    scores = {m: x["score_for_current_player"] for m, x in packet["candidates"].items()}
    check = validate_counterline(moves, recommended, counterline)
    conditional = None
    raw = None
    if check["legal"]:
        prefix = moves + counterline[:2]
        state = load_position(prefix)
        if state.is_ended():
            conditional = 30000 if state.winner == board.now_playing else -30000 if state.winner else 0
        else:
            raw = analyzer.provider.analyze(prefix, nodes=analyzer.nodes, multipv=1,
                timeout=analyzer.timeout, max_depth=analyzer.depth, start_depth=1)
            first = raw["lines"][0]
            if first.get("depth", 0) <= 0 or first.get("totalnodes", 0) <= 0:
                raise RuntimeError("Conditional search has no effective search")
            # Two submitted plies return the turn to the ORIGINAL player.
            conditional = first["eval"]
    result = {"recommended": recommended, "alternative": alternative,
        "deeper_comparison": packet, "submitted_counterline": counterline,
        "line_check": check, "score_after_recommended_and_opponent_reply": conditional,
        "override_supported": support_decision(check, scores[recommended], scores[alternative], conditional),
        "criterion": "Legal counterline, deeper alternative strictly better, and submitted opponent reply no worse for opponent than recommended minimax estimate plus 50 engine units.",
        "limitation": "Finite-search support, not a forced refutation. Only first two submitted plies conditioned; subsequent play searched independently."}
    return result, {"full_result": full, "engine_records": records, "conditional_search": raw}


def main():
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    parser = argparse.ArgumentParser(description=__doc__)
    add_backend_arguments(parser)
    parser.add_argument("--audit-dir", required=True, type=Path)
    args = parser.parse_args()
    if args.backend != "rapfi":
        parser.error("Verification requires Rapfi")
    analyzer = make_analyzer(args)
    server = FastMCP("gomoku-evidence-conflict-v2")

    @server.tool(name="verify_override", annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def tool(moves: list[str], recommended: str, alternative: str,
             counterline: list[str], options: list[str]) -> dict:
        arguments = dict(moves=moves, recommended=recommended, alternative=alternative,
                         counterline=counterline, options=options)
        result, audit = verify(analyzer, **arguments)
        args.audit_dir.mkdir(parents=True, exist_ok=True)
        with (args.audit_dir / f"verification-{time.time_ns()}.json").open("x") as f:
            json.dump({"arguments": arguments, "result": result, **audit}, f, ensure_ascii=False, indent=2)
        return result

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
