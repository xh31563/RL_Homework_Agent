"""Retrograde Blunder Critic & Episodic Memory Extractor for AGE-Gomoku.

Replays completed GameRecord trajectories, computes per-turn tactical threats
and heuristic evaluations, pinpoints the sharpest negative turning points t*
(retrograde root blunders where the losing side failed to block an opponent
four/open-three/fork or missed a winning move rather than already-lost endgame
turns), and synthesizes D4-canonical MemoryCase entries via either a reflection
LLM client (use_reflect_model=True) or deterministic offline rule extraction.
"""
from __future__ import annotations

import datetime
import hashlib
import inspect
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.common.schemas import GameRecord, MemoryCase, ThreatSummary
from src.memory.symmetry_d4 import (
    canonicalize_patch,
    extract_patch,
    render_patch_ascii,
    transform_local_coord,
)

__author__ = "Member C (D4 Memory & Blunder Critic)"

BOARD_SIZE_DEFAULT = 15
AXES: Tuple[Tuple[int, int], ...] = ((1, 0), (0, 1), (1, 1), (1, -1))


def coord_to_xy(coord: str, board_size: int = BOARD_SIZE_DEFAULT) -> Tuple[int, int]:
    """Convert standard Gomoku coordinate (e.g. 'H8', 'A1', 'O15') to (x, y).

    x corresponds to column A..O (0..14); y corresponds to row 1..15 (0..14).
    """
    text = coord.strip().upper()
    if len(text) < 2:
        raise ValueError(f"Invalid Gomoku coordinate: {coord!r}")
    col_ch = text[0]
    if not ("A" <= col_ch <= "Z"):
        raise ValueError(f"Invalid column letter in coordinate: {coord!r}")
    x = ord(col_ch) - ord("A")
    try:
        y = int(text[1:]) - 1
    except ValueError as exc:
        raise ValueError(f"Invalid row number in coordinate: {coord!r}") from exc
    if not (0 <= x < board_size and 0 <= y < board_size):
        raise ValueError(
            f"Coordinate {coord!r} -> ({x}, {y}) out of {board_size}x{board_size} bounds"
        )
    return (x, y)


def xy_to_coord(x: int, y: int, board_size: int = BOARD_SIZE_DEFAULT) -> str:
    """Convert (x, y) board indices back to coordinate string (e.g. (7, 7) -> 'H8')."""
    if not (0 <= x < board_size and 0 <= y < board_size):
        raise ValueError(
            f"Coordinates ({x}, {y}) out of {board_size}x{board_size} bounds"
        )
    return f"{chr(ord('A') + x)}{y + 1}"


# ---------------------------------------------------------------------------
# Lightweight Freestyle Gomoku Threat Scanner (standalone fallback + Member A hook)
# ---------------------------------------------------------------------------


def _creates_five_along_axis(
    board: List[List[int]],
    x: int,
    y: int,
    side: int,
    dx: int,
    dy: int,
    board_size: int,
) -> bool:
    """Return True if placing `side` at (x, y) yields >= 5 consecutive stones on (dx, dy)."""
    count = 1
    nx, ny = x + dx, y + dy
    while 0 <= nx < board_size and 0 <= ny < board_size and board[nx][ny] == side:
        count += 1
        nx += dx
        ny += dy
    nx, ny = x - dx, y - dy
    while 0 <= nx < board_size and 0 <= ny < board_size and board[nx][ny] == side:
        count += 1
        nx -= dx
        ny -= dy
    return count >= 5


def _count_axis_win_spots(
    board: List[List[int]],
    x: int,
    y: int,
    side: int,
    dx: int,
    dy: int,
    board_size: int,
) -> int:
    """Count distinct empty cells along (dx, dy) within +-4 of (x, y) that complete 5-in-a-row.

    Caller must have already set board[x][y] = side temporarily.
    """
    win_spots = 0
    for step in range(-4, 5):
        if step == 0:
            continue
        nx, ny = x + step * dx, y + step * dy
        if 0 <= nx < board_size and 0 <= ny < board_size and board[nx][ny] == 0:
            if _creates_five_along_axis(board, nx, ny, side, dx, dy, board_size):
                win_spots += 1
    return win_spots


