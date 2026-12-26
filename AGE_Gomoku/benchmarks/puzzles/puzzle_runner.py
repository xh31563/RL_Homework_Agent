"""30-Puzzle Tactical Benchmark loader, mathematical verifier, and evaluator.

30 题战术谜题基准库加载器、数学合法性验证器与并发评测器：
- `load_puzzles(path=None)`：加载 `puzzles_v1.json` 为 `List[PuzzleCase]`；
- `verify_puzzle(puzzle)`：在 15×15 无禁手棋盘上回放每一步棋，严格校验越界、重复、
  未提前终局、行棋方一致性、候选邻接合法性，以及每类题型对应的精确战术性质
  （连五、冲四/跳四防守、活三防守、双三/四三/双四造杀、反杀优先与中盘攻守急所）；
- `evaluate_puzzles(choose_fn, puzzles=None, max_workers=1)`：支持 `ThreadPoolExecutor`
  并发评测 Agent 或纯函数决策器，统计总体准确率、分类准确率、Token 消耗与错题清单。
"""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.common.schemas import PuzzleCase, TurnTrace
from src.core.llm_client import LLMRequestError, LLMResponseError

__author__ = "Member B (Skills & Tactical Puzzles)"

DEFAULT_PUZZLES_PATH = Path(__file__).resolve().parent / "puzzles_v1.json"

_COORD_RE = re.compile(r"^[A-O](?:[1-9]|1[0-5])$")
_DIRECTIONS: Tuple[Tuple[int, int], ...] = ((1, 0), (0, 1), (1, 1), (1, -1))
_DIAGONAL_DIRS: Tuple[Tuple[int, int], ...] = ((1, 1), (1, -1))


def _import_chessboard_cls() -> Any:
    """Import Option2/ChessBoard.py if available; otherwise return a compatible stdlib class."""
    option2_dir = Path(__file__).resolve().parents[3] / "RL26Fall_final_project" / "Option2"
    if option2_dir.exists() and str(option2_dir) not in sys.path:
        sys.path.insert(0, str(option2_dir))
    try:
        from ChessBoard import ChessBoard  # type: ignore
        return ChessBoard
    except Exception:
        return _FallbackChessBoard


class _FallbackChessBoard:
    """Pure-stdlib fallback matching Option2/ChessBoard.py's exact API."""

    def __init__(self, size: int = 15, win_len: int = 5) -> None:
        self.size = size
        self.win_len = win_len
        self.board: List[List[int]] = [[0 for _ in range(size)] for _ in range(size)]
        self.moves: List[Tuple[int, int]] = []
        self.now_playing: int = 1
        self.winner: int = 0

    def is_legal(self, move: Tuple[int, int]) -> bool:
        i, j = move
        return 0 <= i < self.size and 0 <= j < self.size and self.board[i][j] == 0

    def play_stone(self, move: Tuple[int, int]) -> None:
        if self.is_legal(move):
            self.board[move[0]][move[1]] = self.now_playing
            self.moves.append(move)
            self.now_playing = -self.now_playing

    def get_state(self) -> List[List[int]]:
        return self.board

    def adjacent_vacancies(self) -> Set[Tuple[int, int]]:
        vacancies: Set[Tuple[int, int]] = set()
        if self.moves:
            for mx, my in self.moves:
                for dx in (-1, 0, 1):
                    nx = mx + dx
                    if 0 <= nx < self.size:
                        for dy in (-1, 0, 1):
                            ny = my + dy
                            if 0 <= ny < self.size and self.board[nx][ny] == 0:
                                vacancies.add((nx, ny))
        return vacancies

    def is_ended(self) -> bool:
        if not self.moves:
            return False
        lx, ly = self.moves[-1]
        color = -self.now_playing
        for dx, dy in _DIRECTIONS:
            count = 1
            for step in (1, -1):
                k = 1
                while True:
                    nx, ny = lx + step * k * dx, ly + step * k * dy
                    if 0 <= nx < self.size and 0 <= ny < self.size and self.board[nx][ny] == color:
                        count += 1
                        k += 1
                    else:
                        break
            if count >= self.win_len:
                self.winner = color
                return True
        return len(self.moves) == self.size * self.size


ChessBoardCls = _import_chessboard_cls()


