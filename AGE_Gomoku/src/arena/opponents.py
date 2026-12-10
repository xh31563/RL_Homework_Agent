"""Multi-Tier Opponents for AGE-Gomoku Arena.

实现分层对弈对手库（全纯 Python 3.9 标准库，零 numpy 依赖）：
- Tier 0: RandomAdjacentOpponent（与课程 Option 2 默认白方一致）
- Tier 1: RuleGreedyOpponent（基于威胁扫描与启发式评分的确定性战术机器人）
- Tier 2: PurePythonMCTSOpponent（课程 Option 1 MCTS 的纯标准库无 numpy 移植版）
- Tier 3: BaselineOption3HarnessOpponent（课程 Option 3 单步推演 + 无安全复核基线）
- Interactive: HumanCLIOpponent（终端人类玩家交互输入）
"""
from __future__ import annotations

from copy import deepcopy
import json
import math
import random
import re
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.common.schemas import TurnTrace

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

_MOVE_RE = re.compile(r"^[A-O](?:[1-9]|1[0-5])$")
_DIRS = ((1, 0), (0, 1), (1, 1), (1, -1))


def coord_to_label(pos: Tuple[int, int]) -> str:
    """Convert (x, y) 0-indexed coordinates to 'A1'..'O15' label."""
    x, y = pos
    return chr(ord("A") + x) + str(y + 1)


def label_to_coord(move: str) -> Tuple[int, int]:
    """Convert 'A1'..'O15' label to (x, y) 0-indexed tuple."""
    if not isinstance(move, str):
        raise ValueError(f"Invalid move coordinate: {move!r}")
    norm = move.strip().upper()
    if not _MOVE_RE.fullmatch(norm):
        raise ValueError(f"Coordinate must be A1..O15, got {move!r}")
    return ord(norm[0]) - ord("A"), int(norm[1:]) - 1


def render_board_ascii(board: Any) -> str:
    """Render any compatible board object (ChessBoard or FastBoard) as ASCII text."""
    symbols = {1: "X", -1: "O", 0: "."}
    size = board.size
    grid = board.board
    columns = " ".join(chr(ord("A") + x) for x in range(size))
    rows = ["   " + columns]
    for y in range(size):
        rows.append(f"{y + 1:2d} " + " ".join(symbols.get(grid[x][y], ".") for x in range(size)))
    return "\n".join(rows)


def _check_five_at(grid: List[List[int]], size: int, x: int, y: int, color: int, win_len: int = 5) -> bool:
    """Fast local five-in-a-row check centered on (x, y)."""
    for dx, dy in _DIRS:
        count = 1
        nx, ny = x + dx, y + dy
        while 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == color:
            count += 1
            nx += dx
            ny += dy
        nx, ny = x - dx, y - dy
        while 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == color:
            count += 1
            nx -= dx
            ny -= dy
        if count >= win_len:
            return True
    return False


def _is_immediate_win(grid: List[List[int]], size: int, pos: Tuple[int, int], color: int) -> bool:
    """Return True if placing `color` at `pos` immediately forms >= 5 in a row."""
    x, y = pos
    if grid[x][y] != 0:
        return False
    grid[x][y] = color
    won = _check_five_at(grid, size, x, y, color)
    grid[x][y] = 0
    return won


class BaseOpponent:
    """Abstract base class for all Arena opponents.

    Implements `__call__(board, options)` so every opponent is directly
    compatible with Option 2's `play_game(choose_move)` signature.
    """

    name: str = "BaseOpponent"

    def __init__(self, name: Optional[str] = None) -> None:
        if name:
            self.name = name
        self.last_trace: Optional[TurnTrace] = None
        self.turn_traces: List[TurnTrace] = []

    def reset(self) -> None:
        """Reset per-game state before starting a new match."""
        self.last_trace = None
        self.turn_traces = []

    def choose_move(self, board: Any, options: List[str]) -> str:
        """Select a legal move label from `options` given `board`."""
        raise NotImplementedError

    def __call__(self, board: Any, options: List[str]) -> str:
        return self.choose_move(board, options)