def _axis_makes_open_three(
    board: List[List[int]],
    x: int,
    y: int,
    side: int,
    dx: int,
    dy: int,
    board_size: int,
) -> bool:
    """Return True if placing `side` at (x, y) enables an open four (>=2 win spots) in 1 move on (dx, dy).

    Caller must have already set board[x][y] = side temporarily.
    """
    for step in range(-3, 4):
        if step == 0:
            continue
        nx, ny = x + step * dx, y + step * dy
        if 0 <= nx < board_size and 0 <= ny < board_size and board[nx][ny] == 0:
            if _creates_five_along_axis(board, nx, ny, side, dx, dy, board_size):
                continue
            board[nx][ny] = side
            spots = _count_axis_win_spots(board, nx, ny, side, dx, dy, board_size)
            board[nx][ny] = 0
            if spots >= 2:
                return True
    return False


def _candidate_cells(board: List[List[int]], board_size: int, radius: int = 2) -> List[Tuple[int, int]]:
    """Collect empty cells within Chebyshev `radius` of any existing stone."""
    occupied: List[Tuple[int, int]] = []
    for x in range(board_size):
        col = board[x]
        for y in range(board_size):
            if col[y] != 0:
                occupied.append((x, y))
    if not occupied:
        mid = board_size // 2
        return [(mid, mid)]

    seen = set()
    candidates: List[Tuple[int, int]] = []
    for ox, oy in occupied:
        x_lo = max(0, ox - radius)
        x_hi = min(board_size - 1, ox + radius)
        y_lo = max(0, oy - radius)
        y_hi = min(board_size - 1, oy + radius)
        for nx in range(x_lo, x_hi + 1):
            col = board[nx]
            for ny in range(y_lo, y_hi + 1):
                if col[ny] == 0 and (nx, ny) not in seen:
                    seen.add((nx, ny))
                    candidates.append((nx, ny))
    candidates.sort()
    return candidates


def _classify_moves_for_side(
    board: List[List[int]],
    side: int,
    candidates: Sequence[Tuple[int, int]],
    board_size: int,
) -> Dict[str, List[str]]:
    """Classify tactical threats created by hypothetical moves of `side`."""
    win_moves: List[str] = []
    open_fours: List[str] = []
    rush_fours: List[str] = []
    open_threes: List[str] = []
    fork_points: List[str] = []

    for x, y in candidates:
        coord = xy_to_coord(x, y, board_size)
        is_win = False
        open_four_axes = 0
        rush_four_axes = 0
        open_three_axes = 0

        for dx, dy in AXES:
            if _creates_five_along_axis(board, x, y, side, dx, dy, board_size):
                is_win = True
                break

        if is_win:
            win_moves.append(coord)
            continue

        board[x][y] = side
        for dx, dy in AXES:
            win_spots = _count_axis_win_spots(board, x, y, side, dx, dy, board_size)
            if win_spots >= 2:
                open_four_axes += 1
            elif win_spots == 1:
                rush_four_axes += 1
            elif _axis_makes_open_three(board, x, y, side, dx, dy, board_size):
                open_three_axes += 1
        board[x][y] = 0

        if open_four_axes > 0:
            open_fours.append(coord)
        if rush_four_axes > 0:
            rush_fours.append(coord)
        if open_three_axes > 0:
            open_threes.append(coord)

        total_fours = open_four_axes + rush_four_axes
        if (
            total_fours >= 2
            or (total_fours >= 1 and open_three_axes >= 1)
            or open_three_axes >= 2
        ):
            fork_points.append(coord)

    return {
        "win_moves": win_moves,
        "open_fours": open_fours,
        "rush_fours": rush_fours,
        "open_threes": open_threes,
        "fork_points": fork_points,
    }