def coord_to_xy(move: str) -> Tuple[int, int]:
    """Convert 'A1'..'O15' coordinate string to 0-indexed `(x, y)` tuple."""
    if not isinstance(move, str) or not _COORD_RE.fullmatch(move):
        raise ValueError(f"Invalid coordinate {move!r}; expected A1..O15")
    return ord(move[0]) - ord("A"), int(move[1:]) - 1


def xy_to_coord(xy: Tuple[int, int]) -> str:
    """Convert 0-indexed `(x, y)` tuple to 'A1'..'O15' coordinate string."""
    x, y = xy
    if not (0 <= x < 15 and 0 <= y < 15):
        raise ValueError(f"Out of bounds coordinate {xy!r}")
    return chr(ord("A") + x) + str(y + 1)


def board_candidates(board: Any) -> List[str]:
    """Return sorted legal candidate moves matching `Option2/game.py:candidates`."""
    if not board.moves:
        center = board.size // 2
        return [xy_to_coord((center, center))]
    return sorted(xy_to_coord(p) for p in board.adjacent_vacancies())


def replay_board(moves: List[str]) -> Any:
    """Replay a move list onto a fresh 15x15 ChessBoard, validating legality and non-early-end."""
    board = ChessBoardCls(size=15, win_len=5)
    for idx, mv in enumerate(moves):
        pt = coord_to_xy(mv)
        if not board.is_legal(pt):
            raise ValueError(f"Illegal or duplicate move at ply {idx + 1}: {mv}")
        board.play_stone(pt)
        if board.is_ended():
            raise ValueError(f"Game already ended early at ply {idx + 1} ({mv}), winner={board.winner}")
    return board


# ---------------------------------------------------------------------------
# Exact Freestyle Gomoku Tactical Analyzer (used for puzzle mathematical proof)
# ---------------------------------------------------------------------------


def _line_max_run(matrix: List[List[int]], x: int, y: int, dx: int, dy: int, color: int) -> int:
    """Compute consecutive stone length passing through `(x, y)` along `(dx, dy)` assuming `matrix[x][y] == color`."""
    size = len(matrix)
    count = 1
    for sign in (1, -1):
        k = 1
        while True:
            nx, ny = x + sign * k * dx, y + sign * k * dy
            if 0 <= nx < size and 0 <= ny < size and matrix[nx][ny] == color:
                count += 1
                k += 1
            else:
                break
    return count


def _is_win_at(matrix: List[List[int]], x: int, y: int, color: int, direction: Optional[Tuple[int, int]] = None) -> bool:
    """Check if placing `color` at empty `(x, y)` forms >= 5 in a row (optionally restricted to one direction)."""
    if matrix[x][y] != 0:
        return False
    dirs = (direction,) if direction is not None else _DIRECTIONS
    for dx, dy in dirs:
        if _line_max_run(matrix, x, y, dx, dy, color) >= 5:
            return True
    return False


def find_win_moves(matrix: List[List[int]], color: int, direction: Optional[Tuple[int, int]] = None) -> List[Tuple[int, int]]:
    """Return all empty cells where `color` wins immediately (5+ in a row)."""
    size = len(matrix)
    wins: List[Tuple[int, int]] = []
    for x in range(size):
        for y in range(size):
            if matrix[x][y] == 0 and _is_win_at(matrix, x, y, color, direction=direction):
                wins.append((x, y))
    return wins


def _line_win_cells_through(
    matrix: List[List[int]], x: int, y: int, dx: int, dy: int, color: int
) -> List[Tuple[int, int]]:
    """Find empty cells within distance 4 of `(x, y)` along `(dx, dy)` that would win for `color`."""
    size = len(matrix)
    wins: List[Tuple[int, int]] = []
    for k in range(-4, 5):
        if k == 0:
            continue
        nx, ny = x + k * dx, y + k * dy
        if 0 <= nx < size and 0 <= ny < size and matrix[nx][ny] == 0:
            if _line_max_run(matrix, nx, ny, dx, dy, color) >= 5:
                wins.append((nx, ny))
    return wins


def move_creates_open_four_on_dir(
    matrix: List[List[int]], x: int, y: int, dx: int, dy: int, color: int
) -> bool:
    """Return True if placing `color` at `(x, y)` (non-winning) yields >= 2 win cells on `(dx, dy)`."""
    if matrix[x][y] != 0:
        return False
    if _line_max_run(matrix, x, y, dx, dy, color) >= 5:
        return False
    matrix[x][y] = color
    try:
        win_cells = _line_win_cells_through(matrix, x, y, dx, dy, color)
        return len(win_cells) >= 2
    finally:
        matrix[x][y] = 0


