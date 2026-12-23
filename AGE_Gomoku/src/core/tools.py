"""Fast 4-direction Gomoku threat scanner, board evaluator, counterfactual simulator, and safety gate.

Provides objective, anti-puppet tactical tools for the AGE-Gomoku harness:
- `scan_threats(board, side=None) -> ThreatSummary`
- `evaluate_board_score(board, side=None) -> float`
- `simulate_candidates(board, candidate_moves, depth=2) -> Dict[str, Dict[str, Any]]`
- `safety_gate_check(board, move) -> Tuple[bool, str]`

All functions operate on `FastBoard` (and seamlessly convert `Option2/ChessBoard`)
using O(1) `play_stone`/`undo_move` without slow 225-way deepcopies.
"""
from __future__ import annotations

import os

from typing import Any, Dict, List, Optional, Set, Tuple

from src.common.board_utils import FastBoard, label, xy
from src.common.schemas import ThreatSummary
from src.core.forcing import forcing_lines, label as forcing_label, point

__author__ = "Member A (Core Engine & Tools)"

_DIRECTIONS: Tuple[Tuple[int, int], ...] = ((1, 0), (0, 1), (1, 1), (1, -1))

# Direction threat tier constants
_T_NONE = 0
_T_OPEN_THREE = 1
_T_RUSH_FOUR = 2
_T_OPEN_FOUR = 3
_T_WIN = 4


def _ensure_fast_board(board: object) -> FastBoard:
    """Return a FastBoard view (cloning ChessBoard if needed)."""
    if isinstance(board, FastBoard):
        return board
    return FastBoard.from_chessboard(board)


def _run_len_at(line: List[int], idx: int) -> int:
    """Count contiguous 1s in `line` containing `idx`."""
    if line[idx] != 1:
        return 0
    cnt = 1
    i = idx - 1
    while i >= 0 and line[i] == 1:
        cnt += 1
        i -= 1
    j = idx + 1
    n = len(line)
    while j < n and line[j] == 1:
        cnt += 1
        j += 1
    return cnt


def _classify_cell_direction(
    grid: List[List[int]],
    size: int,
    x: int,
    y: int,
    dx: int,
    dy: int,
    color: int,
) -> int:
    """Classify the exact Freestyle Gomoku threat created by placing `color` at `(x, y)` along `(dx, dy)`.

    精确判定在 (x, y) 落己方棋子后，沿方向 (dx, dy) 产生的最高威胁等级：
    - _T_WIN: 成五及以上
    - _T_OPEN_FOUR: 活四 / 同线双冲四（存在 >=2 个独立一步成五点）
    - _T_RUSH_FOUR: 冲四 / 跳冲四（存在恰好 1 个一步成五点，含 XXXX. / XXX.X / XX.XX）
    - _T_OPEN_THREE: 活三 / 跳活三（存在至少一个空位再落子即可变成活四，含 .XXX. / .XX.X.）
    - _T_NONE: 无上述高级威胁
    """
    # Build 11-cell window centered at index 5 (offsets -5..+5)
    # Encoding: 1 = own stone, 0 = empty, -1 = wall or opponent stone
    line = [-1] * 11
    line[5] = 1
    ones_near = 1  # count of 1s within indices 1..9 (distance <= 4)

    for step in range(1, 6):
        nx = x + dx * step
        ny = y + dy * step
        if 0 <= nx < size and 0 <= ny < size:
            val = grid[nx][ny]
            if val == color:
                line[5 + step] = 1
                if step <= 4:
                    ones_near += 1
            elif val == 0:
                line[5 + step] = 0

        px = x - dx * step
        py = y - dy * step
        if 0 <= px < size and 0 <= py < size:
            val = grid[px][py]
            if val == color:
                line[5 - step] = 1
                if step <= 4:
                    ones_near += 1
            elif val == 0:
                line[5 - step] = 0

    # Mathematical lower bound: need >=3 own stones in [-4..+4] for even an open-3
    if ones_near < 3:
        return _T_NONE

    # 1. Immediate 5+ in a row
    if ones_near >= 5 and _run_len_at(line, 5) >= 5:
        return _T_WIN

    # 2. Count distinct 1-ply winning extensions (requires >=4 own stones in [-4..+4])
    if ones_near >= 4:
        win_spots = 0
        for k in range(1, 10):
            if line[k] == 0:
                line[k] = 1
                if _run_len_at(line, 5) >= 5:
                    win_spots += 1
                line[k] = 0
                if win_spots >= 2:
                    return _T_OPEN_FOUR
        if win_spots == 1:
            return _T_RUSH_FOUR

    # 3. Check Open Three / Jump Open Three:
    # Exists empty k in [1..9] such that setting line[k]=1 creates >=2 win spots containing idx=5
    for k in range(1, 10):
        if line[k] != 0:
            continue
        line[k] = 1
        # Guard against an unrelated pre-existing 4-in-a-row completing 5 without idx=5
        if _run_len_at(line, k) < 5:
            open4_spots = 0
            for m in range(0, 11):
                if line[m] == 0:
                    line[m] = 1
                    if _run_len_at(line, 5) >= 5:
                        open4_spots += 1
                    line[m] = 0
                    if open4_spots >= 2:
                        line[k] = 0
                        return _T_OPEN_THREE
        line[k] = 0

    return _T_NONE