def _fallback_scan_threats(board: List[List[int]], side: int) -> ThreatSummary:
    """Pure-Python Freestyle Gomoku threat scanner (used when src.core is unavailable)."""
    board_size = len(board)
    candidates = _candidate_cells(board, board_size, radius=2)
    my_t = _classify_moves_for_side(board, side, candidates, board_size)
    opp_t = _classify_moves_for_side(board, -side, candidates, board_size)

    # Heuristic evaluation from `side`'s perspective (side to move)
    score = 0.0
    if my_t["win_moves"]:
        score += 10000.0
    if opp_t["win_moves"]:
        if len(opp_t["win_moves"]) >= 2:
            score -= 9000.0
        else:
            score -= 4200.0

    score += min(len(my_t["open_fours"]), 2) * 3200.0
    score -= min(len(opp_t["open_fours"]), 2) * 2800.0
    score += min(len(my_t["fork_points"]), 2) * 1600.0
    score -= min(len(opp_t["fork_points"]), 2) * 1400.0
    score += min(len(my_t["rush_fours"]), 4) * 380.0
    score -= min(len(opp_t["rush_fours"]), 4) * 340.0
    score += min(len(my_t["open_threes"]), 4) * 300.0
    score -= min(len(opp_t["open_threes"]), 4) * 280.0

    stone_count = sum(1 for x in range(board_size) for y in range(board_size) if board[x][y] != 0)
    if stone_count <= 4:
        phase = "opening"
    elif opp_t["win_moves"] or opp_t["open_fours"] or opp_t["fork_points"]:
        phase = "urgent_defense"
    elif my_t["win_moves"] or my_t["open_fours"] or my_t["fork_points"]:
        phase = "attack"
    else:
        phase = "midgame"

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
        opp_fork_points=opp_t["opp_fork_points"] if "opp_fork_points" in opp_t else opp_t["fork_points"],
        phase=phase,
        heuristic_score=round(score, 2),
    )


def scan_board_threats(board: List[List[int]], side: int) -> ThreatSummary:
    """Scan threats on `board` for `side`, preferring Member A's src.core.tools if available."""
    try:
        from src.common.board_utils import FastBoard  # type: ignore
        from src.core.tools import scan_threats  # type: ignore

        board_size = len(board)
        fb = FastBoard(size=board_size)
        fb.board = [list(col) for col in board]
        fb.moves = [
            (x, y)
            for x in range(board_size)
            for y in range(board_size)
            if board[x][y] != 0
        ]
        fb._winner_history = [0] * len(fb.moves)
        fb.now_playing = side
        result = scan_threats(fb, side)
        if isinstance(result, ThreatSummary):
            return result
    except Exception:
        pass
    return _fallback_scan_threats(board, side)


