"""Multi-Tier Arena & Evaluation package for AGE-Gomoku.

Exports tiered opponents (Random, RuleGreedy, Pure-Python MCTS, Option3 Baseline, Human CLI)
and match/series/ablation runners.
"""
from __future__ import annotations

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

from .evaluator import run_ablation_matrix, run_match, run_series
from .opponents import (
    BaseOpponent,
    BaselineOption3HarnessOpponent,
    HumanCLIOpponent,
    PurePythonMCTSOpponent,
    RandomAdjacentOpponent,
    RuleGreedyOpponent,
    simulate_option3_one_ply,
)

__all__ = [
    "BaseOpponent",
    "RandomAdjacentOpponent",
    "RuleGreedyOpponent",
    "PurePythonMCTSOpponent",
    "BaselineOption3HarnessOpponent",
    "HumanCLIOpponent",
    "simulate_option3_one_ply",
    "run_match",
    "run_series",
    "run_ablation_matrix",
]