def find_open_three_extensions(
    matrix: List[List[int]], color: int, dirs: Tuple[Tuple[int, int], ...] = _DIRECTIONS
) -> List[Tuple[Tuple[int, int], Tuple[int, int]]]:
    """Return list of `(extension_cell, direction)` where `color` can immediately create an open-four.

    若存在空位 `q`，使 `color` 落子于 `q` 即可在方向 `d` 上形成活四（至少 2 个连五点），
    则当前棋面在该方向上存在严格的活三（兼容连活三 `_OOO_` 与跳活三 `_O_OO_`）。
    """
    size = len(matrix)
    found: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []
    for dx, dy in dirs:
        for x in range(size):
            for y in range(size):
                if matrix[x][y] == 0 and move_creates_open_four_on_dir(matrix, x, y, dx, dy, color):
                    found.append(((x, y), (dx, dy)))
    return found


def classify_move_fork(matrix: List[List[int]], x: int, y: int, color: int) -> Dict[str, Any]:
    """Analyze what tactical threats placing `color` at `(x, y)` immediately creates."""
    if matrix[x][y] != 0:
        raise ValueError(f"Cell {(x, y)} is already occupied")

    wins_immediately = _is_win_at(matrix, x, y, color)
    if wins_immediately:
        return {
            "wins_immediately": True,
            "win_squares_after": [],
            "rush_four_dirs": [],
            "open_four_dirs": [],
            "open_three_dirs": [],
            "is_double_four": False,
            "is_4_3_fork": False,
            "is_3_3_fork": False,
            "is_any_fork": False,
        }

    matrix[x][y] = color
    try:
        rush_four_dirs: List[Tuple[int, int]] = []
        open_four_dirs: List[Tuple[int, int]] = []
        open_three_dirs: List[Tuple[int, int]] = []
        all_win_squares: Set[Tuple[int, int]] = set()

        for dx, dy in _DIRECTIONS:
            win_cells = _line_win_cells_through(matrix, x, y, dx, dy, color)
            if win_cells:
                rush_four_dirs.append((dx, dy))
                all_win_squares.update(win_cells)
                if len(win_cells) >= 2:
                    open_four_dirs.append((dx, dy))
            else:
                # Check if any empty cell within distance 3 along (dx, dy) turns this line into an open-four
                size = len(matrix)
                has_open_three = False
                for k in range(-3, 4):
                    if k == 0:
                        continue
                    nx, ny = x + k * dx, y + k * dy
                    if 0 <= nx < size and 0 <= ny < size and matrix[nx][ny] == 0:
                        if move_creates_open_four_on_dir(matrix, nx, ny, dx, dy, color):
                            has_open_three = True
                            break
                if has_open_three:
                    open_three_dirs.append((dx, dy))

        is_double_four = len(all_win_squares) >= 2
        is_4_3_fork = len(rush_four_dirs) >= 1 and len(open_three_dirs) >= 1
        is_3_3_fork = len(open_three_dirs) >= 2
        return {
            "wins_immediately": False,
            "win_squares_after": sorted(xy_to_coord(p) for p in all_win_squares),
            "rush_four_dirs": rush_four_dirs,
            "open_four_dirs": open_four_dirs,
            "open_three_dirs": open_three_dirs,
            "is_double_four": is_double_four,
            "is_4_3_fork": is_4_3_fork,
            "is_3_3_fork": is_3_3_fork,
            "is_any_fork": is_double_four or is_4_3_fork or is_3_3_fork,
        }
    finally:
        matrix[x][y] = 0


def find_fork_points(matrix: List[List[int]], color: int) -> List[str]:
    """Return sorted coordinates where `color` can create a 4-4, 4-3, or 3-3 fork."""
    size = len(matrix)
    forks: List[str] = []
    for x in range(size):
        for y in range(size):
            if matrix[x][y] != 0:
                continue
            # Only consider cells near existing stones to keep verification fast
            near = False
            for dx in (-2, -1, 0, 1, 2):
                for dy in (-2, -1, 0, 1, 2):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < size and 0 <= ny < size and matrix[nx][ny] == color:
                        near = True
                        break
                if near:
                    break
            if not near:
                continue
            info = classify_move_fork(matrix, x, y, color)
            if info["is_any_fork"]:
                forks.append(xy_to_coord((x, y)))
    return sorted(forks)


