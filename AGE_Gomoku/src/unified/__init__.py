"""Unified Agent Factory, Opponent Registry, Evaluation Runner, Result Schema v2, and History Indexer."""
from __future__ import annotations

from typing import Any

from src.unified.agent_factory import (
    LEGACY_ABLATION_PRESETS,
    MCPCandidateAnalyzer,
    ORTHOGONAL_ABLATION_PRESETS,
    SKILL_LIBRARY_DIRS,
    UNIFIED_ABLATION_PRESETS,
    AgentSpec,
    build_unified_agent,
    get_preset_spec,
)
from src.unified.eval_runner import (
    DEFAULT_BALANCED_PREFIXES,
    build_specs_from_names,
    run_unified_evaluation,
)
from src.unified.opponents_registry import (
    OPPONENT_SPECS,
    SUPPORTED_OPPONENT_NAMES,
    RapfiArenaOpponent,
    build_unified_opponent,
    resolve_opponent_id,
)
from src.unified.result_schema import (
    RESULT_SCHEMA_VERSION,
    build_arena_metrics,
    build_arena_metrics_from_games,
    build_paired_comparison,
    build_puzzle_metrics,
    build_telemetry_metrics,
    compute_mcnemar_exact_p,
    validate_result_v2,
)

__all__ = [
    "AgentSpec",
    "DEFAULT_BALANCED_PREFIXES",
    "LEGACY_ABLATION_PRESETS",
    "MCPCandidateAnalyzer",
    "OPPONENT_SPECS",
    "ORTHOGONAL_ABLATION_PRESETS",
    "RESULT_SCHEMA_VERSION",
    "SKILL_LIBRARY_DIRS",
    "SUPPORTED_OPPONENT_NAMES",
    "UNIFIED_ABLATION_PRESETS",
    "RapfiArenaOpponent",
    "build_arena_metrics",
    "build_arena_metrics_from_games",
    "build_historical_index",
    "build_paired_comparison",
    "build_puzzle_metrics",
    "build_specs_from_names",
    "build_telemetry_metrics",
    "build_unified_agent",
    "build_unified_opponent",
    "collect_all_historical_experiments",
    "compute_mcnemar_exact_p",
    "get_preset_spec",
    "resolve_opponent_id",
    "run_unified_evaluation",
    "validate_result_v2",
    "verify_historical_index",
]


def __getattr__(name: str) -> Any:
    if name in {
        "build_historical_index",
        "collect_all_historical_experiments",
        "verify_historical_index",
    }:
        from src.unified import history_indexer

        return getattr(history_indexer, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
