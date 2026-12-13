"""Explicit runtime configuration, shared by CLI, game runner and MCP."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from src.tools.analysis import LocalCandidateAnalyzer, RapfiCandidateAnalyzer


def add_backend_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--backend", choices=("local", "rapfi"), default="local")
    parser.add_argument("--engine-binary", type=Path)
    parser.add_argument("--engine-config", type=Path)
    parser.add_argument("--nodes", type=int, default=10000)
    parser.add_argument("--depth", type=int, default=4, help="Rapfi depth after candidate")
    parser.add_argument("--timeout", type=int, default=15, help="seconds per engine call")
    parser.add_argument("--local-nodes", type=int, default=48)
    parser.add_argument("--local-plies", type=int, default=6)


def make_analyzer(args):
    if args.backend == "local":
        return LocalCandidateAnalyzer(args.local_nodes, args.local_plies)
    if args.engine_binary is None or args.engine_config is None:
        raise ValueError("rapfi requires explicit --engine-binary and --engine-config")
    binary, config = args.engine_binary.resolve(), args.engine_config.resolve()
    if not binary.is_file() or not config.is_file():
        raise ValueError("Rapfi executable/configuration file does not exist")
    # Reuse the project's tested process/pipe adapter, without its historical paths.
    # The tool itself only depends on an injected provider.analyze interface.
    from benchmarks.memory.gomocup_external import Rapfi
    analyzer = RapfiCandidateAnalyzer(Rapfi(binary, config), nodes=args.nodes,
                                      depth=args.depth, timeout=args.timeout)
    analyzer.runtime_provenance = {
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
        "source": "https://github.com/dotb1ue/rapfi",
        "adapter": "benchmarks.memory.gomocup_external.Rapfi",
        "models_in_engine_directory_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(set(binary.parent.glob("*.bin"))
                               | set(binary.parent.glob("*.nnue"))) if path.is_file()
        },
    }
    return analyzer