def verify_puzzle(puzzle: PuzzleCase) -> Dict[str, Any]:
    """Mathematically verify a PuzzleCase's board legality and claimed tactical property.

    Raises `AssertionError` or `ValueError` if any invariant fails; returns a diagnostic dict.
    """
    board = replay_board(puzzle.moves)
    expected_side = 1 if len(puzzle.moves) % 2 == 0 else -1
    if puzzle.side_to_move != expected_side:
        raise AssertionError(
            f"[{puzzle.puzzle_id}] side_to_move={puzzle.side_to_move} mismatches ply count "
            f"{len(puzzle.moves)} (expected {expected_side})"
        )
    if board.now_playing != puzzle.side_to_move:
        raise AssertionError(f"[{puzzle.puzzle_id}] board.now_playing mismatch")
    if not puzzle.best_moves:
        raise AssertionError(f"[{puzzle.puzzle_id}] best_moves must be non-empty")

    legal_options = set(board_candidates(board))
    for mv in puzzle.best_moves + puzzle.acceptable_moves:
        pt = coord_to_xy(mv)
        if not board.is_legal(pt):
            raise AssertionError(f"[{puzzle.puzzle_id}] move {mv} is not legal on board")
        if mv not in legal_options:
            raise AssertionError(
                f"[{puzzle.puzzle_id}] move {mv} is not in adjacent_vacancies() options"
            )

    me = puzzle.side_to_move
    opp = -me
    matrix = board.board
    my_wins_before = [xy_to_coord(p) for p in find_win_moves(matrix, me)]
    opp_wins_before = [xy_to_coord(p) for p in find_win_moves(matrix, opp)]
    opp_diag_wins_before = [
        xy_to_coord(p)
        for d in _DIAGONAL_DIRS
        for p in find_win_moves(matrix, opp, direction=d)
    ]
    opp_open3_before = find_open_three_extensions(matrix, opp)
    opp_diag_open3_before = find_open_three_extensions(matrix, opp, dirs=_DIAGONAL_DIRS)
    opp_forks_before = find_fork_points(matrix, opp)

    cat = puzzle.category
    if cat == "diagonal_defense":
        if my_wins_before:
            raise AssertionError(f"[{puzzle.puzzle_id}] side to move already has win {my_wins_before}")
        if not (opp_diag_wins_before or opp_diag_open3_before):
            raise AssertionError(f"[{puzzle.puzzle_id}] no genuine diagonal threat found for opponent")
        for mv in puzzle.best_moves:
            x, y = coord_to_xy(mv)
            matrix[x][y] = me
            try:
                rem_wins = find_win_moves(matrix, opp)
                rem_diag_open3 = find_open_three_extensions(matrix, opp, dirs=_DIAGONAL_DIRS)
                if opp_diag_wins_before and rem_wins:
                    raise AssertionError(f"[{puzzle.puzzle_id}] best_move {mv} fails to block opp win {rem_wins}")
                if not opp_diag_wins_before and rem_diag_open3:
                    raise AssertionError(f"[{puzzle.puzzle_id}] best_move {mv} fails to block diagonal open-three")
            finally:
                matrix[x][y] = 0

    elif cat == "jump_threat_defense":
        if my_wins_before:
            raise AssertionError(f"[{puzzle.puzzle_id}] side to move already has win {my_wins_before}")
        if not (opp_wins_before or opp_open3_before):
            raise AssertionError(f"[{puzzle.puzzle_id}] no genuine jump-four or jump-three threat found")
        for mv in puzzle.best_moves:
            x, y = coord_to_xy(mv)
            matrix[x][y] = me
            try:
                rem_wins = find_win_moves(matrix, opp)
                rem_open3 = find_open_three_extensions(matrix, opp)
                if opp_wins_before and rem_wins:
                    raise AssertionError(f"[{puzzle.puzzle_id}] best_move {mv} fails to block jump-four")
                if not opp_wins_before and rem_open3:
                    raise AssertionError(f"[{puzzle.puzzle_id}] best_move {mv} fails to neutralize jump-three")
            finally:
                matrix[x][y] = 0

    elif cat == "fork_creation":
        if my_wins_before or opp_wins_before:
            raise AssertionError(
                f"[{puzzle.puzzle_id}] fork puzzle should not have immediate wins before move "
                f"(my={my_wins_before}, opp={opp_wins_before})"
            )
        for mv in puzzle.best_moves:
            x, y = coord_to_xy(mv)
            info = classify_move_fork(matrix, x, y, me)
            if not info["is_any_fork"]:
                raise AssertionError(f"[{puzzle.puzzle_id}] best_move {mv} does not create a verified fork: {info}")

    elif cat == "counter_attack_vs_defense":
        if not (opp_wins_before or opp_open3_before):
            raise AssertionError(f"[{puzzle.puzzle_id}] opponent has no active threat to counter-attack against")
        for mv in puzzle.best_moves:
            x, y = coord_to_xy(mv)
            info = classify_move_fork(matrix, x, y, me)
            if opp_wins_before:
                if not info["wins_immediately"]:
                    raise AssertionError(
                        f"[{puzzle.puzzle_id}] opp has immediate win {opp_wins_before}, "
                        f"so best_move {mv} must win immediately"
                    )
            else:
                if not (info["wins_immediately"] or info["is_double_four"]):
                    raise AssertionError(
                        f"[{puzzle.puzzle_id}] best_move {mv} must win immediately or create unstoppable open/double-four"
                    )

    elif cat == "midgame_tempo":
        if my_wins_before or opp_wins_before:
            raise AssertionError(f"[{puzzle.puzzle_id}] midgame_tempo should not have immediate wins")
        if opp_open3_before:
            raise AssertionError(f"[{puzzle.puzzle_id}] midgame_tempo should not have urgent opp open-three")
        for mv in puzzle.best_moves:
            if mv not in opp_forks_before:
                raise AssertionError(
                    f"[{puzzle.puzzle_id}] best_move {mv} is not an opponent fork point ({opp_forks_before})"
                )
            x, y = coord_to_xy(mv)
            info = classify_move_fork(matrix, x, y, me)
            if not (info["open_three_dirs"] or info["rush_four_dirs"] or info["is_any_fork"]):
                raise AssertionError(
                    f"[{puzzle.puzzle_id}] best_move {mv} blocks opp fork but does not seize initiative"
                )
    else:
        raise AssertionError(f"[{puzzle.puzzle_id}] unknown category {cat!r}")

    return {
        "puzzle_id": puzzle.puzzle_id,
        "category": cat,
        "verified": True,
        "my_wins_before": my_wins_before,
        "opp_wins_before": opp_wins_before,
        "opp_forks_before": opp_forks_before,
    }