def _candidate_cells_for_color(fb: FastBoard, color: int) -> Set[Tuple[int, int]]:
    """Collect empty cells within Chebyshev distance 2 of all stones of `color`.

    仅扫描距离该方已有棋子切比雪夫距离 <= 2 的空位（数学上可完整覆盖所有成五、冲四、跳冲四、活三与跳活三）。
    """
    size = fb.size
    grid = fb.board
    cells: Set[Tuple[int, int]] = set()
    for mx, my in fb.moves:
        if grid[mx][my] != color:
            continue
        x0 = 0 if mx - 2 < 0 else mx - 2
        x1 = size - 1 if mx + 2 >= size else mx + 2
        y0 = 0 if my - 2 < 0 else my - 2
        y1 = size - 1 if my + 2 >= size else my + 2
        for x in range(x0, x1 + 1):
            col = grid[x]
            for y in range(y0, y1 + 1):
                if col[y] == 0:
                    cells.add((x, y))
    return cells


def check_skill_candidates(board: FastBoard, options: List[str], checks: List[str]) -> Tuple[Dict, List[str]]:
    """Return tactical facts and a compact shortlist, without choosing a move."""
    side = board.now_playing
    history = [label(pos) for pos in board.moves]
    black = sum(point(m) for m in history[::2])
    white = sum(point(m) for m in history[1::2])
    own, opp = (black, white) if side == 1 else (white, black)
    require_diagonal = "check_diagonal_lines" in checks
    require_counterplay = "check_counterplay" in checks
    facts, shortlisted = {}, []
    for move in options:
        x, y = xy(move)
        axes = [axis for (dx, dy), axis in zip(_DIRECTIONS, ("row", "column", "diagonal_down", "diagonal_up"))
                if _classify_cell_direction(board.board, board.size, x, y, dx, dy, side) == _T_OPEN_THREE]
        entry = {"open_three_axes": axes}
        facts[move] = entry
        diagonal_match = len(axes) == 1 and axes[0].startswith("diagonal")
        if not (require_diagonal and diagonal_match or require_counterplay and axes):
            continue
        reply_proofs = forcing_lines(opp, own | point(move), 2)
        entry["opponent_consecutive_four_starts"] = sorted(forcing_label(k) for k in reply_proofs)
        if require_counterplay:
            board.play_stone((x, y))
            try:
                entry["opponent_remaining_fork_points"] = _scan_side_threats(board, -side)["fork_points"]
            finally:
                board.undo_move()
        counterplay_match = require_counterplay and not entry.get("opponent_remaining_fork_points")
        if not reply_proofs and (require_diagonal and diagonal_match or counterplay_match):
            shortlisted.append(move)
    return facts, shortlisted


