"""Gated Recursive Self-Improvement (RSI) Evolution package for AGE-Gomoku.

Exports `SkillEvolver` and `RSIEvolutionLoop` supporting snapshot-mutate-validate-promote/rollback.
"""
from __future__ import annotations

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

from .evolver import SkillEvolver, compute_unified_diff
from .rsi_loop import RSIEvolutionLoop

__all__ = ["SkillEvolver", "RSIEvolutionLoop", "compute_unified_diff"]