class RandomAdjacentOpponent(BaseOpponent):
    """Tier-0 Baseline: Random move among adjacent vacancies (Option 2 default White)."""

    def __init__(self, seed: int = 26, name: Optional[str] = None) -> None:
        super().__init__(name=name or f"RandomAdjacent(seed={seed})")
        self.seed = seed
        self._rng = random.Random(seed)

    def reset(self) -> None:
        super().reset()
        self._rng = random.Random(self.seed)

    def choose_move(self, board: Any, options: List[str]) -> str:
        if not options:
            raise ValueError("No legal options provided to RandomAdjacentOpponent.")
        t0 = time.perf_counter()
        move = self._rng.choice(options)
        latency = int((time.perf_counter() - t0) * 1000)
        side = "X" if board.now_playing == 1 else "O"
        self.last_trace = TurnTrace(
            turn=len(board.moves) + 1,
            side=side,
            last_opponent_move=coord_to_label(board.moves[-1]) if board.moves else None,
            phase="opening" if len(board.moves) < 4 else "midgame",
            final_move=move,
            rationale="Uniform random choice from legal adjacent vacancies (Option 2 baseline).",
            latency_ms=latency,
        )
        self.turn_traces.append(self.last_trace)
        return move


def _fallback_point_score(grid: List[List[int]], size: int, x: int, y: int, color: int) -> Tuple[int, float]:
    """Pure-Python local line pattern classifier used when Member A threats module is unavailable."""
    max_open_four = 0
    rush_four = 0
    open_three = 0
    sleep_three = 0
    open_two = 0
    win = False

    grid[x][y] = color
    for dx, dy in _DIRS:
        # Count contiguous + check ends
        pos_cnt = 0
        nx, ny = x + dx, y + dy
        while 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == color:
            pos_cnt += 1
            nx += dx
            ny += dy
        pos_open = 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == 0

        neg_cnt = 0
        px, py = x - dx, y - dy
        while 0 <= px < size and 0 <= py < size and grid[px][py] == color:
            neg_cnt += 1
            px -= dx
            py -= dy
        neg_open = 0 <= px < size and 0 <= py < size and grid[px][py] == 0

        total = 1 + pos_cnt + neg_cnt
        open_ends = (1 if pos_open else 0) + (1 if neg_open else 0)
        if total >= 5:
            win = True
        elif total == 4:
            if open_ends == 2:
                max_open_four += 1
            elif open_ends == 1:
                rush_four += 1
        elif total == 3:
            if open_ends == 2:
                open_three += 1
            elif open_ends == 1:
                sleep_three += 1
        elif total == 2 and open_ends == 2:
            open_two += 1
    grid[x][y] = 0

    if win:
        return 6, 100000.0
    if max_open_four >= 1:
        return 5, 25000.0 + rush_four * 500.0
    if rush_four >= 2 or (rush_four >= 1 and open_three >= 1) or open_three >= 2:
        return 4, 12000.0 + rush_four * 1200.0 + open_three * 900.0
    score = rush_four * 1500.0 + open_three * 1100.0 + sleep_three * 180.0 + open_two * 120.0
    tier = 3 if (rush_four >= 1 or open_three >= 1) else (2 if sleep_three or open_two else 1)
    return tier, score


