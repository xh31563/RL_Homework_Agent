"""30-Puzzle Freestyle Gomoku Tactical Benchmark package.

30 题五子棋战术谜题基准库包，暴露 `load_puzzles`、`evaluate_puzzles` 与 `verify_all_puzzles`。
"""
from __future__ import annotations

from benchmarks.puzzles.puzzle_runner import (
    DEFAULT_PUZZLES_PATH,
    board_candidates,
    coord_to_xy,
    evaluate_puzzles,
    load_puzzles,
    replay_board,
    verify_all_puzzles,
    verify_puzzle,
    xy_to_coord,
)

__author__ = "Member B (Skills & Tactical Puzzles)"

__all__ = [
    "DEFAULT_PUZZLES_PATH",
    "load_puzzles",
    "evaluate_puzzles",
    "verify_puzzle",
    "verify_all_puzzles",
    "replay_board",
    "board_candidates",
    "coord_to_xy",
    "xy_to_coord",
]
