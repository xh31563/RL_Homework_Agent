"""D4 Dihedral Symmetry & Local Tactical Patch Utilities for AGE-Gomoku.

Provides perspective-normalized local patch extraction around a board focus,
all 8 D4 dihedral symmetries (4 rotations x 2 reflections) on both patches and
relative local coordinates (dx, dy), canonical patch hashing, and weighted
non-empty stone similarity scoring.

Coordinate convention (consistent with schemas.BoardContext):
- board_matrix[x][y]: x is column (A..O -> 0..14), y is row (1..15 -> 0..14).
- patch[ix][iy]: ix = dx + r, iy = dy + r where r = patch_size // 2,
  so patch[dx + r][dy + r] corresponds directly to board_matrix[cx + dx][cy + dy].
"""
from __future__ import annotations

import math
from typing import List, Tuple

__author__ = "Member C (D4 Memory & Blunder Critic)"

# Perspective symbols inside normalized local patches
SYM_MY = "M"
SYM_OPP = "O"
SYM_EMPTY = "."
SYM_BORDER = "#"

# Inverse mapping for the 8 elements of the D4 dihedral group:
#   0: identity       ( dx,  dy) -> inverse 0
#   1: rot 90 deg     (-dy,  dx) -> inverse 3
#   2: rot 180 deg    (-dx, -dy) -> inverse 2
#   3: rot 270 deg    ( dy, -dx) -> inverse 1
#   4: flip x         (-dx,  dy) -> inverse 4
#   5: flip y         ( dx, -dy) -> inverse 5
#   6: flip diag y=x  ( dy,  dx) -> inverse 6
#   7: flip anti-diag (-dy, -dx) -> inverse 7
INVERSE_TRANSFORM_ID = (0, 3, 2, 1, 4, 5, 6, 7)


def _validate_transform_id(transform_id: int) -> None:
    """Validate that transform_id is an integer in 0..7."""
    if not isinstance(transform_id, int) or transform_id < 0 or transform_id > 7:
        raise ValueError(f"transform_id must be an int in 0..7, got {transform_id!r}")


def extract_patch(
    board_matrix: List[List[int]],
    center_xy: Tuple[int, int],
    side: int,
    patch_size: int = 9,
) -> List[List[str]]:
    """Extract a perspective-normalized square patch centered at center_xy.

    提取以 center_xy 为中心、视角归一化到 side 的局部战术补丁：
    - 'M': 我方棋子 (val == side)
    - 'O': 对手棋子 (val == -side)
    - '.': 空位 (val == 0)
    - '#': 棋盘外边界

    Args:
        board_matrix: 2D board array indexed as board_matrix[x][y].
        center_xy: (cx, cy) focus coordinate on the board.
        side: Perspective player side (1 for Black, -1 for White).
        patch_size: Odd integer patch side length (default 9).

    Returns:
        patch_size x patch_size 2D list of single-character strings indexed as
        patch[dx + r][dy + r], matching board_matrix[cx + dx][cy + dy].
    """
    if patch_size <= 0 or patch_size % 2 == 0:
        raise ValueError(f"patch_size must be a positive odd integer, got {patch_size}")
    if side not in (1, -1):
        raise ValueError(f"side must be 1 or -1, got {side!r}")

    cx, cy = center_xy
    radius = patch_size // 2
    width = len(board_matrix)
    height = len(board_matrix[0]) if width > 0 else 0

    patch: List[List[str]] = []
    for ix in range(patch_size):
        dx = ix - radius
        x = cx + dx
        col: List[str] = []
        for iy in range(patch_size):
            dy = iy - radius
            y = cy + dy
            if 0 <= x < width and 0 <= y < height:
                val = board_matrix[x][y]
                if val == side:
                    col.append(SYM_MY)
                elif val == -side:
                    col.append(SYM_OPP)
                else:
                    col.append(SYM_EMPTY)
            else:
                col.append(SYM_BORDER)
        patch.append(col)
    return patch


def transform_local_coord(dx: int, dy: int, transform_id: int) -> Tuple[int, int]:
    """Apply D4 symmetry transform_id (0..7) to relative offset (dx, dy).

    将相对偏移坐标 (dx, dy) 映射到 D4 群变换后的规范局部坐标系。
    """
    _validate_transform_id(transform_id)
    if transform_id == 0:
        return (dx, dy)
    if transform_id == 1:
        return (-dy, dx)
    if transform_id == 2:
        return (-dx, -dy)
    if transform_id == 3:
        return (dy, -dx)
    if transform_id == 4:
        return (-dx, dy)
    if transform_id == 5:
        return (dx, -dy)
    if transform_id == 6:
        return (dy, dx)
    return (-dy, -dx)


def inverse_transform_local_coord(
    dx: int, dy: int, transform_id: int
) -> Tuple[int, int]:
    """Apply the exact inverse of D4 symmetry transform_id to (dx, dy).

    将规范坐标系下的局部偏移逆变换回原始棋盘局部坐标系，严格满足：
    inverse_transform_local_coord(transform_local_coord(dx, dy, t), t) == (dx, dy).
    """
    _validate_transform_id(transform_id)
    return transform_local_coord(dx, dy, INVERSE_TRANSFORM_ID[transform_id])


