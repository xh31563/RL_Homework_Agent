"""Dual-scale candidate-centered residual memory store for AGE-Gomoku.

Design goals (opt-in, zero impact on legacy memory stores):
1. Tier 1 (Opening / Early-Midgame Exact D4 Board Hash, plies <= 18):
   Exact perspective-normalized D4-canonical board lookup mapping teacher-verified
   strong continuations directly onto the current board without distant-stone noise.
2. Tier 2 (Candidate-Centered 5x5 + 4-Ray Star Residual Pattern):
   Evaluates every legal candidate `c` directly by centering a compact local pattern
   (5x5 neighborhood + distance-3/4 extensions along the 4 Gomoku axes through `c`)
   on `c` itself — eliminating `last_move` offset misalignment and 9x9 background clutter.
3. Offline Utility Curation & Current-Board Simulation Gate:
   Every stored entry carries dev-verified helpful/harmful utility counts. At test time,
   only high-utility matches are proposed into preserved slots 4-5, and any supplemented
   candidate failing current multi-ply simulation safety or competitiveness is silently
   dropped so prompt injection stays concise and never triggers defensive prose anchoring.
"""
from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from src.common.board_utils import label, xy
from src.common.schemas import BoardContext, MemoryHint
from src.memory.symmetry_d4 import (
    SYM_BORDER,
    SYM_EMPTY,
    SYM_MY,
    SYM_OPP,
    inverse_transform_local_coord,
    transform_local_coord,
)

# Relative offsets for candidate-centered pattern:
# - 24 cells in 5x5 box around candidate (dx, dy) in [-2..2]^2 \ {(0, 0)}
# - 16 cells at distance 3 and 4 along the 4 Gomoku axes (H, V, D1, D2)
# Total: 40 tactical cells directly interacting with candidate cell `c`.
_CORE_5X5_OFFSETS: Tuple[Tuple[int, int], ...] = tuple(
    (dx, dy)
    for dx in range(-2, 3)
    for dy in range(-2, 3)
    if not (dx == 0 and dy == 0)
)
_RAY_EXT_OFFSETS: Tuple[Tuple[int, int], ...] = (
    # Horizontal
    (-4, 0), (-3, 0), (3, 0), (4, 0),
    # Vertical
    (0, -4), (0, -3), (0, 3), (0, 4),
    # Main diagonal
    (-4, -4), (-3, -3), (3, 3), (4, 4),
    # Anti-diagonal
    (-4, 4), (-3, 3), (3, -3), (4, -4),
)
CANDIDATE_STAR_OFFSETS: Tuple[Tuple[int, int], ...] = _CORE_5X5_OFFSETS + _RAY_EXT_OFFSETS
_OFFSET_WEIGHTS: Tuple[float, ...] = tuple(
    (1.0 / (1.0 + 0.30 * (abs(dx) + abs(dy)))) if (abs(dx) <= 2 and abs(dy) <= 2)
    else (0.65 / (1.0 + 0.20 * max(abs(dx), abs(dy))))
    for dx, dy in CANDIDATE_STAR_OFFSETS
)

# Precompute D4 permutation index tables over CANDIDATE_STAR_OFFSETS for fast matching
_OFFSET_TO_IDX: Dict[Tuple[int, int], int] = {
    off: idx for idx, off in enumerate(CANDIDATE_STAR_OFFSETS)
}
_STAR_D4_PERMS: Tuple[Tuple[int, ...], ...] = tuple(
    tuple(
        _OFFSET_TO_IDX[inverse_transform_local_coord(dx, dy, t)]
        for dx, dy in CANDIDATE_STAR_OFFSETS
    )
    for t in range(8)
)

# 4 Gomoku axes and symmetric distance weights for Axis-Invariant 4-Ray Signature (Tier 2b)
_FOUR_AXES: Tuple[Tuple[int, int], ...] = ((1, 0), (0, 1), (1, 1), (1, -1))
_RAY_STEPS: Tuple[int, ...] = (-4, -3, -2, -1, 1, 2, 3, 4)
_RAY_WEIGHTS: Tuple[float, ...] = tuple(1.0 / (1.0 + 0.35 * abs(k)) for k in _RAY_STEPS)
_PERM4: Tuple[Tuple[int, int, int, int], ...] = tuple(itertools.permutations(range(4)))