def _scan_side_threats(fb: FastBoard, color: int) -> Dict[str, List[str]]:
    """Scan all tactical move points for a single color across all 4 axes."""
    wins: List[str] = []
    open_fours: List[str] = []
    rush_fours: List[str] = []
    open_threes: List[str] = []
    forks: List[str] = []

    grid = fb.board
    size = fb.size
    cells = sorted(_candidate_cells_for_color(fb, color), key=lambda p: (p[0], p[1]))

    for x, y in cells:
        n_win = 0
        n_open4 = 0
        n_rush4 = 0
        n_open3 = 0
        for dx, dy in _DIRECTIONS:
            tier = _classify_cell_direction(grid, size, x, y, dx, dy, color)
            if tier == _T_WIN:
                n_win += 1
            elif tier == _T_OPEN_FOUR:
                n_open4 += 1
            elif tier == _T_RUSH_FOUR:
                n_rush4 += 1
            elif tier == _T_OPEN_THREE:
                n_open3 += 1

        mv = label((x, y))
        if n_win > 0:
            wins.append(mv)
        if n_open4 > 0:
            open_fours.append(mv)
        if n_rush4 > 0:
            rush_fours.append(mv)
        if n_open3 > 0:
            open_threes.append(mv)

        # Multi-direction fork: double-four, four-three, or double-three
        total_fours = n_open4 + n_rush4
        if (
            total_fours >= 2
            or (total_fours >= 1 and n_open3 >= 1)
            or n_open3 >= 2
        ):
            forks.append(mv)

    return {
        "win_moves": wins,
        "open_fours": open_fours,
        "rush_fours": rush_fours,
        "open_threes": open_threes,
        "fork_points": forks,
    }


def _positional_bonus(fb: FastBoard, side: int) -> float:
    """Compute a mild center-control and local-connectivity positional score."""
    if not fb.moves:
        return 0.0
    center = (fb.size - 1) / 2.0
    grid = fb.board
    size = fb.size
    score = 0.0
    for x, y in fb.moves:
        val = grid[x][y]
        if val == 0:
            continue
        sign = 1.0 if val == side else -1.0
        # Center preference (max ~14 at H8)
        dist = abs(x - center) + abs(y - center)
        score += sign * max(0.0, 14.0 - dist)
        # Adjacent friendly connectivity
        neighbors = 0
        for dx, dy in _DIRECTIONS:
            nx, ny = x + dx, y + dy
            if 0 <= nx < size and 0 <= ny < size and grid[nx][ny] == val:
                neighbors += 1
        score += sign * (neighbors * 18.0)
    return score


def _compute_heuristic_score(
    fb: FastBoard,
    side: int,
    my_t: Dict[str, List[str]],
    opp_t: Dict[str, List[str]],
) -> float:
    """Tempo-aware heuristic board score from `side`'s perspective."""
    if fb.winner != 0:
        return 100000.0 if fb.winner == side else -100000.0

    to_move = fb.now_playing
    my_wins = len(my_t["win_moves"])
    opp_wins = len(opp_t["win_moves"])
    my_o4 = len(my_t["open_fours"])
    opp_o4 = len(opp_t["open_fours"])
    my_r4 = len(my_t["rush_fours"])
    opp_r4 = len(opp_t["rush_fours"])
    my_o3 = len(my_t["open_threes"])
    opp_o3 = len(opp_t["open_threes"])
    my_fk = len(my_t["fork_points"])
    opp_fk = len(opp_t["fork_points"])

    score = _positional_bonus(fb, side)

    if to_move == side:
        # My turn right now
        if my_wins > 0:
            return 80000.0 + my_wins * 1000.0
        if opp_wins >= 2:
            score -= 45000.0
        elif opp_wins == 1:
            score -= 6000.0

        if opp_wins == 0 and my_o4 > 0:
            score += 18000.0 + my_o4 * 800.0
        else:
            score += my_o4 * 1200.0

        if opp_o4 >= 2:
            score -= 8000.0
        elif opp_o4 == 1:
            score -= 2200.0

        score += my_fk * 4200.0 - opp_fk * 2600.0
    else:
        # Opponent's turn right now (e.g., right after `side` just moved)
        if opp_wins > 0:
            return -80000.0 - opp_wins * 1000.0
        if my_wins >= 2:
            score += 45000.0
        elif my_wins == 1:
            score += 5500.0

        if my_wins == 0 and opp_o4 > 0:
            score -= 18000.0 + opp_o4 * 800.0
        else:
            score -= opp_o4 * 1200.0

        if my_o4 >= 2:
            score += 7000.0
        elif my_o4 == 1:
            score += 2000.0

        score += my_fk * 2400.0 - opp_fk * 4500.0

    # General tactical shape balance
    score += min(my_r4, 6) * 420.0 - min(opp_r4, 6) * 450.0
    score += min(my_o3, 6) * 520.0 - min(opp_o3, 6) * 560.0
    return round(score, 2)