def load_puzzles(path: Optional[str] = None) -> List[PuzzleCase]:
    """Load tactical puzzles from JSON into `List[PuzzleCase]` (also supports Member A `cases_v*.json`)."""
    target = Path(path).resolve() if path else DEFAULT_PUZZLES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    items = raw["puzzles"] if isinstance(raw, dict) and "puzzles" in raw else raw
    cases: List[PuzzleCase] = []
    for item in items:
        if "puzzle_id" not in item and "id" in item and "side" in item:
            cases.append(
                PuzzleCase(
                    puzzle_id=str(item["id"]),
                    category=str(item.get("category", "tactical")),
                    description=f"Member A {item.get('category', 'tactical')} case ({item.get('objective', '')})",
                    moves=list(item["moves"]),
                    side_to_move=int(item["side"]),
                    best_moves=list(item.get("best_moves", [])),
                    acceptable_moves=list(item.get("acceptable_moves", [])),
                    explanation=str(item.get("explanation", "")),
                    difficulty=item.get("difficulty"),
                    split=item.get("split"),
                    regression_group=item.get("regression_group"),
                    objective="",
                )
            )
        else:
            cases.append(PuzzleCase.from_dict(item))
    return cases


def verify_all_puzzles(puzzles: Optional[List[PuzzleCase]] = None) -> List[Dict[str, Any]]:
    """Verify every puzzle in the suite and return verification summaries."""
    suite = puzzles if puzzles is not None else load_puzzles()
    return [verify_puzzle(p) for p in suite]


