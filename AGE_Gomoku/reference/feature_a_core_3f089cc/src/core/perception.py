"""Board perception module: 2D highlighted ASCII + 4-direction 1D ray slices + focus candidates.

Translates a raw Gomoku board state into a structured `BoardContext` that
reduces LLM 2D spatial/diagonal hallucination by combining:
1. Highlighted 2D ASCII board (`[X]`/`[O]` on last move),
2. Explicit 4-direction 1D ray views around recent moves and urgent threats,
3. Full legal candidate pool and tactically prioritized `focus_candidates`.
"""
from __future__ import annotations

import os

from typing import List, Optional, Set, Tuple

from src.common.board_utils import FastBoard, label, xy
from src.common.schemas import BoardContext, ThreatSummary
from src.core.tools import scan_threats

__author__ = "Member A (Core Engine & Tools)"

_RAY_AXES: Tuple[Tuple[str, int, int], ...] = (
    ("—", 1, 0),
    ("|", 0, 1),
    ("\\", 1, 1),
    ("/", 1, -1),
)
_SYMBOLS = {1: "X", -1: "O", 0: "."}


def _format_ray_slice(
    fb: FastBoard,
    anchor: Tuple[int, int],
    axis_name: str,
    dx: int,
    dy: int,
    span: int = 4,
) -> str:
    """Format a 1D coordinate-annotated ray slice centered at `anchor`."""
    ax, ay = anchor
    size = fb.size
    grid = fb.board
    parts: List[str] = []
    for step in range(-span, span + 1):
        nx = ax + dx * step
        ny = ay + dy * step
        if 0 <= nx < size and 0 <= ny < size:
            sym = _SYMBOLS[grid[nx][ny]]
            coord = label((nx, ny))
            if step == 0:
                parts.append(f"[{coord}={sym}]")
            else:
                parts.append(f"{coord}={sym}")
    return f"  {axis_name} : " + " ".join(parts)


