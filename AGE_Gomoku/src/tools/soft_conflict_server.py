"""Advisory conflict comparison; preserves the strict predecessor separately."""
import argparse
import json
from pathlib import Path
import time

from src.tools.conflict_server import verify
from src.tools.runtime import add_backend_arguments, make_analyzer


def compare(analyzer, **arguments):
    result, audit = verify(analyzer, **arguments)
    result.pop("override_supported")
    result.pop("criterion")
    scores = result["deeper_comparison"]["candidates"]
    recommended, alternative = arguments["recommended"], arguments["alternative"]
    delta = (scores[alternative]["score_for_current_player"]
             - scores[recommended]["score_for_current_player"])
    result.update(alternative_minus_recommended=delta,
                  comparison=("alternative_higher" if delta > 0 else "recommendation_higher" if delta < 0 else "tie"),
                  decision_policy="advisory_only_original_legal_choices_unchanged",
                  line_policy="Missing or invalid line has no veto over a move. Scores come from independent candidate searches.")
    return result, audit


def main():
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    parser = argparse.ArgumentParser(description=__doc__)
    add_backend_arguments(parser)
    parser.add_argument("--audit-dir", required=True, type=Path)
    args = parser.parse_args()
    if args.backend != "rapfi":
        parser.error("Comparison requires Rapfi")
    analyzer = make_analyzer(args)
    server = FastMCP("gomoku-advisory-conflict-v2")

    @server.tool(name="verify_override", annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    def tool(moves: list[str], recommended: str, alternative: str,
             counterline: list[str], options: list[str]) -> dict:
        arguments = dict(moves=moves, recommended=recommended, alternative=alternative,
                         counterline=counterline, options=options)
        result, audit = compare(analyzer, **arguments)
        args.audit_dir.mkdir(parents=True, exist_ok=True)
        with (args.audit_dir / f"comparison-{time.time_ns()}.json").open("x") as f:
            json.dump({"arguments": arguments, "result": result, **audit}, f, ensure_ascii=False, indent=2)
        return result

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