def _cell_symbol(board_matrix: Sequence[Sequence[int]], x: int, y: int, side: int, board_size: int) -> str:
    if not (0 <= x < board_size and 0 <= y < board_size):
        return SYM_BORDER
    val = board_matrix[x][y]
    if val == 0:
        return SYM_EMPTY
    return SYM_MY if val == side else SYM_OPP


def canonical_board_hash(
    board_matrix: Sequence[Sequence[int]],
    side: int,
    board_size: int = 15,
) -> Tuple[str, int]:
    """Compute D4-canonical perspective-normalized hash of the full board around center."""
    center = board_size // 2
    stones: List[Tuple[int, int, str]] = []
    for x in range(board_size):
        col = board_matrix[x]
        for y in range(board_size):
            v = col[y]
            if v != 0:
                stones.append((x - center, y - center, SYM_MY if v == side else SYM_OPP))

    best_repr: Optional[str] = None
    best_t = 0
    for t in range(8):
        transformed = []
        for dx, dy, role in stones:
            tx, ty = transform_local_coord(dx, dy, t)
            transformed.append((tx, ty, role))
        transformed.sort()
        rep = ";".join(f"{tx},{ty},{role}" for tx, ty, role in transformed)
        if best_repr is None or rep < best_repr:
            best_repr = rep
            best_t = t
    digest = hashlib.sha256((best_repr or "").encode("utf-8")).hexdigest()[:24]
    return digest, best_t


def map_board_move_to_canonical(
    move_xy: Tuple[int, int],
    transform_id: int,
    board_size: int = 15,
) -> Tuple[int, int]:
    center = board_size // 2
    return transform_local_coord(move_xy[0] - center, move_xy[1] - center, transform_id)


def map_canonical_move_to_board(
    canon_offset: Tuple[int, int],
    transform_id: int,
    board_size: int = 15,
) -> Optional[Tuple[int, int]]:
    center = board_size // 2
    dx, dy = inverse_transform_local_coord(canon_offset[0], canon_offset[1], transform_id)
    gx, gy = center + dx, center + dy
    if 0 <= gx < board_size and 0 <= gy < board_size:
        return (gx, gy)
    return None


def extract_candidate_star(
    board_matrix: Sequence[Sequence[int]],
    cand_xy: Tuple[int, int],
    side: int,
    board_size: int = 15,
) -> str:
    """Extract 40-char perspective-normalized 5x5 + 4-ray star centered on `cand_xy`."""
    cx, cy = cand_xy
    return "".join(
        _cell_symbol(board_matrix, cx + dx, cy + dy, side, board_size)
        for dx, dy in CANDIDATE_STAR_OFFSETS
    )


def canonicalize_candidate_star(star_key: str) -> Tuple[str, int]:
    """Return lexicographically minimal D4-canonical star string and transform id."""
    best_key = ""
    best_t = 0
    for t in range(8):
        perm = _STAR_D4_PERMS[t]
        transformed = "".join(star_key[idx] for idx in perm)
        if t == 0 or transformed < best_key:
            best_key = transformed
            best_t = t
    return best_key, best_t


def star_similarity(query_star: str, stored_star: str) -> float:
    """Weighted typed-Jaccard similarity over 40-cell candidate star (supports '*' wildcards)."""
    if len(query_star) != len(stored_star) or not query_star:
        return 0.0
    if query_star == stored_star:
        return 1.0

    stone_num = 0.0
    stone_denom = 0.0
    border_num = 0.0
    border_denom = 0.0
    for idx, (q, s) in enumerate(zip(query_star, stored_star)):
        if s == "*":
            continue
        if q == SYM_EMPTY and s == SYM_EMPTY:
            continue
        w = _OFFSET_WEIGHTS[idx]
        q_stone = q in (SYM_MY, SYM_OPP)
        s_stone = s in (SYM_MY, SYM_OPP)
        if q_stone or s_stone:
            if q == s:
                stone_num += w
                stone_denom += w
            elif q_stone and s_stone:
                stone_denom += 2.0 * w
            else:
                stone_denom += w
        else:
            bw = 0.25 * w
            border_denom += bw
            if q == s:
                border_num += bw

    if stone_denom == 0.0:
        return 1.0 if border_denom == 0.0 else (border_num / border_denom)
    return (stone_num + border_num) / (stone_denom + border_denom)