class RuleGreedyOpponent(BaseOpponent):
    """Tier-1 Benchmark: Deterministic tactical heuristic bot.

    优先调用 Member A 的 `scan_threats` 与 `evaluate_board_score`：
    1. 一步成五必胜 -> 立即落子
    2. 封堵对手一步成五 -> 立即防守
    3. 制造己方活四 / 封堵对手活四 / 制造或封堵双活三冲四分叉
    4. 结合多方向启发式评分与中心权重确定性择优
    """

    def __init__(self, seed: int = 26, name: Optional[str] = None) -> None:
        super().__init__(name=name or f"RuleGreedy(seed={seed})")
        self.seed = seed
        self._rng = random.Random(seed)

    def reset(self) -> None:
        super().reset()
        self._rng = random.Random(self.seed)

    def _try_member_a_tools(self) -> Tuple[Optional[Callable[..., Any]], Optional[Callable[..., Any]]]:
        """Dynamically import Member A's threat scanner & evaluator from src.core.tools."""
        scan_fn = None
        eval_fn = None
        for mod_name in ("src.core.tools", "src.core"):
            try:
                mod = __import__(mod_name, fromlist=["scan_threats", "evaluate_board_score"])
                if scan_fn is None and hasattr(mod, "scan_threats"):
                    scan_fn = getattr(mod, "scan_threats")
                if eval_fn is None and hasattr(mod, "evaluate_board_score"):
                    eval_fn = getattr(mod, "evaluate_board_score")
            except ImportError:
                continue
        return scan_fn, eval_fn

    def choose_move(self, board: Any, options: List[str]) -> str:
        if not options:
            raise ValueError("No legal options provided to RuleGreedyOpponent.")
        t0 = time.perf_counter()
        side = board.now_playing
        side_str = "X" if side == 1 else "O"
        option_set = set(options)
        center = board.size // 2

        if not board.moves:
            center_label = coord_to_label((center, center))
            chosen = center_label if center_label in option_set else options[0]
            return self._record(board, side_str, chosen, "opening", 0.0, "Opening center star point.", t0)

        if len(options) == 1:
            return self._record(board, side_str, options[0], "midgame", 0.0, "Only one legal option.", t0)

        scan_fn, eval_fn = self._try_member_a_tools()
        threats = None
        if scan_fn is not None:
            try:
                threats = scan_fn(board, side)
            except TypeError:
                try:
                    threats = scan_fn(board)
                except Exception:
                    threats = None
            except Exception:
                threats = None

        # Priority cascade using Member A's ThreatSummary if available
        if threats is not None:
            priority_buckets = [
                ("Immediate winning five-in-a-row.", getattr(threats, "my_win_moves", [])),
                ("Mandatory block against opponent win-in-1.", getattr(threats, "opp_win_moves", [])),
                ("Create unstoppable open four.", getattr(threats, "my_open_fours", [])),
                ("Block opponent open four.", getattr(threats, "opp_open_fours", [])),
                ("Execute tactical fork (double threat).", getattr(threats, "my_fork_points", [])),
                ("Block opponent tactical fork.", getattr(threats, "opp_fork_points", [])),
            ]
            for reason, bucket in priority_buckets:
                valid = [m for m in bucket if m in option_set]
                if valid:
                    chosen = self._pick_best_by_eval(board, valid, side, eval_fn)
                    return self._record(
                        board,
                        side_str,
                        chosen,
                        getattr(threats, "phase", "midgame"),
                        float(getattr(threats, "heuristic_score", 0.0)),
                        reason,
                        t0,
                    )

            # Next tier: open-3s and rush-4s combined with heuristic evaluation
            tactical_pool = []
            for attr in ("my_open_threes", "opp_open_threes", "my_rush_fours", "opp_rush_fours"):
                for m in getattr(threats, attr, []):
                    if m in option_set and m not in tactical_pool:
                        tactical_pool.append(m)
            if tactical_pool:
                chosen = self._pick_best_by_eval(board, tactical_pool, side, eval_fn)
                return self._record(
                    board,
                    side_str,
                    chosen,
                    getattr(threats, "phase", "midgame"),
                    float(getattr(threats, "heuristic_score", 0.0)),
                    "Best tactical move among open-3 / rush-4 candidates.",
                    t0,
                )

        # General evaluation across all options (using fallback + optional Member A eval_fn)
        chosen, best_score, reason = self._score_options_fallback(board, options, side, eval_fn)
        phase = getattr(threats, "phase", "midgame") if threats is not None else "midgame"
        return self._record(board, side_str, chosen, phase, best_score, reason, t0)

    def _eval_with_member_a(
        self,
        board: Any,
        coord: Tuple[int, int],
        side: int,
        eval_fn: Optional[Callable[..., Any]],
    ) -> float:
        """Evaluate placing `side` at `coord` using Member A's evaluate_board_score(board, side)."""
        if eval_fn is None:
            return 0.0
        try:
            trial = board.clone() if hasattr(board, "clone") else deepcopy(board)
            trial.play_stone(coord)
            return float(eval_fn(trial, side))
        except Exception:
            return 0.0

    def _pick_best_by_eval(
        self,
        board: Any,
        candidates: List[str],
        side: int,
        eval_fn: Optional[Callable[..., Any]],
    ) -> str:
        if len(candidates) == 1:
            return candidates[0]
        grid = [row[:] for row in board.board]
        size = board.size
        center = size / 2.0 - 0.5
        best_val = -1e18
        best_moves: List[str] = []
        for mv in candidates:
            x, y = label_to_coord(mv)
            _, atk = _fallback_point_score(grid, size, x, y, side)
            _, dfn = _fallback_point_score(grid, size, x, y, -side)
            val = atk * 1.15 + dfn * 0.95 - (abs(x - center) + abs(y - center)) * 3.0
            if eval_fn is not None:
                val += self._eval_with_member_a(board, (x, y), side, eval_fn) * 0.5
            if val > best_val + 1e-6:
                best_val = val
                best_moves = [mv]
            elif abs(val - best_val) <= 1e-6:
                best_moves.append(mv)
        return self._rng.choice(sorted(best_moves))

    def _score_options_fallback(
        self,
        board: Any,
        options: List[str],
        side: int,
        eval_fn: Optional[Callable[..., Any]],
    ) -> Tuple[str, float, str]:
        grid = [row[:] for row in board.board]
        size = board.size
        center = size / 2.0 - 0.5

        # Explicit 1-ply win / block guard even without Member A's scanner
        for mv in options:
            if _is_immediate_win(grid, size, label_to_coord(mv), side):
                return mv, 100000.0, "Immediate win-in-1."
        for mv in options:
            if _is_immediate_win(grid, size, label_to_coord(mv), -side):
                return mv, 90000.0, "Mandatory block against opponent win-in-1."

        best_val = -1e18
        best_moves: List[str] = []
        for mv in options:
            x, y = label_to_coord(mv)
            atk_tier, atk = _fallback_point_score(grid, size, x, y, side)
            dfn_tier, dfn = _fallback_point_score(grid, size, x, y, -side)
            # Prioritize offense slightly over defense at equal tier, but strongly respect opponent open-4/forks
            val = atk * 1.12 + dfn * 1.05 - (abs(x - center) + abs(y - center)) * 4.0
            if atk_tier >= 5:
                val += 20000.0
            if dfn_tier >= 5:
                val += 18000.0
            if eval_fn is not None:
                val += self._eval_with_member_a(board, (x, y), side, eval_fn) * 0.25
            if val > best_val + 1e-6:
                best_val = val
                best_moves = [mv]
            elif abs(val - best_val) <= 1e-6:
                best_moves.append(mv)
        chosen = self._rng.choice(sorted(best_moves))
        return chosen, best_val, "Highest combined offensive/defensive tactical score."

    def _record(
        self,
        board: Any,
        side_str: str,
        move: str,
        phase: str,
        score: float,
        rationale: str,
        t0: float,
    ) -> str:
        self.last_trace = TurnTrace(
            turn=len(board.moves) + 1,
            side=side_str,
            last_opponent_move=coord_to_label(board.moves[-1]) if board.moves else None,
            phase=phase,
            heuristic_score=round(score, 2),
            final_move=move,
            rationale=rationale,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )
        self.turn_traces.append(self.last_trace)
        return move


