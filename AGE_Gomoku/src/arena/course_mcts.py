"""Adapt the unmodified course Option1 MCTS to the arena board interface."""
from __future__ import annotations

import builtins
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from random import Random
from typing import Any, List

from src.arena.opponents import BaseOpponent, coord_to_label

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


_COURSE_MCTS = Path(__file__).resolve().parents[3] / "RL26Fall_final_project" / "Option1" / "MCTS"


def _load_course_module(name, course_import=builtins.__import__):
    spec = spec_from_file_location(f"_course_option1_{name}", _COURSE_MCTS / f"{name}.py")
    module = module_from_spec(spec)
    module.__dict__["__builtins__"] = dict(vars(builtins), __import__=course_import)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def _course_dependencies():
    # Option1 and Option2 both have a top-level ChessBoard.py.
    return {name: _load_course_module(name) for name in ("ChessBoard", "Node")}


def _new_agent(board, max_searches, rng):
    dependencies = _course_dependencies()

    def course_import(name, *args, **kwargs):
        if name in dependencies:
            return dependencies[name]
        if name == "random":
            return rng
        return builtins.__import__(name, *args, **kwargs)

    module = _load_course_module("Agent", course_import)
    return module.Agent(size=board.size, win_len=board.win_len, max_searches=max_searches)


class CourseMCTSOpponent(BaseOpponent):
    """Retain the course root across turns and isolate each game's RNG."""

    def __init__(self, max_searches: int, seed: int = 26):
        if max_searches < 1:
            raise ValueError("The Option1 search budget must be positive.")
        super().__init__(name=f"Option1-MCTS-{max_searches}")
        self.max_searches = max_searches
        self.seed = seed
        self.reset()

    def reset(self) -> None:
        super().reset()
        self._rng = Random(self.seed)
        self._agent = None

    def choose_move(self, board: Any, options: List[str]) -> str:
        if not board.moves:
            # The course search requires a preceding move to expand its root.
            center = board.size // 2
            return coord_to_label((center, center))
        if self._agent is None:
            self._agent = _new_agent(board, self.max_searches, self._rng)
        course = self._agent
        prefix = board.moves[:-1]
        existing = course.chess_board.moves
        if existing != prefix[:len(existing)]:
            raise ValueError("Option1 MCTS requires a continuous game. Call reset() before a new game.")
        for move in prefix[len(existing):]:
            course.update_root(move)
        choice = coord_to_label(course.search(board.moves[-1]))
        if choice not in options:
            raise ValueError(f"Option1 MCTS produced {choice}, outside the arena candidates.")
        return choice