def _chebyshev_dist(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _choose_best_defensive_move(
    board: List[List[int]],
    side: int,
    candidate_coords: Sequence[str],
    board_size: int,
) -> Optional[str]:
    """Simulate candidate defensive moves and select the one minimizing opponent threats."""
    best_coord: Optional[str] = None
    best_eval = -1e12
    for coord in candidate_coords:
        x, y = coord_to_xy(coord, board_size)
        if board[x][y] != 0:
            continue
        board[x][y] = side
        opp_after = scan_board_threats(board, -side)
        board[x][y] = 0
        # We want to minimize opponent's winning / open-four / fork chances
        penalty = (
            len(opp_after.my_win_moves) * 10000.0
            + len(opp_after.my_open_fours) * 3500.0
            + len(opp_after.my_fork_points) * 1800.0
            + opp_after.heuristic_score
        )
        val = -penalty
        if val > best_eval:
            best_eval = val
            best_coord = coord
    return best_coord


def _deterministic_lesson_for_blunder(blunder: Dict[str, Any]) -> Tuple[str, str]:
    """Generate concise deterministic (failure_reason, lesson_rule) when offline."""
    tags = blunder.get("threat_tags", [])
    played = blunder.get("played_move", "?")
    rec = blunder.get("recommended_move")
    rec_str = rec if rec else "the critical tactical point"

    if "missed_win" in tags:
        reason = f"Played {played} instead of completing an immediate 5-in-a-row win at {rec_str}."
        rule = "Always verify immediate winning lines first; take any 5-in-a-row immediately before considering other moves."
    elif "missed_block_four" in tags:
        reason = f"Played {played} and failed to block opponent's immediate 4-in-a-row winning threat at {rec_str}."
        rule = "When the opponent has a 4-in-a-row threat and you lack an immediate win, blocking the winning cell is mandatory."
    elif "missed_block_open_three" in tags:
        reason = f"Played {played} while ignoring opponent's live three, allowing an unstoppable open four at {rec_str}."
        rule = "Block opponent open threes (including jump threes) immediately unless you have a forcing four or immediate win."
    elif "missed_block_fork" in tags:
        reason = f"Played {played} and left opponent's double-threat fork point {rec_str} uncontested."
        rule = "Detect and occupy opponent 3-3 / 4-3 / 4-4 fork intersections before they can launch a double attack."
    elif "missed_open_four" in tags:
        reason = f"Played {played} and missed creating a decisive open four at {rec_str}."
        rule = "When safe from opponent immediate wins, seize unstoppable open-four formations immediately."
    elif "missed_fork" in tags:
        reason = f"Played {played} and missed a winning double-threat fork at {rec_str}."
        rule = "Prioritize fork points (4-3 or 3-3) when the opponent has no urgent counter-four."
    else:
        reason = (
            f"Played passive move {played} causing a sharp tactical evaluation drop; "
            f"{rec_str} preserved initiative and defensive control."
        )
        rule = "Keep moves tightly connected to active threat rays; avoid passive distant moves during sharp midgame exchanges."
    return reason, rule


class BlunderCritic:
    """Retrograde blunder localizer and D4 episodic memory synthesizer.

    复盘失误定位器与 D4 对称情景记忆提取器：
    1. locate_blunder_turns: 逐手重放对局，定位败方最关键的负向转折手 t*（过滤已必败残局）；
    2. reflect_and_extract: 围绕失误焦点提取 D4 规范局部补丁，调用反思 LLM 或确定性规则
       合成结构化 MemoryCase 教训卡片。
    """

    def __init__(
        self,
        llm_client: Optional[Any] = None,
        patch_size: int = 9,
        board_size: int = BOARD_SIZE_DEFAULT,
    ) -> None:
        if patch_size <= 0 or patch_size % 2 == 0:
            raise ValueError(f"patch_size must be a positive odd integer, got {patch_size}")
        self.llm_client = llm_client
        self.patch_size = patch_size
        self.board_size = board_size

    def locate_blunder_turns(
        self,
        record: GameRecord,
        losing_side: Optional[int] = None,
        top_k: int = 2,
    ) -> List[Dict[str, Any]]:
        """Replay `record.moves` and locate the top_k sharpest blunder turning points.

        Args:
            record: Completed GameRecord with chronological move strings.
            losing_side: Side to critique (1=Black, -1=White). Defaults to the loser
                inferred from `record.winner`.
            top_k: Maximum number of critical blunder turns to return.

        Returns:
            List of blunder dictionaries ranked by severity descending.
        """
        if top_k <= 0 or not record.moves:
            return []

        if losing_side is None:
            if record.winner == 1:
                losing_side = -1
            elif record.winner == -1:
                losing_side = 1
            else:
                return []

        if losing_side not in (1, -1):
            raise ValueError(f"losing_side must be 1 or -1, got {losing_side!r}")

        board: List[List[int]] = [
            [0 for _ in range(self.board_size)] for _ in range(self.board_size)
        ]
        blunders: List[Dict[str, Any]] = []

        for idx, raw_move in enumerate(record.moves):
            move_str = raw_move.strip().upper()
            turn = idx + 1  # 1-indexed move number
            side_t = 1 if (turn % 2 == 1) else -1
            mx, my = coord_to_xy(move_str, self.board_size)

            if side_t != losing_side:
                board[mx][my] = side_t
                continue

            # Snapshot board BEFORE losing_side plays `move_str`
            board_before = [list(col) for col in board]
            last_opp_move = record.moves[idx - 1].strip().upper() if idx > 0 else None
            threats_before = scan_board_threats(board_before, losing_side)
            score_before = threats_before.heuristic_score

            # Play the actual move and evaluate post-move opponent threats
            board[mx][my] = losing_side
            opp_threats_after = scan_board_threats(board, -losing_side)
            my_threats_after = scan_board_threats(board, losing_side)
            score_after = -opp_threats_after.heuristic_score
            score_drop = max(0.0, score_before - score_after)

            # Determine if losing_side was ALREADY in an unstoppable loss before playing
            already_dead = (
                not threats_before.my_win_moves
                and len(threats_before.opp_win_moves) >= 2
            )

            tags: List[str] = []
            recommended_move: Optional[str] = None
            severity = 0.0

            # Did our move create an immediate 5-in-a-row win? If so, not a blunder.
            if move_str in threats_before.my_win_moves:
                continue

            # Check whether our played move created a forcing counter-four (opponent must answer)
            created_counter_four = bool(my_threats_after.my_win_moves)

            # 1. Missed immediate win
            if threats_before.my_win_moves:
                tags.extend(["missed_win", "attack"])
                recommended_move = threats_before.my_win_moves[0]
                severity = 100.0

            # 2. Failed to block a single opponent immediate winning four
            elif len(threats_before.opp_win_moves) == 1 and move_str not in threats_before.opp_win_moves:
                tags.extend(["missed_block_four", "urgent_defense"])
                recommended_move = threats_before.opp_win_moves[0]
                severity = 95.0

            # 3. Failed to block opponent open-three (allowing opponent immediate open-four)
            elif (
                not already_dead
                and threats_before.opp_open_fours
                and opp_threats_after.my_open_fours
                and not created_counter_four
            ):
                best_def = _choose_best_defensive_move(
                    board_before, losing_side, threats_before.opp_open_fours, self.board_size
                )
                tags.extend(["missed_block_open_three", "urgent_defense"])
                recommended_move = best_def or threats_before.opp_open_fours[0]
                severity = 84.0

            # 4. Failed to block opponent fork point (3-3 / 4-3 / 4-4)
            elif (
                not already_dead
                and threats_before.opp_fork_points
                and opp_threats_after.my_fork_points
                and not created_counter_four
            ):
                best_def = _choose_best_defensive_move(
                    board_before, losing_side, threats_before.opp_fork_points, self.board_size
                )
                tags.extend(["missed_block_fork", "urgent_defense"])
                recommended_move = best_def or threats_before.opp_fork_points[0]
                severity = 76.0

            # 5. Missed creating our own unstoppable open four
            elif (
                not already_dead
                and not threats_before.opp_win_moves
                and threats_before.my_open_fours
                and move_str not in threats_before.my_open_fours
            ):
                tags.extend(["missed_open_four", "attack"])
                recommended_move = threats_before.my_open_fours[0]
                severity = 70.0

            # 6. Missed creating our own fork when no urgent opponent threat exists
            elif (
                not already_dead
                and not threats_before.opp_win_moves
                and not threats_before.opp_open_fours
                and threats_before.my_fork_points
                and move_str not in threats_before.my_fork_points
            ):
                tags.extend(["missed_fork", "attack"])
                recommended_move = threats_before.my_fork_points[0]
                severity = 64.0

            # 7. Sharp negative heuristic drop (even without explicit single-pattern tag)
            elif not already_dead and score_drop >= 300.0:
                tags.extend(["heuristic_drop", threats_before.phase])
                # Suggest best defensive/tactical move among urgent threats if available
                pool = (
                    threats_before.opp_open_threes
                    or threats_before.opp_rush_fours
                    or threats_before.my_open_threes
                )
                if pool:
                    recommended_move = _choose_best_defensive_move(
                        board_before, losing_side, pool, self.board_size
                    )
                severity = min(58.0, 20.0 + score_drop / 120.0)

            elif already_dead and score_drop > 0.0:
                # Already forced loss: keep only as low-priority fallback
                tags.extend(["forced_loss_endgame", "urgent_defense"])
                recommended_move = threats_before.opp_win_moves[0]
                severity = 10.0

            if severity <= 0.0:
                continue

            # Add small tie-breaking bonus proportional to actual evaluation drop
            severity = round(severity + min(8.0, score_drop / 1500.0), 3)

            # Choose patch focus coordinate so retrieval at last_move aligns naturally
            focus_xy = self._select_focus_xy(
                last_opp_move=last_opp_move,
                recommended_move=recommended_move,
                played_move=move_str,
            )
            focus_coord = xy_to_coord(focus_xy[0], focus_xy[1], self.board_size)

            # Deduplicate tags preserving order
            unique_tags: List[str] = []
            for tg in tags:
                if tg and tg not in unique_tags:
                    unique_tags.append(tg)

            blunder_entry: Dict[str, Any] = {
                "turn": turn,
                "side": losing_side,
                "played_move": move_str,
                "recommended_move": recommended_move,
                "focus_coord": focus_coord,
                "focus_xy": focus_xy,
                "score_before": score_before,
                "score_after": score_after,
                "score_drop": round(score_drop, 2),
                "severity": severity,
                "threat_tags": unique_tags,
                "board_before": board_before,
                "last_opponent_move": last_opp_move,
                "threats_before": threats_before.to_dict(),
            }
            reason, _ = _deterministic_lesson_for_blunder(blunder_entry)
            blunder_entry["reason"] = reason
            blunders.append(blunder_entry)

        # Rank by severity descending, then earlier root blunder slightly preferred on exact tie
        blunders.sort(key=lambda b: (-b["severity"], b["turn"]))
        return blunders[:top_k]

    def _select_focus_xy(
        self,
        last_opp_move: Optional[str],
        recommended_move: Optional[str],
        played_move: str,
    ) -> Tuple[int, int]:
        """Choose the patch center (cx, cy) maximizing retrieval alignment at future turns."""
        radius = self.patch_size // 2
        last_xy = coord_to_xy(last_opp_move, self.board_size) if last_opp_move else None
        rec_xy = coord_to_xy(recommended_move, self.board_size) if recommended_move else None
        played_xy = coord_to_xy(played_move, self.board_size)

        if last_xy is not None:
            if rec_xy is None or _chebyshev_dist(last_xy, rec_xy) <= radius:
                return last_xy
        if rec_xy is not None:
            return rec_xy
        return played_xy

    def _call_reflect_llm(
        self,
        record: GameRecord,
        blunder: Dict[str, Any],
        patch_ascii: str,
    ) -> Optional[Dict[str, Any]]:
        """Invoke llm_client.chat_json(..., use_reflect_model=True) safely if provided."""
        if self.llm_client is None or not hasattr(self.llm_client, "chat_json"):
            return None

        system_prompt = (
            "You are a 15x15 Freestyle Gomoku grandmaster blunder critic. "
            "Analyze the critical blunder and return ONLY a JSON object with keys: "
            "'failure_reason' (1 concise sentence), "
            "'lesson_rule' (1 actionable general tactical rule), "
            "'threat_tags' (list of 1-3 short snake_case strings)."
        )
        user_prompt = (
            f"Game ID: {record.game_id}\n"
            f"Turn: {blunder['turn']} | Side: {'Black(X)' if blunder['side'] == 1 else 'White(O)'}\n"
            f"Last opponent move: {blunder.get('last_opponent_move')}\n"
            f"Played blunder move: {blunder['played_move']}\n"
            f"Recommended tactical move: {blunder.get('recommended_move')}\n"
            f"Detected threat tags: {blunder.get('threat_tags')}\n"
            f"Heuristic drop: {blunder.get('score_drop')}\n"
            f"Deterministic diagnosis: {blunder.get('reason')}\n"
            f"Local {self.patch_size}x{self.patch_size} patch (M=me, O=opp, .=empty, #=border):\n"
            f"{patch_ascii}\n"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        reflect_schema = {
            "type": "object",
            "properties": {
                "failure_reason": {"type": "string"},
                "lesson_rule": {"type": "string"},
                "threat_tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["failure_reason", "lesson_rule", "threat_tags"],
            "additionalProperties": False,
        }

        try:
            chat_json = self.llm_client.chat_json
            sig = inspect.signature(chat_json)
            params = sig.parameters
            if "system_prompt" in params and "user_prompt" in params:
                kwargs: Dict[str, Any] = {
                    "system_prompt": system_prompt,
                    "user_prompt": user_prompt,
                    "use_reflect_model": True,
                }
                if "schema" in params:
                    kwargs["schema"] = reflect_schema
                raw = chat_json(**kwargs)
            elif "messages" in params:
                raw = chat_json(messages=messages, use_reflect_model=True)
            else:
                raw = chat_json(messages, use_reflect_model=True)

            # Support both plain dict returns and (dict, meta) tuple returns
            if isinstance(raw, tuple) and len(raw) >= 1 and isinstance(raw[0], dict):
                return raw[0]
            if isinstance(raw, dict):
                return raw
        except Exception:
            return None
        return None

    def reflect_and_extract(
        self,
        record: GameRecord,
        losing_side: Optional[int] = None,
        top_k: int = 2,
    ) -> List[MemoryCase]:
        """Locate blunder turns and extract D4-canonical MemoryCase lessons.

        Args:
            record: Completed GameRecord.
            losing_side: Optional explicit side (1 or -1) to analyze.
            top_k: Maximum number of MemoryCase lessons to extract from this game.

        Returns:
            List of structured MemoryCase instances ready for EpisodicMemoryStore.
        """
        blunders = self.locate_blunder_turns(
            record, losing_side=losing_side, top_k=top_k
        )
        if not blunders:
            return []

        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        cases: List[MemoryCase] = []

        for blunder in blunders:
            board_before = blunder["board_before"]
            side = blunder["side"]
            focus_xy: Tuple[int, int] = blunder["focus_xy"]
            cx, cy = focus_xy

            # Extract & canonicalize local D4 patch around focus_xy
            patch = extract_patch(board_before, focus_xy, side, self.patch_size)
            canonical_key, transform_id = canonicalize_patch(patch)

            # Map bad move and recommended better move into the canonical local frame
            bx, by = coord_to_xy(blunder["played_move"], self.board_size)
            bad_move_local = transform_local_coord(bx - cx, by - cy, transform_id)

            better_move_local: Optional[Tuple[int, int]] = None
            if blunder.get("recommended_move"):
                gx, gy = coord_to_xy(blunder["recommended_move"], self.board_size)
                better_move_local = transform_local_coord(
                    gx - cx, gy - cy, transform_id
                )

            # Deterministic synthesis (default + fallback)
            det_reason, det_rule = _deterministic_lesson_for_blunder(blunder)
            failure_reason = det_reason
            lesson_rule = det_rule
            threat_tags = list(blunder.get("threat_tags", []))

            # Optional LLM-powered reflection when llm_client is provided
            if self.llm_client is not None:
                patch_ascii = render_patch_ascii(patch)
                llm_out = self._call_reflect_llm(record, blunder, patch_ascii)
                if isinstance(llm_out, dict):
                    llm_reason = llm_out.get("failure_reason")
                    llm_rule = llm_out.get("lesson_rule")
                    llm_tags = llm_out.get("threat_tags")
                    if isinstance(llm_reason, str) and llm_reason.strip():
                        failure_reason = llm_reason.strip()
                    if isinstance(llm_rule, str) and llm_rule.strip():
                        lesson_rule = llm_rule.strip()
                    if isinstance(llm_tags, list):
                        for tg in llm_tags:
                            if isinstance(tg, str) and tg.strip():
                                clean_tg = tg.strip().lower().replace(" ", "_")
                                if clean_tg not in threat_tags:
                                    threat_tags.append(clean_tg)

            # Deterministic short hash for case_id
            digest_src = f"{record.game_id}|{blunder['turn']}|{canonical_key}|{bad_move_local}"
            short_hash = hashlib.sha1(digest_src.encode("utf-8")).hexdigest()[:8]
            case_id = f"mem_{record.game_id}_t{blunder['turn']}_{short_hash}"

            cases.append(
                MemoryCase(
                    case_id=case_id,
                    game_id=record.game_id,
                    turn=int(blunder["turn"]),
                    canonical_key=canonical_key,
                    patch_size=self.patch_size,
                    threat_tags=threat_tags,
                    bad_move_local=bad_move_local,
                    better_move_local=better_move_local,
                    failure_reason=failure_reason,
                    lesson_rule=lesson_rule,
                    created_at=now_iso,
                )
            )

        return cases