def _empty_decision_meta() -> Dict[str, Any]:
    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "api_calls": 0,
        "latency_ms": 0,
        "active_skills": [],
        "skill_routing_reason": "",
        "model_proposed_moves": [],
        "proposed_moves": [],
        "model_selected_move": None,
        "simulation_table": {},
        "fast_path": None,
        "safety_retried": False,
        "safety_reason": None,
        "token_usage_estimated": False,
        "forcing_proofs": {},
        "forcing_guard_move": None,
        "skill_candidate_checks": [],
        "skill_checked_candidates": [],
        "rationale": "",
    }


def _extract_decision_and_meta(raw_result: Any, caller_obj: Any, allow_last_trace: bool) -> Tuple[str, Dict[str, Any]]:
    """Normalize return values from `choose_fn(board, options)` into `(move, meta_dict)`."""
    meta = _empty_decision_meta()

    def _merge_trace(trace_obj: Any) -> None:
        if isinstance(trace_obj, TurnTrace):
            trace_obj = vars(trace_obj)
        if isinstance(trace_obj, dict):
            meta.update({key: trace_obj[key] for key in meta if key in trace_obj})
            for key in ("prompt_tokens", "completion_tokens", "api_calls", "latency_ms"):
                meta[key] = int(meta[key])
            meta["active_skills"] = list(meta["active_skills"])
            meta["rationale"] = str(meta["rationale"])

    if isinstance(raw_result, str):
        move = raw_result.strip()
        if allow_last_trace:
            owner = getattr(caller_obj, "__self__", caller_obj)
            last_trace = getattr(owner, "last_trace", None)
            if last_trace is not None:
                _merge_trace(last_trace)
        return move, meta

    if isinstance(raw_result, tuple) and len(raw_result) >= 2:
        move = str(raw_result[0]).strip()
        _merge_trace(raw_result[1])
        return move, meta

    if isinstance(raw_result, TurnTrace):
        _merge_trace(raw_result)
        return str(raw_result.final_move).strip(), meta

    if isinstance(raw_result, dict):
        _merge_trace(raw_result)
        move = str(raw_result.get("move") or raw_result.get("final_move") or "").strip()
        return move, meta

    raise TypeError(f"Unsupported choose_fn return type: {type(raw_result)!r}")


def _evaluate_single_puzzle(
    puzzle: PuzzleCase,
    choose_fn: Any,
    allow_last_trace: bool,
    *,
    use_objective: bool = True,
    candidate_radius: int = 1,
) -> Dict[str, Any]:
    board = replay_board(puzzle.moves)
    radius = max(1, int(candidate_radius))
    if radius == 1:
        options = board_candidates(board)
    else:
        from src.common.board_utils import candidates as radius_candidates

        options = radius_candidates(board, radius=radius)
    t0 = time.perf_counter()
    error: Optional[str] = None
    error_kind: Optional[str] = None
    predicted_move = ""
    meta = _empty_decision_meta()

    try:
        if use_objective and puzzle.objective and hasattr(choose_fn, "choose_move_for_objective"):
            raw_res = choose_fn.choose_move_for_objective(board, options, puzzle.objective)
        elif callable(choose_fn):
            raw_res = choose_fn(board, options)
        elif hasattr(choose_fn, "choose_move_with_trace"):
            raw_res = choose_fn.choose_move_with_trace(board, options)
        elif hasattr(choose_fn, "choose_move"):
            raw_res = choose_fn.choose_move(board, options)
        else:
            raise TypeError("choose_fn must be callable or expose choose_move(board, options)")
        predicted_move, meta = _extract_decision_and_meta(raw_res, choose_fn, allow_last_trace=allow_last_trace)
    except (LLMRequestError, LLMResponseError) as exc:
        error_kind = "api_error"
        error = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        error_kind = "evaluation_error"
        error = f"{type(exc).__name__}: decision evaluation failed"

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    if meta["latency_ms"] <= 0:
        meta["latency_ms"] = elapsed_ms

    legal = predicted_move in options
    exact_hit = predicted_move in puzzle.best_moves
    acceptable_hit = exact_hit or (predicted_move in puzzle.acceptable_moves)
    decision_path = error_kind or (
        "fast_path" if meta["fast_path"] else "model" if meta["api_calls"] else "local"
    )
    outcome = "error" if error_kind else "exact" if exact_hit else "acceptable" if acceptable_hit else "wrong"

    return {
        "puzzle_id": puzzle.puzzle_id,
        "category": puzzle.category,
        "difficulty": puzzle.difficulty,
        "regression_group": puzzle.regression_group,
        "objective": puzzle.objective,
        "description": puzzle.description,
        "side_to_move": puzzle.side_to_move,
        "moves": list(puzzle.moves),
        "predicted_move": predicted_move,
        "final_move": predicted_move,
        "best_moves": list(puzzle.best_moves),
        "acceptable_moves": list(puzzle.acceptable_moves),
        "exact_hit": exact_hit,
        "acceptable_hit": acceptable_hit,
        "legal": legal,
        "explanation": puzzle.explanation,
        "error": error,
        "decision_path": decision_path,
        "outcome": outcome,
        **meta,
    }