def best_d4_star_similarity(query_views: Sequence[str], stored_canon_star: str) -> float:
    """Maximum similarity over precomputed 8 D4 views of a candidate star."""
    best = 0.0
    for qv in query_views:
        if qv == stored_canon_star:
            return 1.0
        sim = star_similarity(qv, stored_canon_star)
        if sim > best:
            best = sim
    return best


def extract_candidate_rays(
    board_matrix: Sequence[Sequence[int]],
    cand_xy: Tuple[int, int],
    side: int,
    board_size: int = 15,
) -> Tuple[str, str, str, str]:
    """Extract the 4 axial 8-cell 1D rays (-4..-1, +1..+4) passing through `cand_xy`."""
    cx, cy = cand_xy
    rays: List[str] = []
    for dx, dy in _FOUR_AXES:
        rays.append("".join(
            _cell_symbol(board_matrix, cx + k * dx, cy + k * dy, side, board_size)
            for k in _RAY_STEPS
        ))
    return (rays[0], rays[1], rays[2], rays[3])


def canonicalize_candidate_rays(rays: Sequence[str]) -> str:
    """Canonicalize 4 axial rays under 1D reversal and axis permutation (384 symmetries)."""
    canon = sorted(min(r, r[::-1]) for r in rays)
    return "|".join(canon)


def _ray_pair_nd(q_ray: str, s_ray: str) -> Tuple[float, float]:
    """Compute (num, denom) for one 8-cell ray pair, choosing the better 1D orientation."""
    if q_ray == s_ray or q_ray == s_ray[::-1]:
        # Exact match along this ray
        tot = 0.0
        for idx, ch in enumerate(q_ray):
            if ch in (SYM_MY, SYM_OPP):
                tot += _RAY_WEIGHTS[idx]
            elif ch == SYM_BORDER:
                tot += 0.25 * _RAY_WEIGHTS[idx]
        return tot, tot

    best_num, best_den, best_ratio = 0.0, 0.0, -1.0
    for s_orient in (s_ray, s_ray[::-1]):
        num = 0.0
        den = 0.0
        for idx, (q, s) in enumerate(zip(q_ray, s_orient)):
            if s == "*":
                continue
            if q == SYM_EMPTY and s == SYM_EMPTY:
                continue
            w = _RAY_WEIGHTS[idx]
            q_st = q in (SYM_MY, SYM_OPP)
            s_st = s in (SYM_MY, SYM_OPP)
            if q_st or s_st:
                if q == s:
                    num += w
                    den += w
                elif q_st and s_st:
                    den += 2.0 * w
                else:
                    den += w
            else:
                bw = 0.25 * w
                den += bw
                if q == s:
                    num += bw
        ratio = (num / den) if den > 0.0 else 1.0
        if ratio > best_ratio + 1e-12 or (abs(ratio - best_ratio) <= 1e-12 and num > best_num):
            best_ratio = ratio
            best_num = num
            best_den = den
    return best_num, best_den


def ray_signature_similarity(q_rays: Sequence[str], s_rays: Sequence[str]) -> float:
    """Global weighted typed-Jaccard similarity over 4 axial rays under all 24 axis permutations."""
    pair_num = [[0.0] * 4 for _ in range(4)]
    pair_den = [[0.0] * 4 for _ in range(4)]
    for i in range(4):
        qi = q_rays[i]
        for j in range(4):
            n, d = _ray_pair_nd(qi, s_rays[j])
            pair_num[i][j] = n
            pair_den[i][j] = d

    best = 0.0
    for p0, p1, p2, p3 in _PERM4:
        num = pair_num[0][p0] + pair_num[1][p1] + pair_num[2][p2] + pair_num[3][p3]
        den = pair_den[0][p0] + pair_den[1][p1] + pair_den[2][p2] + pair_den[3][p3]
        sim = 1.0 if den == 0.0 else (num / den)
        if sim > best:
            best = sim
    return best


