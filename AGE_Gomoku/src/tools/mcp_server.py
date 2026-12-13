"""Optional MCP stdio adapter, using the official Python MCP SDK.

Requires Python 3.10+ and `pip install -r requirements-mcp.txt`.
No API credentials, game mutations, file access or network actions are tools.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from typing import List, Literal, Optional

from src.tools.analysis import AnalysisService, inspect_position, simulate_line
from src.tools.evidence import decision_view
from src.tools.runtime import add_backend_arguments, make_analyzer


def build_server(analyzer, audit_dir=None):
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
    except ImportError as exc:
        raise RuntimeError("MCP requires Python 3.10+ and requirements-mcp.txt; "
                           "the Python/CLI tools need no MCP dependency") from exc

    server = FastMCP("gomoku-candidate-analysis")
    service = AnalysisService(analyzer)
    annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                  idempotentHint=True, openWorldHint=False)

    @server.tool(name="inspect_position", annotations=annotations)
    def inspect_tool(moves: List[str]) -> dict:
        """Read a freestyle 15x15 position from its chronological A1..O15 history."""
        return inspect_position(moves)

    @server.tool(name="simulate_line", annotations=annotations)
    def line_tool(moves: List[str], line: List[str]) -> dict:
        """Try 1..32 alternating moves on a copy; a single line is not a win proof."""
        return simulate_line(moves, line)

    @server.tool(name="analyze_candidates", annotations=annotations)
    def analyze_tool(moves: List[str], candidates: List[str],
                     view: Literal["full", "decision"] = "full") -> dict:
        """Compare 1..8 candidates with the configured bounded search backend.

        All scores use the original side's perspective; positive favors that side.
        For Rapfi use view="decision" for compact single-perspective evidence;
        view="full" retains diagnostic detail for existing callers.
        Principal variations are legal sampled continuations, not forced-win proofs.
        An engine failure is an error; no local fallback is silently substituted.
        """
        full_result = service.analyze_candidates(moves, candidates)
        result = decision_view(full_result) if view == "decision" else full_result
        arguments = {"moves": moves, "candidates": candidates}
        if view != "full":
            arguments["view"] = view
        if audit_dir is not None:
            destination = Path(audit_dir)
            destination.mkdir(parents=True, exist_ok=True)
            with (destination / f"analysis-{time.time_ns()}.json").open("x") as stream:
                json.dump({"arguments": arguments, "result": result,
                           "full_result": full_result, "engine_records": analyzer.last_records},
                          stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        return result

    @server.tool(name="plan_candidates", annotations=annotations)
    def plan_tool(moves: List[str], candidates: List[str], objective: str,
                  options: Optional[List[str]] = None, limit: int = 8,
                  view: Literal["full", "decision"] = "full") -> dict:
        """Check supported tactical goals, add legal alternatives, then analyze.

        options is the caller's exact allowed move list; when omitted use the
        course's radius-1 neighborhood. Objective checks are bounded shape/VCF
        predicates, separate from engine scores; unsupported text stays unknown.
        This tool never chooses a final move. decision requires Rapfi backend.
        """
        full_result = service.plan_candidates(moves, candidates, options, objective, limit)
        result = decision_view(full_result) if view == "decision" else full_result
        if audit_dir is not None:
            destination = Path(audit_dir)
            destination.mkdir(parents=True, exist_ok=True)
            with (destination / f"planning-{time.time_ns()}.json").open("x") as stream:
                json.dump({"tool": "plan_candidates", "arguments": {
                    "moves": moves, "candidates": candidates, "options": options,
                    "objective": objective, "limit": limit, "view": view},
                    "result": result, "full_result": full_result,
                    "engine_records": analyzer.last_records}, stream, ensure_ascii=False, indent=2)
        return result

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_backend_arguments(parser)
    parser.add_argument("--audit-dir", type=Path, help="optional local engine transcript directory")
    args = parser.parse_args()
    build_server(make_analyzer(args), args.audit_dir).run(transport="stdio")


if __name__ == "__main__":
    main()