def _classify_phase(
    fb: FastBoard,
    my_t: Dict[str, List[str]],
    opp_t: Dict[str, List[str]],
) -> str:
    """Classify board phase: opening | urgent_defense | attack | midgame."""
    has_my_urgent = bool(my_t["win_moves"] or my_t["open_fours"] or my_t["fork_points"])
    has_opp_urgent = bool(opp_t["win_moves"] or opp_t["open_fours"] or opp_t["fork_points"])

    if len(fb.moves) < 6 and not has_my_urgent and not has_opp_urgent:
        return "opening"
    if my_t["win_moves"]:
        return "attack"
    if opp_t["win_moves"]:
        return "urgent_defense"
    if my_t["open_fours"]:
        return "attack"
    if opp_t["open_fours"] or opp_t["fork_points"]:
        return "urgent_defense"
    if my_t["fork_points"] or (len(my_t["rush_fours"]) + len(my_t["open_threes"]) >= 2):
        return "attack"
    return "midgame"


def scan_threats(board: object, side: Optional[int] = None) -> ThreatSummary:
    """Scan all 4 directions for wins, open/rush/jump fours, open/jump threes, and forks.

    全盘四方向战术威胁扫描，返回冻结契约 `ThreatSummary`（包含双方胜点、活四、冲/跳四、
    活/跳三、双三/四三交叉点、阶段 phase 及启发式局势分 heuristic_score）。
    """
    fb = _ensure_fast_board(board)
    perspective = fb.now_playing if side is None else int(side)
    if perspective not in (1, -1):
        raise ValueError(f"side must be 1 or -1, got {side!r}")

    my_t = _scan_side_threats(fb, perspective)
    opp_t = _scan_side_threats(fb, -perspective)
    phase = _classify_phase(fb, my_t, opp_t)
    h_score = _compute_heuristic_score(fb, perspective, my_t, opp_t)

    return ThreatSummary(
        my_win_moves=my_t["win_moves"],
        opp_win_moves=opp_t["win_moves"],
        my_open_fours=my_t["open_fours"],
        opp_open_fours=opp_t["open_fours"],
        my_rush_fours=my_t["rush_fours"],
        opp_rush_fours=opp_t["rush_fours"],
        my_open_threes=my_t["open_threes"],
        opp_open_threes=opp_t["open_threes"],
        my_fork_points=my_t["fork_points"],
        opp_fork_points=opp_t["fork_points"],
        phase=phase,
        heuristic_score=h_score,
    )


def evaluate_board_score(board: object, side: Optional[int] = None) -> float:
    """Return tempo-aware heuristic evaluation score from `side`'s perspective."""
    fb = _ensure_fast_board(board)
    perspective = fb.now_playing if side is None else int(side)
    return scan_threats(fb, side=perspective).heuristic_score