class ResidualMemoryStore:
    """Dual-scale coordinate-producing residual memory with utility filtering & sim validation."""

    def __init__(
        self,
        path: Optional[str | Path] = None,
        *,
        opening_entries: Optional[Sequence[Mapping[str, Any]]] = None,
        good_patterns: Optional[Sequence[Mapping[str, Any]]] = None,
        trap_patterns: Optional[Sequence[Mapping[str, Any]]] = None,
        ray_good_patterns: Optional[Sequence[Mapping[str, Any]]] = None,
        ray_trap_patterns: Optional[Sequence[Mapping[str, Any]]] = None,
        min_pattern_sim: Optional[float] = None,
        min_trap_sim: Optional[float] = None,
        min_ray_sim: Optional[float] = None,
        min_ray_trap_sim: Optional[float] = None,
        min_utility: float = 0.0,
        max_suggestions: int = 2,
    ) -> None:
        self.source_path = str(path) if path is not None else None
        self.min_utility = float(min_utility)
        self.max_suggestions = max(1, int(max_suggestions))

        self.opening_index: Dict[str, Dict[str, Any]] = {}
        self.good_patterns: List[Dict[str, Any]] = []
        self.trap_patterns: List[Dict[str, Any]] = []
        self.ray_good_patterns: List[Dict[str, Any]] = []
        self.ray_trap_patterns: List[Dict[str, Any]] = []
        self.metadata: Dict[str, Any] = {}
        self.last_diagnostics: Dict[str, Any] = {}

        if path is not None:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            self.metadata = dict(raw.get("metadata") or {})
            opening_entries = raw.get("opening_entries", [])
            good_patterns = raw.get("good_patterns", [])
            trap_patterns = raw.get("trap_patterns", [])
            ray_good_patterns = raw.get("ray_good_patterns", [])
            ray_trap_patterns = raw.get("ray_trap_patterns", [])

        self.min_pattern_sim = float(
            min_pattern_sim if min_pattern_sim is not None
            else self.metadata.get("selected_min_pattern_sim", 0.72)
        )
        self.min_trap_sim = float(
            min_trap_sim if min_trap_sim is not None
            else self.metadata.get("selected_min_trap_sim", 0.78)
        )
        self.min_ray_sim = float(
            min_ray_sim if min_ray_sim is not None
            else self.metadata.get("selected_min_ray_sim", 0.76)
        )
        self.min_ray_trap_sim = float(
            min_ray_trap_sim if min_ray_trap_sim is not None
            else self.metadata.get("selected_min_ray_trap_sim", 0.80)
        )

        for entry in (opening_entries or []):
            row = dict(entry)
            if float(row.get("utility", 1.0)) >= self.min_utility:
                self.opening_index[str(row["board_hash"])] = row
        for pat in (good_patterns or []):
            row = dict(pat)
            if float(row.get("utility", 1.0)) >= self.min_utility:
                self.good_patterns.append(row)
        for pat in (trap_patterns or []):
            row = dict(pat)
            if float(row.get("utility", 1.0)) >= self.min_utility:
                self.trap_patterns.append(row)
        for pat in (ray_good_patterns or []):
            row = dict(pat)
            if float(row.get("utility", 1.0)) >= self.min_utility:
                rparts = tuple(str(row["ray_key"]).split("|"))
                row["_rays"] = rparts
                row["_stones"] = sum(ch in (SYM_MY, SYM_OPP) for r in rparts for ch in r)
                self.ray_good_patterns.append(row)
        for pat in (ray_trap_patterns or []):
            row = dict(pat)
            if float(row.get("utility", 1.0)) >= self.min_utility:
                rparts = tuple(str(row["ray_key"]).split("|"))
                row["_rays"] = rparts
                row["_stones"] = sum(ch in (SYM_MY, SYM_OPP) for r in rparts for ch in r)
                self.ray_trap_patterns.append(row)

        # Fast exact-key indexes for Tier-2 exact matches
        self._good_exact: Dict[str, List[Dict[str, Any]]] = {}
        for pat in self.good_patterns:
            self._good_exact.setdefault(str(pat["star_key"]), []).append(pat)
        self._trap_exact: Dict[str, List[Dict[str, Any]]] = {}
        for pat in self.trap_patterns:
            self._trap_exact.setdefault(str(pat["star_key"]), []).append(pat)
        self._ray_good_exact: Dict[str, List[Dict[str, Any]]] = {}
        for pat in self.ray_good_patterns:
            self._ray_good_exact.setdefault(str(pat["ray_key"]), []).append(pat)
        self._ray_trap_exact: Dict[str, List[Dict[str, Any]]] = {}
        for pat in self.ray_trap_patterns:
            self._ray_trap_exact.setdefault(str(pat["ray_key"]), []).append(pat)

    def __len__(self) -> int:
        return (
            len(self.opening_index)
            + len(self.good_patterns)
            + len(self.trap_patterns)
            + len(self.ray_good_patterns)
            + len(self.ray_trap_patterns)
        )

    def retrieve_verified(self, ctx: BoardContext) -> MemoryHint:
        """Retrieve coordinate-grounded opening moves, residual rescues, and trap cautions."""
        board_size = ctx.board_size
        allowed_set = set(ctx.candidates or [])
        if not allowed_set:
            self.last_diagnostics = {"retrieval_kind": "none", "reason": "no_candidates"}
            return MemoryHint()

        matched_ids: List[str] = []
        suggested_moves: List[str] = []
        plans: List[Dict[str, Any]] = []
        warnings: List[str] = []
        trap_hits: List[Dict[str, Any]] = []
        opening_hit_info: Optional[Dict[str, Any]] = None

        # --- Tier 1: Exact D4 board hash for opening / early-midgame (plies <= 18) ---
        ply_count = len(ctx.moves) if ctx.moves else sum(
            1 for col in ctx.board_matrix for v in col if v != 0
        )
        if self.opening_index and ply_count <= 18:
            bhash, canon_t = canonical_board_hash(ctx.board_matrix, ctx.side, board_size)
            entry = self.opening_index.get(bhash)
            if entry is not None:
                # Try all stabilizer transforms that produce the same board hash in case of symmetry
                mapped_moves: List[str] = []
                for canon_off in entry.get("best_moves_canon", []):
                    xy_pt = map_canonical_move_to_board((int(canon_off[0]), int(canon_off[1])), canon_t, board_size)
                    if xy_pt is not None:
                        mv = label(xy_pt)
                        if mv in allowed_set and mv not in mapped_moves:
                            mapped_moves.append(mv)
                if mapped_moves:
                    eid = str(entry["entry_id"])
                    matched_ids.append(eid)
                    opening_hit_info = {
                        "entry_id": eid,
                        "tier": "opening_exact_d4",
                        "ply": ply_count,
                        "opening_family": entry.get("opening_family"),
                        "mapped_moves": list(mapped_moves[:self.max_suggestions]),
                        "source_game_count": int(entry.get("source_game_count", 1)),
                        "teacher_margin": entry.get("teacher_margin"),
                    }
                    for mv in mapped_moves[:self.max_suggestions]:
                        if mv not in suggested_moves:
                            suggested_moves.append(mv)
                            plans.append({
                                "plan_id": eid,
                                "tier": "opening_exact_d4",
                                "move": mv,
                                "similarity": 1.0,
                                "utility": float(entry.get("utility", 1.0)),
                                "opening_family": entry.get("opening_family"),
                                "note": "Exact D4 opening continuation verified by offline teacher.",
                            })
                            warnings.append(f"OPENING CONSIDER {mv} (exact D4 match)")

        # --- Tier 2: Candidate-centered 5x5 + 4-ray star (2a) & 4-ray axis-invariant (2b) ---
        # Restrict approximate midgame pattern matching to top-10 tactically active focus candidates
        # (prevents distant dead-sector shapes from overriding active threats elsewhere on the board).
        tier2_pool = (
            list(ctx.focus_candidates[:10])
            if ctx.focus_candidates
            else list(ctx.candidates[:10])
        )
        cand_views: Dict[str, Tuple[str, Tuple[str, ...]]] = {}
        cand_rays: Dict[str, Tuple[str, Tuple[str, str, str, str], int]] = {}
        need_star = bool(self.good_patterns or self.trap_patterns)
        need_ray = bool(self.ray_good_patterns or self.ray_trap_patterns)
        for mv in tier2_pool:
            cxy = xy(mv)
            if need_star:
                raw_star = extract_candidate_star(ctx.board_matrix, cxy, ctx.side, board_size)
                views = tuple("".join(raw_star[idx] for idx in perm) for perm in _STAR_D4_PERMS)
                cand_views[mv] = (min(views), views)
            if need_ray:
                rays = extract_candidate_rays(ctx.board_matrix, cxy, ctx.side, board_size)
                rkey = canonicalize_candidate_rays(rays)
                rstones = sum(ch in (SYM_MY, SYM_OPP) for r in rays for ch in r)
                cand_rays[mv] = (rkey, rays, rstones)

        # 2a. D4 40-cell star good residual patterns (highest 2D geometric precision)
        good_scored: List[Tuple[float, float, str, Dict[str, Any], str]] = []
        if len(suggested_moves) < self.max_suggestions and self.good_patterns:
            for mv, (canon_star, views) in cand_views.items():
                if mv in suggested_moves:
                    continue
                best_sim = 0.0
                best_pat: Optional[Dict[str, Any]] = None
                exact_list = self._good_exact.get(canon_star)
                if exact_list:
                    best_sim = 1.0
                    best_pat = max(exact_list, key=lambda p: (float(p.get("utility", 0.0)), int(p.get("support", 1))))
                else:
                    for pat in self.good_patterns:
                        sim = best_d4_star_similarity(views, str(pat["star_key"]))
                        if sim >= self.min_pattern_sim:
                            util = float(pat.get("utility", 0.0))
                            if sim > best_sim + 1e-9 or (
                                abs(sim - best_sim) <= 1e-9
                                and best_pat is not None
                                and util > float(best_pat.get("utility", 0.0))
                            ):
                                best_sim = sim
                                best_pat = pat
                if best_pat is not None:
                    util = float(best_pat.get("utility", 0.0))
                    good_scored.append((best_sim * (0.75 + 0.25 * max(0.0, util)), best_sim, mv, best_pat, "residual_star_pattern"))

        # 2b. Axis-invariant 4-ray good residual patterns (384-symmetry direct line-threat generalization)
        if len(suggested_moves) < self.max_suggestions and self.ray_good_patterns:
            already_star_mvs = {row[2] for row in good_scored}
            for mv, (rkey, rays, rstones) in cand_rays.items():
                if mv in suggested_moves or mv in already_star_mvs or rstones < 3:
                    continue
                best_sim = 0.0
                best_pat: Optional[Dict[str, Any]] = None
                exact_list = self._ray_good_exact.get(rkey)
                if exact_list:
                    best_sim = 1.0
                    best_pat = max(exact_list, key=lambda p: (float(p.get("utility", 0.0)), int(p.get("support", 1))))
                else:
                    for pat in self.ray_good_patterns:
                        ps = pat["_stones"]
                        if min(rstones, ps) < 0.62 * max(rstones, ps, 1):
                            continue
                        sim = ray_signature_similarity(rays, pat["_rays"])
                        if sim >= self.min_ray_sim:
                            util = float(pat.get("utility", 0.0))
                            if sim > best_sim + 1e-9 or (
                                abs(sim - best_sim) <= 1e-9
                                and best_pat is not None
                                and util > float(best_pat.get("utility", 0.0))
                            ):
                                best_sim = sim
                                best_pat = pat
                if best_pat is not None:
                    util = float(best_pat.get("utility", 0.0))
                    # Slightly prefer exact 2D star over 4-ray at equal similarity
                    good_scored.append((best_sim * (0.70 + 0.25 * max(0.0, util)), best_sim, mv, best_pat, "residual_4ray_pattern"))

        good_scored.sort(key=lambda r: (-r[0], -r[1], r[2]))
        for _, sim, mv, pat, tier_name in good_scored:
            if len(suggested_moves) >= self.max_suggestions:
                break
            if mv in suggested_moves:
                continue
            pid = str(pat["pattern_id"])
            matched_ids.append(pid)
            suggested_moves.append(mv)
            plans.append({
                "plan_id": pid,
                "tier": tier_name,
                "move": mv,
                "similarity": round(sim, 4),
                "utility": round(float(pat.get("utility", 0.0)), 4),
                "support": int(pat.get("support", 1)),
                "helpful": int(pat.get("helpful", 0)),
                "harmful": int(pat.get("harmful", 0)),
                "note": "Candidate-centered residual pattern where shallow heuristic previously missed a strong move.",
            })
            warnings.append(f"RESIDUAL CONSIDER {mv} (sim={sim:.2f})")

        # 2c. Residual trap-move patterns (checked against top focus candidates only)
        if self.trap_patterns or self.ray_trap_patterns:
            focus_check = list(ctx.focus_candidates[:6]) if ctx.focus_candidates else list(ctx.candidates[:6])
            for mv in focus_check:
                best_sim = 0.0
                best_pat: Optional[Dict[str, Any]] = None
                if mv in cand_views and self.trap_patterns:
                    canon_star, views = cand_views[mv]
                    exact_list = self._trap_exact.get(canon_star)
                    if exact_list:
                        best_sim = 1.0
                        best_pat = max(exact_list, key=lambda p: float(p.get("utility", 0.0)))
                    else:
                        for pat in self.trap_patterns:
                            sim = best_d4_star_similarity(views, str(pat["star_key"]))
                            if sim >= self.min_trap_sim and sim > best_sim:
                                best_sim = sim
                                best_pat = pat
                if best_pat is None and mv in cand_rays and self.ray_trap_patterns:
                    rkey, rays, rstones = cand_rays[mv]
                    if rstones >= 3:
                        exact_list = self._ray_trap_exact.get(rkey)
                        if exact_list:
                            best_sim = 1.0
                            best_pat = max(exact_list, key=lambda p: float(p.get("utility", 0.0)))
                        else:
                            for pat in self.ray_trap_patterns:
                                ps = pat["_stones"]
                                if min(rstones, ps) < 0.65 * max(rstones, ps, 1):
                                    continue
                                sim = ray_signature_similarity(rays, pat["_rays"])
                                if sim >= self.min_ray_trap_sim and sim > best_sim:
                                    best_sim = sim
                                    best_pat = pat
                if best_pat is not None:
                    trap_hits.append({
                        "pattern_id": str(best_pat["pattern_id"]),
                        "move": mv,
                        "similarity": round(best_sim, 4),
                        "utility": round(float(best_pat.get("utility", 0.0)), 4),
                        "avg_regret": best_pat.get("avg_regret"),
                    })

        top_tier = plans[0]["tier"] if plans else None
        kind = (
            "opening_exact_d4"
            if opening_hit_info is not None
            else (top_tier if top_tier is not None else ("trap_caution" if trap_hits else "none"))
        )
        self.last_diagnostics = {
            "retrieval_kind": kind,
            "ply": ply_count,
            "opening_hit": opening_hit_info,
            "candidate_matches": len(plans),
            "suggested_moves": list(suggested_moves),
            "trap_hits": list(trap_hits),
        }

        if not suggested_moves and not trap_hits:
            return MemoryHint()

        # Store trap_hits inside plans list tagged with role='trap_caution' so validate_with_simulation sees them
        all_plans = list(plans) + [{**th, "role": "trap_caution"} for th in trap_hits]
        return MemoryHint(
            matched_case_ids=list(dict.fromkeys(matched_ids + [th["pattern_id"] for th in trap_hits])),
            mapped_warnings=warnings,
            prompt_text="",  # populated only after current-board simulation validation
            suggested_moves=list(suggested_moves),
            plans=all_plans,
        )

    def validate_with_simulation(
        self,
        hint: MemoryHint,
        sim_table: Dict[str, Dict[str, Any]],
    ) -> MemoryHint:
        """Filter supplemented moves and trap warnings using the current multi-ply simulation table."""
        if not hint or not hint.matched_case_ids:
            return MemoryHint()

        def _sim_score(mv: str) -> Optional[float]:
            row = sim_table.get(mv)
            if not isinstance(row, dict):
                return None
            ext = row.get("extended_continuation") or {}
            if isinstance(ext.get("value"), (int, float)):
                return float(ext["value"])
            if isinstance(row.get("score_delta"), (int, float)):
                return float(row["score_delta"])
            return None

        def _is_tactically_safe(mv: str) -> bool:
            row = sim_table.get(mv)
            if not isinstance(row, dict) or not row.get("legal", False):
                return False
            if row.get("opp_immediate_wins"):
                return False
            if row.get("immediate_win"):
                return True
            branches = row.get("reply_branches") or []
            if any(b.get("opponent_wins") or b.get("opponent_unstoppable") for b in branches):
                return False
            ext = row.get("extended_continuation") or {}
            if isinstance(ext.get("value"), (int, float)) and float(ext["value"]) <= -80000:
                return False
            return True

        # Compute best baseline simulation value (excluding memory-only plans)
        pos_plans = [p for p in (hint.plans or []) if p.get("role") != "trap_caution"]
        trap_plans = [p for p in (hint.plans or []) if p.get("role") == "trap_caution"]
        pos_move_set = {p["move"] for p in pos_plans}
        baseline_scores = [
            sc for mv in sim_table
            if mv not in pos_move_set
            for sc in [_sim_score(mv)]
            if sc is not None and _is_tactically_safe(mv)
        ]
        best_base = max(baseline_scores) if baseline_scores else None

        accepted_plans: List[Dict[str, Any]] = []
        rejected_plans: List[Dict[str, Any]] = []
        for p in pos_plans:
            mv = p["move"]
            if not _is_tactically_safe(mv):
                rejected_plans.append({"move": mv, "plan_id": p["plan_id"], "reason": "unsafe_in_current_sim"})
                continue
            sc = _sim_score(mv)
            # For midgame approximate patterns (not exact opening D4 hits), require competitive sim value
            if (
                p.get("tier") != "opening_exact_d4"
                and best_base is not None
                and sc is not None
                and sc < best_base - 4000.0
            ):
                rejected_plans.append({
                    "move": mv,
                    "plan_id": p["plan_id"],
                    "reason": "uncompetitive_in_current_sim",
                    "move_sim": sc,
                    "best_baseline_sim": best_base,
                })
                continue
            accepted_plans.append({**p, "current_sim_value": sc})

        # Keep trap cautions ONLY for moves that actually remain in sim_table AND look vulnerable/suboptimal
        active_traps: List[Dict[str, Any]] = []
        for tp in trap_plans:
            mv = tp["move"]
            if mv not in sim_table:
                continue
            sc = _sim_score(mv)
            if not _is_tactically_safe(mv) or (best_base is not None and sc is not None and sc < best_base):
                active_traps.append({**tp, "current_sim_value": sc})

        self.last_diagnostics.update({
            "validated_positive": accepted_plans,
            "rejected_positive": rejected_plans,
            "active_traps": active_traps,
        })

        if not accepted_plans and not active_traps:
            return MemoryHint()

        lines: List[str] = [
            "Residual tactical memory (compact, verified against current simulation; judge strictly by current tactical & simulation evidence):"
        ]
        accepted_ids: List[str] = []
        accepted_moves: List[str] = []
        accepted_warnings: List[str] = []

        for p in accepted_plans:
            mv = p["move"]
            accepted_ids.append(str(p["plan_id"]))
            accepted_moves.append(mv)
            tier_label = "exact opening match" if p.get("tier") == "opening_exact_d4" else f"residual pattern sim={p['similarity']:.2f}"
            sc_str = f", current_sim={p['current_sim_value']:.0f}" if p.get("current_sim_value") is not None else ""
            lines.append(f"- CANDIDATE {mv} ({tier_label}{sc_str}): historical strong move where shallow heuristics often under-rank; compare fairly against baseline candidates.")
            accepted_warnings.append(f"RESIDUAL CONSIDER {mv}")

        for tp in active_traps:
            mv = tp["move"]
            accepted_ids.append(str(tp["pattern_id"]))
            lines.append(f"- TRAP CAUTION on {mv} (sim={tp['similarity']:.2f}): similar local pattern previously caused high regret; verify its worst opponent reply before selecting.")
            accepted_warnings.append(f"RESIDUAL CAUTION {mv}")

        return MemoryHint(
            matched_case_ids=list(dict.fromkeys(accepted_ids)),
            mapped_warnings=accepted_warnings,
            prompt_text="\n".join(lines),
            suggested_moves=accepted_moves,
            plans=accepted_plans,
        )
