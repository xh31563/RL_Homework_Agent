"""Natural-game advisory MCP: root recommendations plus candidate estimates.

No prescribed-shape solver, task answer file, or final-move constraint. The
model may disagree with the tool. Full raw engine records stay in audit files.
"""
import argparse
import json
from pathlib import Path
import time

from src.tools.analysis import AnalysisService, load_position, checked_candidates
from src.tools.evidence import decision_view
from src.tools.objectives import allowed_options
from src.tools.runtime import add_backend_arguments, make_analyzer
from src.core.tools import scan_threats


def advise(analyzer, moves, candidates, options):
    board = load_position(moves)
    options = allowed_options(board, options)
    candidates = checked_candidates(board, candidates)
    if any(move not in options for move in candidates) or len(candidates) > 3:
        raise ValueError("Initial proposals must be 1..3 allowed options")
    threats = scan_threats(board)
    immediate = [m for m in threats.my_win_moves if m in options]
    defensive = [m for m in threats.opp_win_moves if m in options]
    if immediate or defensive:
        recommended = immediate or defensive
        # Search engines legitimately skip the tree for terminal tactics. Expose
        # the local fact instead of inventing positive node/depth records.
        combined = list(dict.fromkeys(candidates + recommended))[:8]
        full = AnalysisService(analyzer).analyze_candidates(moves, combined)
        result = decision_view(full)
        result.update(initial_candidates=candidates, root_recommendations=recommended,
            analyzed_candidates=combined, requested_root_lines=5, returned_evaluated_root_lines=0,
            scope="locally verified immediate win/block candidates; all final choices remain model decisions")
        return result, {"root_record": {"status": "local_immediate_tactics", "my_win_moves": immediate,
            "opponent_win_moves": defensive}, "full_result": full, "engine_records": analyzer.last_records}
    root = analyzer.provider.analyze(moves, nodes=analyzer.nodes, multipv=5,
        timeout=analyzer.timeout, max_depth=analyzer.depth, start_depth=1)
    if not root["lines"]:
        raise RuntimeError("Root recommendation returned no evaluated lines")
    recommended = []
    for line in root["lines"]:
        if line.get("totalnodes", 0) <= 0 or line.get("depth", 0) <= 0 or not line.get("bestline"):
            raise RuntimeError("Root recommendation lacks effective search")
        move = line["bestline"][0]
        if move in options and move not in recommended:
            recommended.append(move)
    if not recommended:
        raise RuntimeError("No root recommendation belongs to caller options")
    combined = list(dict.fromkeys(candidates + recommended))[:8]
    full = AnalysisService(analyzer).analyze_candidates(moves, combined)
    result = decision_view(full)
    result.update(initial_candidates=candidates, root_recommendations=recommended,
        requested_root_lines=5, returned_evaluated_root_lines=len(root["lines"]),
        analyzed_candidates=combined,
        scope="finite general-play estimates; no objective filter or automatic move; unanalysed allowed moves remain legal")
    return result, {"root_record": root, "full_result": full, "engine_records": analyzer.last_records}


def main():
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    parser = argparse.ArgumentParser(description=__doc__)
    add_backend_arguments(parser)
    parser.add_argument("--audit-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.backend != "rapfi":
        parser.error("This advisor requires Rapfi")
    analyzer = make_analyzer(args)
    server = FastMCP("gomocup-general-play-advisor")

    @server.tool(name="advise_position", annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def tool(moves: list[str], candidates: list[str], options: list[str]) -> dict:
        """Recommend legal alternatives and estimate candidates for general play.

        It does not decide the final move or solve a prescribed puzzle objective.
        Scores use the original player's perspective, not win probabilities.
        """
        result, audit = advise(analyzer, moves, candidates, options)
        args.audit_dir.mkdir(parents=True, exist_ok=True)
        with (args.audit_dir / f"advice-{time.time_ns()}.json").open("x") as stream:
            json.dump({"arguments": {"moves": moves, "candidates": candidates, "options": options},
                       "result": result, **audit}, stream, ensure_ascii=False, indent=2)
        return result

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