class _MCTSNode:
    """Pure-Python MCTS tree node ported from Option1/MCTS/Node.py."""

    __slots__ = ("parent", "color", "depth", "move", "value", "visits", "children")

    def __init__(
        self,
        parent: Optional["_MCTSNode"] = None,
        color: int = -1,
        depth: int = 0,
        move: Optional[Tuple[int, int]] = None,
    ) -> None:
        self.parent = parent
        self.color = color
        self.depth = depth
        self.move = move
        self.value: float = 0.0
        self.visits: int = 0
        self.children: List["_MCTSNode"] = []


class _FastSimBoard:
    """Lightweight pure-Python board clone used inside MCTS rollouts (zero numpy)."""

    __slots__ = ("size", "win_len", "grid", "moves", "now_playing", "winner", "vacancies")

    def __init__(self, size: int, win_len: int, grid: List[List[int]], moves: List[Tuple[int, int]], now_playing: int) -> None:
        self.size = size
        self.win_len = win_len
        self.grid = [row[:] for row in grid]
        self.moves = list(moves)
        self.now_playing = now_playing
        self.winner = 0
        self.vacancies: Set[Tuple[int, int]] = set()
        self._init_vacancies()

    def _init_vacancies(self) -> None:
        if not self.moves:
            c = self.size // 2
            self.vacancies.add((c, c))
            return
        size = self.size
        grid = self.grid
        vac = self.vacancies
        for mx, my in self.moves:
            for dx in (-1, 0, 1):
                nx = mx + dx
                if 0 <= nx < size:
                    for dy in (-1, 0, 1):
                        ny = my + dy
                        if 0 <= ny < size and grid[nx][ny] == 0:
                            vac.add((nx, ny))

    def clone(self) -> "_FastSimBoard":
        obj = object.__new__(_FastSimBoard)
        obj.size = self.size
        obj.win_len = self.win_len
        obj.grid = [row[:] for row in self.grid]
        obj.moves = list(self.moves)
        obj.now_playing = self.now_playing
        obj.winner = self.winner
        obj.vacancies = set(self.vacancies)
        return obj

    def play_stone(self, pos: Tuple[int, int]) -> bool:
        x, y = pos
        if self.grid[x][y] != 0:
            return False
        color = self.now_playing
        self.grid[x][y] = color
        self.moves.append(pos)
        self.vacancies.discard(pos)
        size = self.size
        grid = self.grid
        for dx in (-1, 0, 1):
            nx = x + dx
            if 0 <= nx < size:
                for dy in (-1, 0, 1):
                    ny = y + dy
                    if 0 <= ny < size and grid[nx][ny] == 0:
                        self.vacancies.add((nx, ny))
        if _check_five_at(grid, size, x, y, color, self.win_len):
            self.winner = color
        self.now_playing = -color
        return True

    def is_ended(self) -> bool:
        return self.winner != 0 or len(self.moves) >= self.size * self.size


