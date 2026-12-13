"""Stateless analysis CLI: python3 -m src.tools.cli --help."""
from __future__ import annotations

import argparse
import json

from src.tools.analysis import AnalysisService, inspect_position, simulate_line
from src.tools.runtime import add_backend_arguments, make_analyzer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inspect", "line", "analyze", "plan"))
    parser.add_argument("--moves", nargs="*", default=[])
    parser.add_argument("--line", nargs="+", default=[])
    parser.add_argument("--candidates", nargs="+", default=[])
    parser.add_argument("--options", nargs="+")
    parser.add_argument("--objective", default="")
    add_backend_arguments(parser)
    args = parser.parse_args()
    if args.action == "inspect":
        result = inspect_position(args.moves)
    elif args.action == "line":
        result = simulate_line(args.moves, args.line)
    else:
        analyzer = make_analyzer(args)
        service = AnalysisService(analyzer)
        result = (service.plan_candidates(args.moves, args.candidates, args.options, args.objective)
                  if args.action == "plan" else service.analyze_candidates(args.moves, args.candidates))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