def _top_tactical_moves(
    fb: FastBoard,
    threats_for_mover: ThreatSummary,
    limit: int = 5,
) -> List[str]:
    """Select top tactical candidate replies for the side currently to move."""
    ordered: List[str] = []
    seen: Set[str] = set()

    def _add_many(moves: List[str]) -> None:
        for m in moves:
            if m not in seen:
                seen.add(m)
                ordered.append(m)

    # Priority: win > block opp win > open-4 > block opp open-4 > fork > block fork > rush-4 > open-3
    if threats_for_mover.my_win_moves:
        _add_many(threats_for_mover.my_win_moves)
        return ordered[:limit]

    if threats_for_mover.opp_win_moves:
        # When opponent threatens 1-ply win, only blocking moves (or own wins, none here) matter
        _add_many(threats_for_mover.opp_win_moves)
        return ordered[:limit]

    _add_many(threats_for_mover.my_open_fours)
    _add_many(threats_for_mover.opp_open_fours)
    _add_many(threats_for_mover.my_fork_points)
    _add_many(threats_for_mover.opp_fork_points)
    _add_many(threats_for_mover.my_rush_fours)
    _add_many(threats_for_mover.opp_rush_fours)
    _add_many(threats_for_mover.my_open_threes)
    _add_many(threats_for_mover.opp_open_threes)

    if len(ordered) < limit:
        # Supplement with closest vacancies to last move and center
        center = (fb.size - 1) / 2.0
        last_pt = fb.moves[-1] if fb.moves else (fb.size // 2, fb.size // 2)
        vac = list(fb.adjacent_vacancies(radius=1))
        if not vac:
            vac = list(fb.adjacent_vacancies(radius=2))
        vac.sort(
            key=lambda p: (
                abs(p[0] - last_pt[0]) + abs(p[1] - last_pt[1]),
                abs(p[0] - center) + abs(p[1] - center),
                p[0],
                p[1],
            )
        )
        for pt in vac:
            mv = label(pt)
            if mv not in seen:
                seen.add(mv)
                ordered.append(mv)
                if len(ordered) >= limit:
                    break

    return ordered[:limit]



def _a_reply_pool(fb: FastBoard, threats: ThreatSummary, base: int) -> List[str]:
    """A: preserve every immediate win/block; otherwise expand tactical branches.
    Width is bounded at 12 for nonterminal tactical/positional replies.
    """
    urgent = threats.my_win_moves or threats.opp_win_moves
    if urgent:
        return list(dict.fromkeys(urgent))
    critical = set()
    for group in (threats.my_open_fours, threats.opp_open_fours,
                  threats.my_fork_points, threats.opp_fork_points,
                  threats.my_rush_fours, threats.opp_rush_fours):
        critical.update(group)
    width = min(12, max(base, len(critical)))
    return _top_tactical_moves(fb, threats, limit=width)


def simulate_candidates(
    board: object,
    candidate_moves: List[str],
    depth: int = 2,
    include_branches: bool = False,
    enhanced_lookahead: Optional[bool] = None,
) -> Dict[str, Dict[str, Any]]:
    """Counterfactually simulate each candidate move using fast play_stone/undo_move.

    反事实局部推演工具（Anti-Puppet 设计）：
    使用 O(1) play_stone/undo_move 推演每个候选落子 + 对手最强战术应手（及 depth>=3 时的
    己方后续应对），仅返回客观事实证据与威胁变化，绝不替模型指定唯一“最佳走法”。
    """
    enhanced = (os.getenv("GOMOKU_A_LOOKAHEAD", "0").strip().lower()
                in {"1", "true", "yes", "on"}
                if enhanced_lookahead is None else bool(enhanced_lookahead))
    sim = _ensure_fast_board(board).clone()
    my_side = sim.now_playing
    opp_side = -my_side
    pre_threats = scan_threats(sim, side=my_side)
    score_before = pre_threats.heuristic_score

    results: Dict[str, Dict[str, Any]] = {}
    depth = max(1, min(3, int(depth)))

    for raw_move in candidate_moves:
        move_str = raw_move.strip().upper() if isinstance(raw_move, str) else str(raw_move)
        try:
            pt = xy(move_str)
        except ValueError:
            results[move_str] = {"legal": False, "error": "Invalid coordinate format."}
            continue
        if not sim.is_legal(pt):
            results[move_str] = {"legal": False, "error": "Cell is occupied or out of bounds."}
            continue

        # Classify what this move itself creates before playing
        creates_open_four = move_str in pre_threats.my_open_fours
        creates_rush_four = move_str in pre_threats.my_rush_fours
        creates_open_three = move_str in pre_threats.my_open_threes
        creates_fork = move_str in pre_threats.my_fork_points

        sim.play_stone(pt)
        try:
            if sim.winner == my_side:
                results[move_str] = {
                    "legal": True,
                    "immediate_win": True,
                    "creates_unstoppable_open_four": False,
                    "creates_rush_four": creates_rush_four,
                    "creates_open_three": creates_open_three,
                    "creates_fork": creates_fork,
                    "opp_immediate_wins": [],
                    "opp_open_four_threats": [],
                    "opp_best_reply": None,
                    "opp_reply_wins": False,
                    "opp_reply_creates_unstoppable": False,
                    "opp_reply_creates_fork": False,
                    "score_before": score_before,
                    "score_after_my_move": 100000.0,
                    "score_after_opp_reply": 100000.0,
                    "score_delta": round(100000.0 - score_before, 2),
                    "my_best_followup": None,
                    "score_after_followup": None,
                    "notes": "Completes immediate 5-in-a-row win.",
                }
                continue

            after_my = scan_threats(sim, side=my_side)
            score_after_my = after_my.heuristic_score
            opp_wins_now = list(after_my.opp_win_moves)
            opp_o4_now = list(after_my.opp_open_fours)
            unstoppable_o4 = (len(after_my.my_win_moves) >= 2 and not opp_wins_now) or (
                creates_open_four and not opp_wins_now
            )

            if enhanced:
                # A double winning point is a sufficient short-horizon certificate
                # in freestyle, provided the opponent cannot win immediately.
                unstoppable_o4 = len(set(after_my.my_win_moves)) >= 2 and not opp_wins_now
            reply_evidence = []
            followup_nodes = 0
            opp_best_reply: Optional[str] = None
            opp_reply_wins = False
            opp_reply_unstoppable = False
            opp_reply_fork = False
            worst_score_for_me = score_after_my
            my_best_followup: Optional[str] = None
            score_after_followup: Optional[float] = None
            branch_evidence = []

            if depth >= 2 and not sim.is_ended():
                opp_perspective_threats = scan_threats(sim, side=opp_side)
                opp_replies = (_a_reply_pool(sim, opp_perspective_threats, base=4)
                               if enhanced else _top_tactical_moves(sim, opp_perspective_threats, limit=4))

                worst_score_for_me = float("inf")
                for reply_str in opp_replies:
                    r_pt = xy(reply_str)
                    if not sim.is_legal(r_pt):
                        continue
                    r_is_fork = reply_str in opp_perspective_threats.my_fork_points
                    sim.play_stone(r_pt)
                    try:
                        followup_evidence = []
                        own_next_wins = []
                        opp_next_wins = []
                        if sim.winner == opp_side:
                            eval_score = -100000.0
                            r_wins = True
                            r_unstoppable = True
                            f_move = None
                            f_score = None
                        else:
                            after_opp = scan_threats(sim, side=my_side)
                            eval_score = after_opp.heuristic_score
                            own_next_wins = list(after_opp.my_win_moves)
                            opp_next_wins = list(after_opp.opp_win_moves)
                            r_wins = False
                            r_unstoppable = (
                                len(after_opp.opp_win_moves) >= 2 and not after_opp.my_win_moves
                            )
                            f_move = None
                            f_score = None

                            # Optional depth-3 ply: check my strongest follow-up
                            if depth >= 3 and not sim.is_ended():
                                my_followups = (_a_reply_pool(sim, after_opp, base=3)
                                                if enhanced else _top_tactical_moves(sim, after_opp, limit=3))
                                best_f_val = float("-inf")
                                for fu_str in my_followups:
                                    fu_pt = xy(fu_str)
                                    if not sim.is_legal(fu_pt):
                                        continue
                                    sim.play_stone(fu_pt)
                                    followup_nodes += 1
                                    try:
                                        val = (
                                            100000.0
                                            if sim.winner == my_side
                                            else evaluate_board_score(sim, side=my_side)
                                        )
                                    finally:
                                        sim.undo_move()
                                    if include_branches:
                                        followup_evidence.append({"move": fu_str, "score": round(val, 2)})
                                    if val > best_f_val:
                                        best_f_val = val
                                        f_move = fu_str
                                        f_score = round(val, 2)
                                if f_score is not None:
                                    eval_score = f_score
                    finally:
                        sim.undo_move()

                    if include_branches:
                        branch_evidence.append({"opponent_reply": reply_str, "opponent_wins": r_wins,
                                                "opponent_unstoppable": r_unstoppable,
                                                "my_best_followup": f_move, "score_after_followup": f_score,
                                                "checked_followups": followup_evidence,
                                                "bounded_value": round(eval_score, 2)})

                    if enhanced:
                        reply_evidence.append({
                            "reply": reply_str, "wins_now": r_wins,
                            "creates_double_win": r_unstoppable and not r_wins,
                            "my_next_win_points": own_next_wins,
                            "opp_next_win_points": opp_next_wins,
                            "sampled_value": round(eval_score, 2),
                            "sampled_followup": f_move,
                        })
                    if eval_score < worst_score_for_me:
                        worst_score_for_me = round(eval_score, 2)
                        opp_best_reply = reply_str
                        opp_reply_wins = r_wins
                        opp_reply_unstoppable = r_unstoppable
                        opp_reply_fork = r_is_fork
                        my_best_followup = f_move
                        score_after_followup = f_score

                if worst_score_for_me == float("inf"):
                    worst_score_for_me = score_after_my

            # Build objective factual notes (never prescribing a single move)
            facts: List[str] = []
            if opp_wins_now:
                facts.append(f"leaves opponent 1-ply win at {opp_wins_now}")
            if unstoppable_o4:
                facts.append("creates unstoppable open-4 (2+ win points)")
            elif creates_rush_four:
                facts.append("creates forcing rush-4")
            if creates_fork:
                facts.append("creates multi-direction fork")
            elif creates_open_three:
                facts.append("creates open-3 threat")
            if opp_o4_now and not after_my.my_win_moves:
                facts.append(f"opponent retains open-4 creation at {opp_o4_now}")
            if opp_best_reply:
                if opp_reply_wins:
                    facts.append(f"opponent wins via {opp_best_reply}")
                elif opp_reply_unstoppable:
                    facts.append(f"opponent reply {opp_best_reply} forms unstoppable open-4")
                else:
                    facts.append(f"strongest opponent reply: {opp_best_reply}")
            if enhanced and reply_evidence:
                dangerous = [e["reply"] for e in reply_evidence
                             if e["wins_now"] or e["creates_double_win"]]
                if dangerous:
                    facts.append(f"sampled replies with immediate or double-win risk: {dangerous}")
                facts.append(f"checked {len(reply_evidence)} opponent replies (bounded search, not exhaustive)")
            if not facts:
                facts.append("quiet positional continuation")

            results[move_str] = {
                "legal": True,
                "immediate_win": False,
                "creates_unstoppable_open_four": unstoppable_o4,
                "creates_rush_four": creates_rush_four,
                "creates_open_three": creates_open_three,
                "creates_fork": creates_fork,
                "opp_immediate_wins": opp_wins_now,
                "opp_open_four_threats": opp_o4_now,
                "opp_best_reply": opp_best_reply,
                "opp_reply_wins": opp_reply_wins,
                "opp_reply_creates_unstoppable": opp_reply_unstoppable,
                "opp_reply_creates_fork": opp_reply_fork,
                "score_before": score_before,
                "score_after_my_move": score_after_my,
                "score_after_opp_reply": worst_score_for_me,
                "score_delta": round(worst_score_for_me - score_before, 2),
                "my_best_followup": my_best_followup,
                "score_after_followup": score_after_followup,
                "notes": "; ".join(facts) + ".",
            }
            if include_branches:
                results[move_str]["reply_branches"] = branch_evidence
                results[move_str]["verification_scope"] = "bounded_3ply_max4_replies_max3_followups_not_global_proof"
            if enhanced:
                results[move_str]["a_lookahead"] = {
                    "depth": depth,
                    "reply_nodes": len(reply_evidence),
                    "followup_nodes": followup_nodes,
                    "reply_evidence": reply_evidence,
                    "dangerous_replies": [e["reply"] for e in reply_evidence
                                          if e["wins_now"] or e["creates_double_win"]],
                    "forced_win_in_3": unstoppable_o4,
                    "search_scope": "bounded tactical sample; not exhaustive",
                }
        finally:
            sim.undo_move()

    return results


def _exists_open_four_defense(
    fb: FastBoard,
    my_side: int,
    pre: ThreatSummary,
) -> bool:
    """Check whether any legal move stops opponent's open-4 threat (or forces a counter-rush-4)."""
    probe_moves: List[str] = []
    seen: Set[str] = set()
    for grp in (
        pre.my_win_moves,
        pre.opp_open_fours,
        pre.my_open_fours,
        pre.my_rush_fours,
        pre.opp_fork_points,
    ):
        for mv in grp:
            if mv not in seen:
                seen.add(mv)
                probe_moves.append(mv)

    for mv in probe_moves:
        pt = xy(mv)
        if not fb.is_legal(pt):
            continue
        fb.play_stone(pt)
        try:
            if fb.winner == my_side:
                return True
            post = scan_threats(fb, side=my_side)
            if not post.opp_win_moves and (not post.opp_open_fours or bool(post.my_win_moves)):
                return True
        finally:
            fb.undo_move()
    return False


def safety_gate_check(board: object, move: str) -> Tuple[bool, str]:
    """Verify that `move` is legal and does not commit a 1-ply tactical blunder.

    本地安全门禁校验：
    1. 校验落子坐标合法且为空位；
    2. 校验不会放任对手下一步直接成五（当存在己方一步胜或可堵截方案时）；
    3. 校验不会在未形成己方先手冲四的情况下，放任对手下一步形成无解活四（当存在防守着法时）。
    """
    fb = _ensure_fast_board(board).clone()
    my_side = fb.now_playing

    if not isinstance(move, str):
        return False, f"Move {move!r} is not a valid coordinate string."
    move_str = move.strip().upper()
    try:
        pt = xy(move_str)
    except ValueError as exc:
        return False, f"Invalid coordinate {move!r}: {exc}"

    if not fb.is_legal(pt):
        return False, f"Move {move_str} is illegal (occupied or out of bounds)."

    pre = scan_threats(fb, side=my_side)

    fb.play_stone(pt)
    try:
        if fb.winner == my_side:
            return True, "Safe: immediate 5-in-a-row win."

        post = scan_threats(fb, side=my_side)

        # Gate 1: Opponent has immediate 1-ply win after our move
        if post.opp_win_moves:
            if pre.my_win_moves:
                return (
                    False,
                    f"Unsafe: {move_str} leaves opponent 1-ply win at {post.opp_win_moves} "
                    f"while immediate win {pre.my_win_moves} was available.",
                )
            if len(pre.opp_win_moves) <= 1:
                return (
                    False,
                    f"Unsafe: {move_str} fails to block opponent immediate 1-ply win at {post.opp_win_moves}.",
                )
            # Opponent already had >=2 immediate win points and we have no immediate win -> forced loss
            return (
                True,
                "Unavoidable opponent double-win threat; no blocking move prevents 1-ply loss.",
            )

        # Gate 2: Opponent retains an unblocked open-4 creation (from open-3 / jump-3)
        # without us creating a counter-forcing rush-4 / open-4
        if post.opp_open_fours and not post.my_win_moves:
            # Undo before probing alternative defensive moves
            fb.undo_move()
            try:
                can_defend = _exists_open_four_defense(fb, my_side, pre)
            finally:
                fb.play_stone(pt)
            if can_defend:
                return (
                    False,
                    f"Unsafe: {move_str} leaves unblocked opponent open-4 creation at "
                    f"{post.opp_open_fours} when a defensive block or forcing counter exists.",
                )
            return (
                True,
                "Opponent open-4 fork is unavoidable; no single block stops all threats.",
            )

        return True, "Safe: legal move with no immediate 1-ply win or unblocked open-4 blunder."
    finally:
        if fb.moves and fb.moves[-1] == pt:
            fb.undo_move()