class PurePythonMCTSOpponent(BaseOpponent):
    """Tier-2 Benchmark: Pure-Python stdlib port of Option1/MCTS/Agent.py (zero numpy).

    忠实复现课程 Option 1 的 UCB1 MCTS 算法（使用 math.sqrt 与 math.log 替代 numpy），
    同时提供可选的 1-ply 必胜/必防短路保护（tactical_guard=True），保证本地高速且不漏一步杀。
    """

    def __init__(
        self,
        max_searches: int = 200,
        seed: int = 26,
        tactical_guard: bool = True,
        exploration_c: float = 1.4142135623730951,
        rollout_limit: int = 50,
        name: Optional[str] = None,
    ) -> None:
        super().__init__(name=name or f"PurePythonMCTS(n={max_searches})")
        self.max_searches = max(1, int(max_searches))
        self.seed = seed
        self.tactical_guard = tactical_guard
        self.exploration_c = exploration_c
        self.rollout_limit = rollout_limit
        self._rng = random.Random(seed)

    def reset(self) -> None:
        super().reset()
        self._rng = random.Random(self.seed)

    def _select_ucb(self, node: _MCTSNode) -> _MCTSNode:
        """Select child with highest UCB1 score using math.sqrt & math.log."""
        unvisited = [c for c in node.children if c.visits == 0]
        if unvisited:
            return self._rng.choice(unvisited)
        total_visits = sum(c.visits for c in node.children)
        log_total = math.log(max(total_visits, 1))
        c_val = self.exploration_c
        best_child = node.children[0]
        best_ucb = -1e18
        for child in node.children:
            ucb = (child.value / child.visits) + c_val * math.sqrt(log_total / child.visits)
            if ucb > best_ucb:
                best_ucb = ucb
                best_child = child
        return best_child

    def _expand(self, node: _MCTSNode, sim_board: _FastSimBoard, allowed_moves: Optional[List[Tuple[int, int]]] = None) -> None:
        """Expand leaf node with adjacent vacancies (or root's allowed options)."""
        if node.children:
            return
        moves_pool = allowed_moves if allowed_moves is not None else sorted(sim_board.vacancies)
        next_color = -node.color
        next_depth = node.depth + 1
        for mv in moves_pool:
            if sim_board.grid[mv[0]][mv[1]] == 0:
                node.children.append(_MCTSNode(parent=node, color=next_color, depth=next_depth, move=mv))

    def _rollout(self, sim_board: _FastSimBoard, leaf_color: int) -> float:
        """Play random adjacent rollout up to `rollout_limit` steps and return reward in [-1, 1]."""
        steps = 0
        while not sim_board.is_ended() and steps < self.rollout_limit:
            if not sim_board.vacancies:
                break
            loc = self._rng.choice(tuple(sim_board.vacancies))
            sim_board.play_stone(loc)
            steps += 1
        if sim_board.winner == leaf_color:
            return 1.0
        if sim_board.winner == -leaf_color:
            return -1.0
        return 0.0

    def _backpropagate(self, node: _MCTSNode, reward: float) -> None:
        """Propagate alternating rollout reward up to the root."""
        cur: Optional[_MCTSNode] = node
        r = reward
        while cur is not None:
            cur.visits += 1
            if cur.parent is not None:
                cur.value += r
            cur = cur.parent
            r = -r

    def choose_move(self, board: Any, options: List[str]) -> str:
        if not options:
            raise ValueError("No legal options provided to PurePythonMCTSOpponent.")
        t0 = time.perf_counter()
        side = board.now_playing
        side_str = "X" if side == 1 else "O"

        if not board.moves:
            center_label = coord_to_label((board.size // 2, board.size // 2))
            chosen = center_label if center_label in options else options[0]
            return self._record(board, side_str, chosen, "MCTS opening center move.", {}, t0)

        if len(options) == 1:
            return self._record(board, side_str, options[0], "Single legal option.", {}, t0)

        option_coords = [label_to_coord(m) for m in options]

        # Fast 1-ply tactical guard so MCTS never overlooks immediate 5-in-a-row win/block
        if self.tactical_guard:
            grid_copy = [row[:] for row in board.board]
            for mv, pos in zip(options, option_coords):
                if _is_immediate_win(grid_copy, board.size, pos, side):
                    return self._record(board, side_str, mv, "MCTS tactical guard: immediate win-in-1.", {}, t0)
            for mv, pos in zip(options, option_coords):
                if _is_immediate_win(grid_copy, board.size, pos, -side):
                    return self._record(board, side_str, mv, "MCTS tactical guard: mandatory block-in-1.", {}, t0)

        win_len = getattr(board, "win_len", 5)
        base_sim = _FastSimBoard(board.size, win_len, board.board, board.moves, side)
        # Root represents the stone just played by opponent (`-side`)
        root = _MCTSNode(parent=None, color=-side, depth=len(board.moves), move=board.moves[-1] if board.moves else None)
        root.visits = 1
        self._expand(root, base_sim, allowed_moves=option_coords)

        if not root.children:
            chosen = self._rng.choice(options)
            return self._record(board, side_str, chosen, "Fallback random option (no expandable children).", {}, t0)

        for _ in range(self.max_searches):
            sim = base_sim.clone()
            node = root
            # 1. Selection
            while node.children and not sim.is_ended():
                node = self._select_ucb(node)
                if node.move is not None:
                    sim.play_stone(node.move)
            # 2. Expansion
            if not sim.is_ended() and node.visits > 0:
                self._expand(node, sim)
                if node.children:
                    node = self._select_ucb(node)
                    if node.move is not None:
                        sim.play_stone(node.move)
            # 3. Rollout
            reward = self._rollout(sim, node.color)
            # 4. Backpropagation
            self._backpropagate(node, reward)

        # Pick child with highest visit count (matching Option1/MCTS/Agent.py best_child)
        best_child = max(root.children, key=lambda c: (c.visits, c.value / max(c.visits, 1)))
        chosen = coord_to_label(best_child.move) if best_child.move is not None else options[0]

        top_children = sorted(root.children, key=lambda c: c.visits, reverse=True)[:5]
        sim_summary = {
            coord_to_label(c.move): {
                "visits": c.visits,
                "win_rate": round(c.value / max(c.visits, 1), 3),
            }
            for c in top_children
            if c.move is not None
        }
        rationale = (
            f"Pure-Python UCB1 MCTS ({self.max_searches} searches): selected {chosen} "
            f"with {best_child.visits} visits (avg value {best_child.value / max(best_child.visits, 1):.3f})."
        )
        return self._record(board, side_str, chosen, rationale, sim_summary, t0)

    def _record(
        self,
        board: Any,
        side_str: str,
        move: str,
        rationale: str,
        sim_table: Dict[str, Any],
        t0: float,
    ) -> str:
        self.last_trace = TurnTrace(
            turn=len(board.moves) + 1,
            side=side_str,
            last_opponent_move=coord_to_label(board.moves[-1]) if board.moves else None,
            phase="opening" if len(board.moves) < 4 else "midgame",
            proposed_moves=list(sim_table.keys())[:3],
            simulation_table=sim_table,
            final_move=move,
            rationale=rationale,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )
        self.turn_traces.append(self.last_trace)
        return move


def simulate_option3_one_ply(board: Any, move: str) -> Dict[str, Any]:
    """Faithful 1-ply simulation matching RL26Fall_final_project/Option3/harness.py."""
    pos = deepcopy(board)
    coord = label_to_coord(move)
    if pos.is_ended() or not pos.is_legal(coord):
        raise ValueError(f"Cannot simulate illegal move {move}")
    pos.play_stone(coord)
    if pos.is_ended():
        return {"直接获胜": bool(pos.winner), "对手一步胜点": []}
    size = pos.size
    grid = pos.board
    opp_color = pos.now_playing
    winning_replies: List[str] = []
    for y in range(size):
        for x in range(size):
            if grid[x][y] == 0 and _is_immediate_win(grid, size, (x, y), opp_color):
                winning_replies.append(coord_to_label((x, y)))
    return {"直接获胜": False, "对手一步胜点": winning_replies}


class BaselineOption3HarnessOpponent(BaseOpponent):
    """Tier-3 Baseline: Clean reproduction of Option3/harness.py using LLMClient.

    执行：LLM 初选 -> 1-ply simulate -> 将推演结果回传 LLM 复核（无安全闸门二次验证）。
    支持真实 LLM API 以及离线 mock LLMClient，便于消融实验直接对战评测。
    """

    def __init__(self, llm_client: Any, name: str = "Option3-Baseline") -> None:
        super().__init__(name=name)
        self.llm_client = llm_client

    def _ask_move(self, board: Any, options: List[str], feedback: str = "") -> Tuple[str, Dict[str, int]]:
        side = "X" if board.now_playing == 1 else "O"
        system_prompt = (
            '你是五子棋手，先连成五子或以上获胜。请选择一个合法候选，只输出 JSON，如 {"move":"H8"}。'
        )
        user_prompt = f"当前棋盘：\n{render_board_ascii(board)}\n你执 {side}。合法候选：{', '.join(options)}。"
        if feedback:
            user_prompt += "\n" + feedback
        schema = {
            "type": "object",
            "properties": {"move": {"type": "string", "enum": options}},
            "required": ["move"],
            "additionalProperties": False,
        }
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        raw_resp: Any = None

        # Choose a deterministic mock fallback move when llm_client runs in offline mock_mode
        mock_fallback = {"move": options[len(board.moves) % len(options)]}

        # Support Member A's LLMClient.chat_json(system_prompt, user_prompt, schema=..., mock_response=...)
        if hasattr(self.llm_client, "chat_json"):
            try:
                raw_resp = self.llm_client.chat_json(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    schema=schema,
                    temperature=0.0,
                    mock_response=mock_fallback if getattr(self.llm_client, "mock_mode", False) else None,
                )
            except TypeError:
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ]
                raw_resp = self.llm_client.chat_json(messages)
        elif hasattr(self.llm_client, "complete_json"):
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
            raw_resp = self.llm_client.complete_json(messages, schema=schema)
        elif callable(self.llm_client):
            raw_resp = self.llm_client(system_prompt, user_prompt, options)
        else:
            raise TypeError("llm_client must implement chat_json(), complete_json(), or be callable.")

        # Unpack response flexibly: dict | (dict, usage) | object with .data/.usage
        data: Any = raw_resp
        if isinstance(raw_resp, tuple) and len(raw_resp) == 2:
            data, meta = raw_resp
            if isinstance(meta, dict):
                usage["prompt_tokens"] = int(meta.get("prompt_tokens", 0))
                usage["completion_tokens"] = int(meta.get("completion_tokens", 0))
        elif hasattr(raw_resp, "data"):
            data = raw_resp.data
            usage["prompt_tokens"] = int(getattr(raw_resp, "prompt_tokens", 0))
            usage["completion_tokens"] = int(getattr(raw_resp, "completion_tokens", 0))
        elif isinstance(raw_resp, dict) and "_usage" in raw_resp:
            u = raw_resp["_usage"]
            usage["prompt_tokens"] = int(u.get("prompt_tokens", 0))
            usage["completion_tokens"] = int(u.get("completion_tokens", 0))

        move: Optional[str] = None
        if isinstance(data, dict):
            val = data.get("move") or data.get("final_move") or data.get("best_move")
            if isinstance(val, str):
                move = val.strip().upper()
            elif isinstance(data.get("candidates"), list) and data["candidates"]:
                move = str(data["candidates"][0]).strip().upper()
        elif isinstance(data, str):
            try:
                parsed = json.loads(data)
                if isinstance(parsed, dict) and "move" in parsed:
                    move = str(parsed["move"]).strip().upper()
            except ValueError:
                move = data.strip().upper()

        if move not in options:
            move = options[0]
        return move, usage

    def choose_move(self, board: Any, options: List[str]) -> str:
        if not options:
            raise ValueError("No legal options provided to BaselineOption3HarnessOpponent.")
        t0 = time.perf_counter()
        side_str = "X" if board.now_playing == 1 else "O"

        draft, u1 = self._ask_move(board, options)
        evidence = simulate_option3_one_ply(board, draft)
        feedback = f"初选 {draft} 的推演结果：{json.dumps(evidence, ensure_ascii=False)}。请确认或改选。"
        final, u2 = self._ask_move(board, options, feedback=feedback)

        latency = int((time.perf_counter() - t0) * 1000)
        sim_table = {
            draft: {
                "immediate_win": bool(evidence["直接获胜"]),
                "opp_win_replies": evidence["对手一步胜点"],
                "verdict": "WIN" if evidence["直接获胜"] else ("DANGER" if evidence["对手一步胜点"] else "OK"),
            }
        }
        self.last_trace = TurnTrace(
            turn=len(board.moves) + 1,
            side=side_str,
            board_ascii=render_board_ascii(board),
            last_opponent_move=coord_to_label(board.moves[-1]) if board.moves else None,
            phase="opening" if len(board.moves) < 4 else "midgame",
            proposed_moves=[draft] if draft == final else [draft, final],
            simulation_table=sim_table,
            final_move=final,
            rationale=f"Option3 baseline: draft={draft}, 1-ply evidence={evidence}, unverified final={final}.",
            api_calls=2,
            prompt_tokens=u1["prompt_tokens"] + u2["prompt_tokens"],
            completion_tokens=u1["completion_tokens"] + u2["completion_tokens"],
            latency_ms=latency,
        )
        self.turn_traces.append(self.last_trace)
        return final


class HumanCLIOpponent(BaseOpponent):
    """Interactive terminal human opponent with coordinate validation."""

    def __init__(
        self,
        name: str = "Human",
        input_fn: Callable[[str], str] = input,
        show_board: bool = True,
    ) -> None:
        super().__init__(name=name)
        self._input_fn = input_fn
        self.show_board = show_board

    def choose_move(self, board: Any, options: List[str]) -> str:
        if not options:
            raise ValueError("No legal options available.")
        t0 = time.perf_counter()
        side_str = "X" if board.now_playing == 1 else "O"
        option_set = set(options)

        if self.show_board:
            print(f"\n{render_board_ascii(board)}", flush=True)
            preview = ", ".join(options[:24]) + (" ..." if len(options) > 24 else "")
            print(f"你的执子: {side_str} | 合法候选 ({len(options)}): {preview}", flush=True)

        while True:
            raw = self._input_fn(f"请输入落子坐标 (如 H8，输入 q 退出): ").strip().upper()
            if raw in ("Q", "QUIT", "EXIT"):
                raise KeyboardInterrupt("Human player exited the match.")
            if raw in option_set:
                self.last_trace = TurnTrace(
                    turn=len(board.moves) + 1,
                    side=side_str,
                    last_opponent_move=coord_to_label(board.moves[-1]) if board.moves else None,
                    phase="human",
                    final_move=raw,
                    rationale="Human interactive CLI move.",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
                self.turn_traces.append(self.last_trace)
                return raw
            print(f"无效坐标 {raw!r}，请从合法候选中输入坐标（如 {options[0]}）。", flush=True)
