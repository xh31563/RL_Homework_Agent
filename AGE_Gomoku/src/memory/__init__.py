"""D4-Symmetric Episodic Memory & Retrograde Blunder Critic package.

Exports the public interfaces of Member C's module for Engine (Member A)
and RSI Evolver / Arena (Member D) integration.
"""
from __future__ import annotations

from src.memory.blunder_critic import BlunderCritic, coord_to_xy, xy_to_coord
from src.memory.store import EpisodicMemoryStore
from src.memory.plans import PlanMemoryStore
from src.memory.symmetry_d4 import (
    apply_transform_patch,
    best_d4_patch_similarity,
    canonicalize_patch,
    extract_patch,
    flatten_patch,
    inverse_transform_local_coord,
    patch_similarity,
    render_patch_ascii,
    transform_local_coord,
)

__author__ = "Member C (D4 Memory & Blunder Critic)"

__all__ = [
    "BlunderCritic",
    "EpisodicMemoryStore",
    "PlanMemoryStore",
    "apply_transform_patch",
    "best_d4_patch_similarity",
    "canonicalize_patch",
    "coord_to_xy",
    "extract_patch",
    "flatten_patch",
    "inverse_transform_local_coord",
    "patch_similarity",
    "render_patch_ascii",
    "transform_local_coord",
    "xy_to_coord",
]