def apply_transform_patch(
    patch: List[List[str]], transform_id: int
) -> List[List[str]]:
    """Apply D4 symmetry transform_id (0..7) to a square patch.

    对局部补丁执行 D4 变换，保证对于任意合法偏移 (dx, dy)：
    transformed[dx' + r][dy' + r] == patch[dx + r][dy + r],
    其中 (dx', dy') = transform_local_coord(dx, dy, transform_id)。
    """
    _validate_transform_id(transform_id)
    size = len(patch)
    if size == 0 or size % 2 == 0:
        raise ValueError(f"patch must be non-empty odd square, got size={size}")
    radius = size // 2

    out: List[List[str]] = [[""] * size for _ in range(size)]
    for ix_dst in range(size):
        dx_dst = ix_dst - radius
        for iy_dst in range(size):
            dy_dst = iy_dst - radius
            dx_src, dy_src = inverse_transform_local_coord(
                dx_dst, dy_dst, transform_id
            )
            out[ix_dst][iy_dst] = patch[dx_src + radius][dy_src + radius]
    return out


def flatten_patch(patch: List[List[str]]) -> str:
    """Flatten a 2D patch into a deterministic row-major string key."""
    return "".join("".join(col) for col in patch)


def canonicalize_patch(patch: List[List[str]]) -> Tuple[str, int]:
    """Compute the lexicographically minimal D4 canonical key and transform_id.

    遍历 D4 群全部 8 个对称变换，选取字典序最小的展平字符串作为规范键 canonical_key，
    并返回产生该规范键的 transform_id（若存在对称平局则取最小 transform_id）。

    Returns:
        (canonical_key, best_transform_id)
    """
    best_key: str = ""
    best_t: int = 0
    for t in range(8):
        transformed = apply_transform_patch(patch, t)
        key = flatten_patch(transformed)
        if t == 0 or key < best_key:
            best_key = key
            best_t = t
    return best_key, best_t


def patch_similarity(key_a: str, key_b: str) -> float:
    """Compute center-weighted stone-overlap similarity between two flattened patches.

    计算两个展平补丁键的加权相似度：
    1. 忽略双方均为空位 '.' 的格子，避免大量空位人为虚高相似度；
    2. 对非空棋子 ('M', 'O') 计算带中心距离衰减权重的类型化 Jaccard 相似度，
       同位置异色棋子按两次失配计入分母以施加更强惩罚；
    3. 对棋盘边界 '#' 赋予较小权重 (0.25x)，保留边角战术几何特征。

    Returns:
        Similarity score in [0.0, 1.0].
    """
    n = len(key_a)
    if n == 0 or n != len(key_b):
        return 0.0
    if key_a == key_b:
        return 1.0

    size = int(round(math.sqrt(n)))
    if size * size != n:
        return 0.0
    radius = size // 2

    stone_num = 0.0
    stone_denom = 0.0
    border_num = 0.0
    border_denom = 0.0

    for ix in range(size):
        dx = abs(ix - radius)
        base_idx = ix * size
        for iy in range(size):
            dy = abs(iy - radius)
            idx = base_idx + iy
            a = key_a[idx]
            b = key_b[idx]
            if a == SYM_EMPTY and b == SYM_EMPTY:
                continue

            weight = 1.0 / (1.0 + 0.35 * (dx + dy))
            a_is_stone = a == SYM_MY or a == SYM_OPP
            b_is_stone = b == SYM_MY or b == SYM_OPP

            if a_is_stone or b_is_stone:
                if a == b:
                    stone_num += weight
                    stone_denom += weight
                elif a_is_stone and b_is_stone:
                    # Opposite-color stone at the exact same offset:
                    # typed-set Jaccard counts both distinct typed elements.
                    stone_denom += 2.0 * weight
                else:
                    stone_denom += weight
            else:
                # At least one cell is a board boundary '#' and neither is a stone.
                bw = 0.25 * weight
                border_denom += bw
                if a == b:
                    border_num += bw

    if stone_denom == 0.0:
        if border_denom == 0.0:
            return 1.0
        return border_num / border_denom

    return (stone_num + border_num) / (stone_denom + border_denom)


def best_d4_patch_similarity(
    patch: List[List[str]], target_canonical_key: str
) -> Tuple[float, int]:
    """Find the D4 transform of patch maximizing patch_similarity with target key.

    在存在少量远端噪声棋子时，局部补丁的字典序最小变换可能发生切换；
    遍历全部 8 个变换寻找与目标规范键的最优对齐可保证近似检索的鲁棒性。

    Returns:
        (best_similarity, best_transform_id)
    """
    best_sim = -1.0
    best_t = 0
    for t in range(8):
        flat = flatten_patch(apply_transform_patch(patch, t))
        if flat == target_canonical_key:
            return 1.0, t
        sim = patch_similarity(flat, target_canonical_key)
        if sim > best_sim:
            best_sim = sim
            best_t = t
    return max(0.0, best_sim), best_t


def render_patch_ascii(patch: List[List[str]]) -> str:
    """Render a patch into a compact human-readable ASCII grid (top row = +dy)."""
    size = len(patch)
    lines: List[str] = []
    for iy in range(size - 1, -1, -1):
        row_chars = [patch[ix][iy] for ix in range(size)]
        lines.append(" ".join(row_chars))
    return "\n".join(lines)