def _extract_ray_views(
    fb: FastBoard,
    threats: ThreatSummary,
    max_anchors: int = 4,
    span: int = 4,
) -> str:
    """Build 4-direction 1D ray views around the last move and critical threats.

    围绕最后一手与关键威胁点提取横/竖/正斜/反斜四个方向的 1D 射线视图，
    显著降低 LLM 在 2D 棋盘上的斜线与跳冲四视觉错觉。
    """
    if not fb.moves:
        center = label((fb.size // 2, fb.size // 2))
        return f"Empty {fb.size}x{fb.size} board; center {center} is the standard opening anchor."

    anchors: List[Tuple[Tuple[int, int], str]] = []
    seen: Set[Tuple[int, int]] = set()

    def _add_anchor(pt: Tuple[int, int], tag: str) -> None:
        if pt not in seen and len(anchors) < max_anchors:
            seen.add(pt)
            anchors.append((pt, tag))

    # Always anchor on the last move first
    _add_anchor(fb.moves[-1], "last_move")

    # Add highest-priority tactical threat points
    priority_groups: Tuple[Tuple[List[str], str], ...] = (
        (threats.my_win_moves, "my_win"),
        (threats.opp_win_moves, "opp_win"),
        (threats.my_open_fours, "my_open4"),
        (threats.opp_open_fours, "opp_open4"),
        (threats.my_fork_points, "my_fork"),
        (threats.opp_fork_points, "opp_fork"),
        (threats.my_rush_fours, "my_rush4"),
        (threats.opp_rush_fours, "opp_rush4"),
    )
    for moves_list, tag in priority_groups:
        for mv in moves_list:
            if len(anchors) >= max_anchors:
                break
            _add_anchor(xy(mv), tag)
        if len(anchors) >= max_anchors:
            break

    # If board is quiet, also anchor on the previous move for context
    if len(anchors) < 2 and len(fb.moves) >= 2:
        _add_anchor(fb.moves[-2], "prev_move")

    blocks: List[str] = []
    for pt, tag in anchors:
        coord = label(pt)
        lines = [f"[Anchor {coord} ({tag})]"]
        for axis_name, dx, dy in _RAY_AXES:
            lines.append(_format_ray_slice(fb, pt, axis_name, dx, dy, span=span))
        blocks.append("\n".join(lines))
    return "\n".join(blocks)



def _recent_board(fb: FastBoard) -> str:
    """A: fixed-width cells, age 1=newest, 3=third newest."""
    recent = {pt: age for age, pt in enumerate(reversed(fb.moves[-3:]), 1)}
    rows = ["   " + "".join(f" {chr(65+x)} " for x in range(fb.size))]
    for y in range(fb.size):
        cells = []
        for x in range(fb.size):
            sym = _SYMBOLS[fb.board[x][y]]
            age = recent.get((x, y))
            if age == 1 and sym != ".":
                cells.append(f"[{sym}]")
            elif age and sym != ".":
                cells.append(f"{sym}{age} ")
            else:
                cells.append(f" {sym} ")
        rows.append(f"{y+1:2d} " + "".join(cells))
    history = ", ".join(
        f"{age}:{label(pt)}={_SYMBOLS[fb.board[pt[0]][pt[1]]]}"
        for pt, age in recent.items()
    ) or "None"
    return "\n".join(rows) + "\nRecent moves ([X]/[O]=newest; X2/O2=previous; X3/O3=third newest): " + history


def _compact_ray_views(fb: FastBoard, threats: ThreatSummary, budget: int = 6) -> str:
    """A: prioritize both sides' threats; compact rays retain exact coordinates."""
    if not fb.moves:
        return _extract_ray_views(fb, threats)
    tags = {}
    ordered = []
    def add(pt, tag):
        if pt not in tags:
            tags[pt] = []
            ordered.append(pt)
        if tag not in tags[pt]:
            tags[pt].append(tag)
    groups = [
        ("win", threats.my_win_moves, threats.opp_win_moves),
        ("open4", threats.my_open_fours, threats.opp_open_fours),
        ("fork", threats.my_fork_points, threats.opp_fork_points),
        ("rush4", threats.my_rush_fours, threats.opp_rush_fours),
        ("open3", threats.my_open_threes, threats.opp_open_threes),
    ]
    add(fb.moves[-1], "last_move")
    # Alternate sides within each urgency level before additional
    # same-side points. All tags are retained even for duplicate anchors.
    for kind, own, opp in groups:
        for k in range(max(len(own), len(opp))):
            for side, moves in (("my", own), ("opp", opp)):
                if k < len(moves):
                    add(xy(moves[k]), f"{side}_{kind}")
    for age, pt in enumerate(reversed(fb.moves[-3:]), 1):
        add(pt, f"recent{age}")
    chosen = ordered[:budget]
    lines = ["Compact rays: start coordinate + 9 cells, offsets -4..+4; "
             "center=anchor, #=outside, X=black, O=white, .=empty.",
             "Directions H=(+1,0), V=(0,+1), D=(+1,+1), A=(+1,-1)."]
    for ax, ay in chosen:
        lines.append(f"[Anchor {label((ax,ay))} ({','.join(tags[(ax,ay)])})]")
        for name, dx, dy in (("H",1,0),("V",0,1),("D",1,1),("A",1,-1)):
            cells = []
            start = None
            for k in range(-4, 5):
                x,y = ax+k*dx,ay+k*dy
                inside = 0<=x<fb.size and 0<=y<fb.size
                if inside and start is None:
                    start = label((x,y))
                cells.append(_SYMBOLS[fb.board[x][y]] if inside else "#")
            lines.append(f"  {name} {start}: {''.join(cells)}")
    omitted = len(ordered)-len(chosen)
    lines.append(f"Ray anchors shown={len(chosen)}; omitted={omitted}. Consult the separate threat summary for other points.")
    return "\n".join(lines)


def _local_stone_density(fb: FastBoard, pt: Tuple[int, int]) -> int:
    """Count existing stones within Chebyshev distance 1 of `pt`."""
    x, y = pt
    size = fb.size
    grid = fb.board
    cnt = 0
    for nx in range(max(0, x - 1), min(size, x + 2)):
        col = grid[nx]
        for ny in range(max(0, y - 1), min(size, y + 2)):
            if (nx != x or ny != y) and col[ny] != 0:
                cnt += 1
    return cnt


def _prioritize_candidates(
    fb: FastBoard,
    candidates: List[str],
    threats: ThreatSummary,
    max_focus: int,
) -> List[str]:
    """Order legal candidates by tactical urgency, local density, and center proximity."""
    cand_set = set(candidates)
    focus: List[str] = []
    seen: Set[str] = set()

    def _add_bucket(bucket: List[str]) -> None:
        for mv in bucket:
            if mv in cand_set and mv not in seen:
                seen.add(mv)
                focus.append(mv)
                if len(focus) >= max_focus:
                    return

    for bucket in (
        threats.my_win_moves,
        threats.opp_win_moves,
        threats.my_open_fours,
        threats.opp_open_fours,
        threats.my_fork_points,
        threats.opp_fork_points,
        threats.my_rush_fours,
        threats.opp_rush_fours,
        threats.my_open_threes,
        threats.opp_open_threes,
    ):
        _add_bucket(bucket)
        if len(focus) >= max_focus:
            return focus

    # Rank remaining legal candidates by local engagement, closeness to last move, and center
    center = (fb.size - 1) / 2.0
    last_pt = fb.moves[-1] if fb.moves else (fb.size // 2, fb.size // 2)
    remaining = [mv for mv in candidates if mv not in seen]

    def _sort_key(mv: str) -> Tuple[int, int, float, int, int]:
        px, py = xy(mv)
        density = _local_stone_density(fb, (px, py))
        dist_last = abs(px - last_pt[0]) + abs(py - last_pt[1])
        dist_center = abs(px - center) + abs(py - center)
        return (-density, dist_last, dist_center, px, py)

    remaining.sort(key=_sort_key)
    for mv in remaining:
        focus.append(mv)
        if len(focus) >= max_focus:
            break

    return focus


def build_board_context(
    board: object,
    allowed_options: Optional[List[str]] = None,
    radius: int = 2,
    max_focus: int = 20,
    enhanced_perception: Optional[bool] = None,
) -> BoardContext:
    """Build a structured `BoardContext` from a `FastBoard` or `Option2/ChessBoard`.

    构建统一的局面感知上下文 `BoardContext`：包含高亮 2D 棋盘、4 方向 1D 射线视图、
    全盘威胁摘要、合法候选池以及按战术紧迫度排序的 focus_candidates。
    """
    fb = board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)
    threats = scan_threats(fb, side=fb.now_playing)
    enhanced = (os.getenv("GOMOKU_A_PERCEPTION", "0").strip().lower()
                in {"1", "true", "yes", "on"}
                if enhanced_perception is None else bool(enhanced_perception))
    board_ascii = _recent_board(fb) if enhanced else fb.to_ascii(highlight_last=True)
    ray_views = _compact_ray_views(fb, threats) if enhanced else _extract_ray_views(fb, threats)

    if allowed_options is not None:
        legal_cands: List[str] = []
        seen: Set[str] = set()
        for opt in allowed_options:
            if not isinstance(opt, str):
                continue
            mv = opt.strip().upper()
            try:
                pt = xy(mv)
            except ValueError:
                continue
            if fb.is_legal(pt) and mv not in seen:
                seen.add(mv)
                legal_cands.append(mv)
        candidates = legal_cands
    else:
        candidates = fb.legal_candidates(radius=radius)

    focus_candidates = _prioritize_candidates(
        fb,
        candidates,
        threats,
        max_focus=max(1, int(max_focus)),
    )
    last_move_str = label(fb.moves[-1]) if fb.moves else None

    return BoardContext(
        board_size=fb.size,
        board_matrix=[col[:] for col in fb.board],
        moves=list(fb.moves),
        side=fb.now_playing,
        last_move=last_move_str,
        candidates=candidates,
        focus_candidates=focus_candidates,
        board_ascii=board_ascii,
        ray_views=ray_views,
        threats=threats,
    )