def evaluate_puzzles(
    choose_fn: Callable[..., Any],
    puzzles: Optional[List[PuzzleCase]] = None,
    max_workers: int = 1,
    *,
    use_objective: bool = True,
    candidate_radius: int = 1,
) -> Dict[str, Any]:
    """Evaluate `choose_fn` across tactical puzzles with optional ThreadPoolExecutor concurrency.

    评测 `choose_fn` 在 30 题战术基准库上的表现，返回总体准确率、分类准确率、
    Token 消耗统计、详细逐题记录及失败错题清单（供 RSI 进化循环定位薄弱技能）。
    """
    suite = puzzles if puzzles is not None else load_puzzles()
    workers = max(1, int(max_workers))
    radius = max(1, int(candidate_radius))
    use_obj = bool(use_objective)
    allow_last_trace = workers == 1
    extra_kwargs: Dict[str, Any] = (
        {} if (use_obj and radius == 1) else {"use_objective": use_obj, "candidate_radius": radius}
    )

    ordered_results: List[Optional[Dict[str, Any]]] = [None] * len(suite)
    if workers == 1 or len(suite) <= 1:
        for idx, puzzle in enumerate(suite):
            ordered_results[idx] = _evaluate_single_puzzle(
                puzzle, choose_fn, True, **extra_kwargs
            )
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_idx = {
                executor.submit(
                    _evaluate_single_puzzle, puzzle, choose_fn, allow_last_trace, **extra_kwargs
                ): idx
                for idx, puzzle in enumerate(suite)
            }
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                ordered_results[idx] = future.result()

    results: List[Dict[str, Any]] = [r for r in ordered_results if r is not None]
    total = len(results)
    exact_hits = sum(1 for r in results if r["exact_hit"])
    acceptable_hits = sum(1 for r in results if r["acceptable_hit"])

    by_category: Dict[str, Dict[str, Any]] = {}
    for r in results:
        cat = r["category"]
        entry = by_category.setdefault(
            cat,
            {"total": 0, "exact_hits": 0, "acceptable_hits": 0, "accuracy": 0.0, "acceptable_accuracy": 0.0},
        )
        entry["total"] += 1
        if r["exact_hit"]:
            entry["exact_hits"] += 1
        if r["acceptable_hit"]:
            entry["acceptable_hits"] += 1

    for entry in by_category.values():
        t = entry["total"]
        entry["accuracy"] = round(entry["exact_hits"] / t, 4) if t else 0.0
        entry["acceptable_accuracy"] = round(entry["acceptable_hits"] / t, 4) if t else 0.0

    prompt_tokens = sum(r["prompt_tokens"] for r in results)
    completion_tokens = sum(r["completion_tokens"] for r in results)
    api_calls = sum(r["api_calls"] for r in results)
    total_latency_ms = sum(r["latency_ms"] for r in results)

    failed_puzzles = [r for r in results if not r["exact_hit"]]

    return {
        "total": total,
        "exact_hits": exact_hits,
        "acceptable_hits": acceptable_hits,
        "accuracy": round(exact_hits / total, 4) if total else 0.0,
        "acceptable_accuracy": round(acceptable_hits / total, 4) if total else 0.0,
        "by_category": by_category,
        "token_usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "api_calls": api_calls,
        },
        "avg_latency_ms": round(total_latency_ms / total, 2) if total else 0.0,
        "effective_candidate_radius": radius,
        "use_puzzle_objective": use_obj,
        "failed_puzzles": failed_puzzles,
        "results": results,
    }
