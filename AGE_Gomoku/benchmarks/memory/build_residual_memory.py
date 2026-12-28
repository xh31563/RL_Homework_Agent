"""Offline residual memory distiller, dev-set utility curator, and Phase-1 coverage gate.

Strictly enforces zero leakage:
- Excludes all test source games and all D4-canonical board hashes of every test puzzle.
- Separates Train (pattern distillation), Dev (utility curation & threshold selection),
  and Test (blind offline coverage audit on `gomocup-hard24` and `gomocup-calibrated`).
- Separates same-opening-family hits from cross-opening-family hits transparently.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple
import zipfile

ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.memory.gomocup_external import Rapfi, parse_psq
from src.common.board_utils import FastBoard, xy
from src.core.continuations import extend_candidates
from src.core.forcing import prove_forcing_moves
from src.core.perception import build_board_context
from src.core.tools import simulate_candidates
from src.memory.residual_store import (
    ResidualMemoryStore,
    best_d4_star_similarity,
    canonical_board_hash,
    canonicalize_candidate_rays,
    canonicalize_candidate_star,
    extract_candidate_rays,
    extract_candidate_star,
    map_board_move_to_canonical,
    ray_signature_similarity,
    _STAR_D4_PERMS,
)
from src.memory.symmetry_d4 import SYM_MY, SYM_OPP


def _board_d4_hash_from_moves(moves: Sequence[str]) -> Tuple[str, int]:
    fb = FastBoard.from_move_labels(list(moves))
    return canonical_board_hash(fb.board, fb.now_playing, fb.size)


def _opening_family_key(moves: Sequence[str], depth: int = 5) -> str:
    prefix = list(moves[: min(len(moves), depth)])
    h, _ = _board_d4_hash_from_moves(prefix)
    return h[:12]


def _collect_test_exclusions() -> Tuple[Set[str], Set[str], Set[str]]:
    """Collect excluded game IDs, excluded full-board D4 hashes, and test opening family keys."""
    excluded_games: Set[str] = set()
    excluded_board_hashes: Set[str] = set()
    test_opening_families: Set[str] = set()

    puzzle_files = [
        ROOT / "benchmarks/puzzles/puzzles_calibrated_hard24.json",
        ROOT / "benchmarks/puzzles/puzzles_calibrated_gomocup30.json",
        ROOT / "benchmarks/puzzles/puzzles_gomocup_2026.json",
        ROOT / "benchmarks/puzzles/puzzles_v4.json",
        ROOT / "benchmarks/member_a/puzzles_taar_v2.json",
    ]
    for pf in puzzle_files:
        if not pf.is_file():
            continue
        raw = json.loads(pf.read_text(encoding="utf-8"))
        items = raw.get("puzzles", raw if isinstance(raw, list) else [])
        for item in items:
            if not isinstance(item, dict):
                continue
            src = item.get("source") or {}
            if isinstance(src, dict):
                for k in ("game_id", "archive_member"):
                    if src.get(k):
                        excluded_games.add(str(src[k]))
            moves = item.get("moves") or []
            if moves:
                h, _ = _board_d4_hash_from_moves(moves)
                excluded_board_hashes.add(h)
                test_opening_families.add(_opening_family_key(moves, depth=5))

    # Also exclude balanced Arena opening prefixes from eval_runner
    from src.unified.eval_runner import DEFAULT_BALANCED_PREFIXES
    for _, op_moves in DEFAULT_BALANCED_PREFIXES:
        h, _ = _board_d4_hash_from_moves(op_moves)
        excluded_board_hashes.add(h)
        test_opening_families.add(_opening_family_key(op_moves, depth=5))

    return excluded_games, excluded_board_hashes, test_opening_families


def _load_disjoint_gomocup_games(
    zip_path: Path,
    excluded_games: Set[str],
    excluded_board_hashes: Set[str],
    *,
    max_games: int = 900,
) -> List[Tuple[str, List[str]]]:
    """Deterministically load valid Freestyle15 games disjoint from all test benchmarks."""
    games: List[Tuple[str, List[str]]] = []
    with zipfile.ZipFile(zip_path) as zf:
        members = [
            m for m in zf.namelist()
            if m.endswith(".psq")
            and (m.startswith("Freestyle15_1/") or m.startswith("Freestyle15_2/"))
            and m not in excluded_games
        ]
        # Deterministic hash order — never cherry-picked
        members.sort(key=lambda m: hashlib.sha256(m.encode("utf-8")).hexdigest())

        for member in members:
            if len(games) >= max_games:
                break
            try:
                moves, _ = parse_psq(zf.read(member))
            except Exception:
                continue
            if len(moves) < 20 or len(moves) > 120:
                continue
            # Check full legality & no premature 5-in-a-row before last move
            fb = FastBoard()
            valid = True
            collided = False
            for idx, mv in enumerate(moves):
                pt = xy(mv)
                if not fb.is_legal(pt):
                    valid = False
                    break
                fb.play_stone(pt)
                if idx + 1 < len(moves) and fb.winner != 0:
                    valid = False
                    break
                if 5 <= idx + 1 <= 75:
                    h, _ = canonical_board_hash(fb.board, fb.now_playing)
                    if h in excluded_board_hashes:
                        collided = True
                        break
            if valid and not collided:
                games.append((member, moves))
    return games


def _is_nontrivial_midgame(fb: FastBoard, moves: Sequence[str]) -> bool:
    ctx = build_board_context(fb, radius=1)
    if ctx.threats.my_win_moves or ctx.threats.opp_win_moves:
        return False
    if prove_forcing_moves(list(moves), ctx.candidates, preparations=3):
        return False
    return len(ctx.candidates) >= 6


def _analyze_position_with_rapfi(
    rapfi: Rapfi,
    game_id: str,
    moves: Sequence[str],
    *,
    root_nodes: int = 12000,
    cand_nodes: int = 8000,
    eval_top_focus: int = 5,
) -> Optional[Dict[str, Any]]:
    """Run offline Rapfi on a training/dev midgame position to extract residual misses & traps."""
    fb = FastBoard.from_move_labels(list(moves))
    if not _is_nontrivial_midgame(fb, moves):
        return None
    ctx = build_board_context(fb, radius=1)
    allowed = set(ctx.candidates)
    focus = list(ctx.focus_candidates)
    if len(focus) < 3:
        return None

    try:
        root = rapfi.analyze(list(moves), nodes=root_nodes, multipv=3, timeout=15)
    except Exception:
        return None

    teacher_lines = [ln for ln in root.get("lines", []) if ln.get("bestline")]
    teacher_moves: List[Tuple[str, int]] = []
    for ln in teacher_lines:
        mv = ln["bestline"][0]
        if mv in allowed and all(mv != existing for existing, _ in teacher_moves):
            teacher_moves.append((mv, int(ln.get("eval", 0))))
    if not teacher_moves:
        bm = root.get("best_move")
        if bm in allowed:
            teacher_moves.append((bm, int(teacher_lines[0].get("eval", 0)) if teacher_lines else 0))
    if not teacher_moves:
        return None

    # Evaluate teacher top moves + A-Base focus[:eval_top_focus] on identical continuation budget
    eval_pool: List[str] = []
    for mv in [m for m, _ in teacher_moves] + focus[:eval_top_focus]:
        if mv in allowed and mv not in eval_pool:
            eval_pool.append(mv)

    cand_evals: Dict[str, int] = {}
    for mv in eval_pool:
        try:
            sub = rapfi.analyze([*moves, mv], nodes=cand_nodes, multipv=1, timeout=15)
            lines = sub.get("lines") or []
            if not lines:
                continue
            # Negate opponent continuation eval to current player's perspective
            cand_evals[mv] = -int(lines[0]["eval"])
        except Exception:
            continue

    if len(cand_evals) < 3:
        return None

    best_mv = max(cand_evals, key=lambda m: cand_evals[m])
    best_val = cand_evals[best_mv]
    f0 = focus[0]
    f0_val = cand_evals.get(f0)
    f0_regret = (best_val - f0_val) if f0_val is not None else None
    near_opt = [m for m, v in cand_evals.items() if best_val - v <= 100]

    return {
        "game_id": game_id,
        "ply": len(moves),
        "opening_family": _opening_family_key(moves, depth=5),
        "moves": list(moves),
        "focus_top5": focus[:5],
        "cand_evals": cand_evals,
        "best_move": best_mv,
        "best_eval": best_val,
        "near_optimal": near_opt,
        "focus0_regret": f0_regret,
        "missed_in_focus3": not bool(set(focus[:3]) & set(near_opt)),
        "missed_in_focus1": f0 not in near_opt,
    }


def _evaluate_patterns_on_positions(
    positions: Sequence[Mapping[str, Any]],
    good_patterns: Sequence[Mapping[str, Any]],
    trap_patterns: Sequence[Mapping[str, Any]],
    *,
    min_pattern_sim: float,
    min_trap_sim: float,
    ray_good_patterns: Sequence[Mapping[str, Any]] = (),
    ray_trap_patterns: Sequence[Mapping[str, Any]] = (),
    min_ray_sim: float = 0.78,
    min_ray_trap_sim: float = 0.84,
    opening_entries: Sequence[Mapping[str, Any]] = (),
    run_sim_gate: bool = False,
    baseline_proposals_map: Optional[Mapping[str, Sequence[str]]] = None,
    test_opening_families: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Evaluate offline candidate-pool rescue, precision, and trap precision on labeled positions."""
    store = ResidualMemoryStore(
        opening_entries=opening_entries,
        good_patterns=good_patterns,
        trap_patterns=trap_patterns,
        ray_good_patterns=ray_good_patterns,
        ray_trap_patterns=ray_trap_patterns,
        min_pattern_sim=min_pattern_sim,
        min_trap_sim=min_trap_sim,
        min_ray_sim=min_ray_sim,
        min_ray_trap_sim=min_ray_trap_sim,
        min_utility=-1e9,
    )

    total = len(positions)
    hit_positions = 0
    opening_hits = 0
    pattern_hits = 0
    same_family_hits = 0
    cross_family_hits = 0

    base3_near = 0
    after_mem_near = 0
    rescued_from_miss3 = 0
    rescued_ids: List[str] = []

    total_supplements = 0
    supp_near_100 = 0
    supp_blunder_200 = 0
    supp_eval_missing = 0

    total_traps = 0
    trap_true_blunder_200 = 0
    trap_false_good_100 = 0

    details: List[Dict[str, Any]] = []

    opening_fam_by_id = {str(e.get("entry_id", "")): {str(e.get("opening_family", ""))} for e in opening_entries}
    pat_fam_by_id = {
        str(p.get("pattern_id", "")): set(p.get("opening_families") or [])
        for p in (*good_patterns, *trap_patterns, *ray_good_patterns, *ray_trap_patterns)
    }

    for idx, pos in enumerate(positions):
        pid = str(pos.get("puzzle_id") or f"pos_{idx:03d}")
        moves = list(pos["moves"])
        fb = FastBoard.from_move_labels(moves)
        ctx = build_board_context(fb, radius=1)
        cand_evals = {str(k): float(v) for k, v in (pos.get("candidate_evals") or pos.get("cand_evals") or {}).items()}
        if not cand_evals:
            continue
        best_ev = max(cand_evals.values())
        near_set = {m for m, v in cand_evals.items() if best_ev - v <= 100.0}

        base3 = (
            list(baseline_proposals_map[pid])
            if baseline_proposals_map and pid in baseline_proposals_map
            else list(ctx.focus_candidates[:3])
        )
        base3_has = bool(set(base3) & near_set)
        if base3_has:
            base3_near += 1

        hint = store.retrieve_verified(ctx)
        diag = dict(store.last_diagnostics)
        raw_supp = [m for m in hint.suggested_moves if m not in set(base3)]
        active_supp = list(raw_supp)
        active_traps = [p["move"] for p in (hint.plans or []) if p.get("role") == "trap_caution"]

        if run_sim_gate and hint.matched_case_ids:
            pool = list(base3)
            for m in raw_supp:
                if m not in pool and len(pool) < 5:
                    pool.append(m)
            for m in ctx.focus_candidates:
                if m not in pool and len(pool) < 5:
                    pool.append(m)
            sim_tbl = simulate_candidates(fb, pool, depth=3, include_branches=True)
            ext = extend_candidates(fb, pool, node_budget=112, max_total_plies=12)
            for m, facts in ext.items():
                sim_tbl[m]["extended_continuation"] = facts
            checked = store.validate_with_simulation(hint, sim_tbl)
            active_supp = [m for m in checked.suggested_moves if m not in set(base3)]
            active_traps = [t["move"] for t in store.last_diagnostics.get("active_traps", [])]

        if active_supp or active_traps:
            hit_positions += 1
            if diag.get("retrieval_kind") == "opening_exact_d4":
                opening_hits += 1
            elif active_supp:
                pattern_hits += 1
            fam = _opening_family_key(moves, depth=5)
            matched_fams: Set[str] = set()
            for cid in hint.matched_case_ids:
                matched_fams |= opening_fam_by_id.get(cid, set())
                matched_fams |= pat_fam_by_id.get(cid, set())
            if fam in matched_fams:
                same_family_hits += 1
            else:
                cross_family_hits += 1

        combined = set(base3) | set(active_supp)
        after_has = bool(combined & near_set)
        if after_has:
            after_mem_near += 1
        if (not base3_has) and after_has:
            rescued_from_miss3 += 1
            rescued_ids.append(pid)

        for m in active_supp:
            total_supplements += 1
            if m not in cand_evals:
                supp_eval_missing += 1
            else:
                reg = best_ev - cand_evals[m]
                if reg <= 100.0:
                    supp_near_100 += 1
                elif reg > 200.0:
                    supp_blunder_200 += 1

        for tm in active_traps:
            if tm in base3 and tm in cand_evals:
                total_traps += 1
                reg = best_ev - cand_evals[tm]
                if reg > 200.0:
                    trap_true_blunder_200 += 1
                elif reg <= 100.0:
                    trap_false_good_100 += 1

        if active_supp or active_traps:
            details.append({
                "puzzle_id": pid,
                "base3": base3,
                "base3_has_near": base3_has,
                "added": active_supp,
                "added_regrets": {m: round(best_ev - cand_evals[m], 1) if m in cand_evals else None for m in active_supp},
                "traps": active_traps,
                "trap_regrets": {m: round(best_ev - cand_evals[m], 1) if m in cand_evals else None for m in active_traps},
                "rescued": (not base3_has) and after_has,
                "kind": diag.get("retrieval_kind"),
            })

    scored_supplements = total_supplements - supp_eval_missing
    return {
        "total_positions": total,
        "hit_positions": hit_positions,
        "opening_hits": opening_hits,
        "pattern_hits": pattern_hits,
        "same_family_hits": same_family_hits,
        "cross_family_hits": cross_family_hits,
        "base3_near_opt_coverage": f"{base3_near}/{total}",
        "after_mem_near_opt_coverage": f"{after_mem_near}/{total}",
        "rescued_from_miss3": rescued_from_miss3,
        "rescued_ids": rescued_ids,
        "total_supplements": total_supplements,
        "scored_supplements": scored_supplements,
        "supp_near_100": supp_near_100,
        "supp_blunder_200": supp_blunder_200,
        "supp_eval_missing": supp_eval_missing,
        "supp_precision_100": round(supp_near_100 / scored_supplements, 4) if scored_supplements else None,
        "supp_blunder_rate_200": round(supp_blunder_200 / scored_supplements, 4) if scored_supplements else None,
        "total_traps_on_base3": total_traps,
        "trap_true_blunder_200": trap_true_blunder_200,
        "trap_false_good_100": trap_false_good_100,
        "details": details,
    }


def build_and_curate_residual_memory(
    *,
    gomocup_zip: Path,
    rapfi_binary: Path,
    rapfi_config: Path,
    output_path: Path,
    report_path: Path,
    train_midgames: int = 240,
    dev_midgames: int = 80,
    opening_games: int = 500,
    workers: int = 4,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    excluded_games, excluded_board_hashes, test_families = _collect_test_exclusions()
    disjoint_games = _load_disjoint_gomocup_games(
        gomocup_zip,
        excluded_games,
        excluded_board_hashes,
        max_games=max(opening_games, train_midgames + dev_midgames + 100),
    )

    print(
        f"[build] Loaded {len(disjoint_games)} disjoint Freestyle15 games in {time.perf_counter()-t0:.1f}s "
        f"(excluded_games={len(excluded_games)}, excluded_hashes={len(excluded_board_hashes)})",
        flush=True,
    )

    # Strict 4-way game-level split (zero overlap between Train, Dev_Curate, Dev_Select, and Test):
    # - train_games -> distill raw patterns
    # - dev_curate_games -> score helpful/harmful/utility and prune patterns
    # - dev_select_games -> UNTOUCHED during curation; select thresholds and precision gate
    # - opening_source_games -> Train + extra disjoint games (excluding Dev_Curate, Dev_Select, Test)
    n_curate = max(20, dev_midgames // 2)
    n_select = max(20, dev_midgames - n_curate)
    train_games = disjoint_games[:train_midgames]
    dev_curate_games = disjoint_games[train_midgames : train_midgames + n_curate]
    dev_select_games = disjoint_games[train_midgames + n_curate : train_midgames + n_curate + n_select]
    dev_games = [*dev_curate_games, *dev_select_games]
    extra_opening_games = disjoint_games[
        train_midgames + len(dev_games) : train_midgames + len(dev_games) + max(0, opening_games - train_midgames)
    ]
    opening_source_games = [*train_games, *extra_opening_games]

    rapfi = Rapfi(binary=rapfi_binary, config=rapfi_config)

    # 1. Build Tier-1 Opening Exact D4 consensus entries (plies 5..16 appearing >= 3 times)
    opening_counter: Dict[str, Dict[str, Any]] = {}
    for gid, moves in opening_source_games:
        fam = _opening_family_key(moves, depth=5)
        for ply in range(5, min(17, len(moves) - 1)):
            prefix = moves[:ply]
            next_mv = moves[ply]
            fb = FastBoard.from_move_labels(prefix)
            bhash, canon_t = canonical_board_hash(fb.board, fb.now_playing)
            if bhash in excluded_board_hashes:
                continue
            canon_off = map_board_move_to_canonical(xy(next_mv), canon_t)
            slot = opening_counter.setdefault(bhash, {
                "board_hash": bhash,
                "ply": ply,
                "opening_family": fam,
                "sample_prefix": prefix,
                "move_counts": Counter(),
                "games": set(),
            })
            slot["move_counts"][canon_off] += 1
            slot["games"].add(gid)

    frequent_openings = [
        slot for slot in opening_counter.values()
        if len(slot["games"]) >= 3
    ]
    frequent_openings.sort(key=lambda s: (-len(s["games"]), s["board_hash"]))
    frequent_openings = frequent_openings[:320]

    # Verify top consensus opening positions with fast offline Rapfi (12k nodes)
    opening_entries: List[Dict[str, Any]] = []
    def _verify_opening(slot: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        prefix = slot["sample_prefix"]
        fb = FastBoard.from_move_labels(prefix)
        ctx = build_board_context(fb, radius=2)
        allowed = set(ctx.candidates)
        try:
            root = rapfi.analyze(prefix, nodes=12000, multipv=2, timeout=15)
        except Exception:
            return None
        lines = [ln for ln in root.get("lines", []) if ln.get("bestline")]
        if not lines:
            return None
        bhash, canon_t = canonical_board_hash(fb.board, fb.now_playing)
        best_canons: List[List[int]] = []
        for ln in lines[:2]:
            mv = ln["bestline"][0]
            if mv in allowed:
                co = list(map_board_move_to_canonical(xy(mv), canon_t))
                if co not in best_canons:
                    best_canons.append(co)
        if not best_canons:
            return None
        margin = (int(lines[0]["eval"]) - int(lines[1]["eval"])) if len(lines) >= 2 else 0
        return {
            "entry_id": f"op_{slot['ply']:02d}_{bhash[:10]}",
            "board_hash": bhash,
            "ply": int(slot["ply"]),
            "opening_family": slot["opening_family"],
            "source_game_count": len(slot["games"]),
            "best_moves_canon": best_canons[:1] if margin >= 80 else best_canons[:2],
            "teacher_eval": int(lines[0]["eval"]),
            "teacher_margin": int(margin),
            "utility": 1.0,
        }

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_verify_opening, s) for s in frequent_openings]
        for fut in as_completed(futs):
            res_op = fut.result()
            if res_op is not None:
                opening_entries.append(res_op)
    opening_entries.sort(key=lambda e: e["entry_id"])
    print(f"[build] Verified {len(opening_entries)} opening entries in {time.perf_counter()-t0:.1f}s", flush=True)

    # 2. Sample midgame positions from Train & Dev games (1 midgame ply per game, deterministic)
    def _pick_midgame_prefix(gid: str, moves: Sequence[str]) -> Optional[Tuple[str, List[str]]]:
        lo = min(14, max(10, len(moves) // 3))
        hi = min(44, len(moves) - 6)
        if hi <= lo:
            return None
        h_int = int(hashlib.sha256(gid.encode("utf-8")).hexdigest()[:8], 16)
        ply = lo + (h_int % (hi - lo + 1))
        return (gid, list(moves[:ply]))

    train_tasks = [t for g in train_games for t in [_pick_midgame_prefix(*g)] if t is not None]
    dev_curate_tasks = [t for g in dev_curate_games for t in [_pick_midgame_prefix(*g)] if t is not None]
    dev_select_tasks = [t for g in dev_select_games for t in [_pick_midgame_prefix(*g)] if t is not None]

    train_analyzed: List[Dict[str, Any]] = []
    dev_curate_analyzed: List[Dict[str, Any]] = []
    dev_select_analyzed: List[Dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        f_train = [
            pool.submit(_analyze_position_with_rapfi, rapfi, gid, mvs, root_nodes=10000, cand_nodes=6000, eval_top_focus=5)
            for gid, mvs in train_tasks
        ]
        f_cur = [
            pool.submit(_analyze_position_with_rapfi, rapfi, gid, mvs, root_nodes=10000, cand_nodes=6000, eval_top_focus=10)
            for gid, mvs in dev_curate_tasks
        ]
        f_sel = [
            pool.submit(_analyze_position_with_rapfi, rapfi, gid, mvs, root_nodes=10000, cand_nodes=6000, eval_top_focus=10)
            for gid, mvs in dev_select_tasks
        ]
        for fut in as_completed(f_train):
            r = fut.result()
            if r is not None:
                train_analyzed.append(r)
        for fut in as_completed(f_cur):
            r = fut.result()
            if r is not None:
                dev_curate_analyzed.append(r)
        for fut in as_completed(f_sel):
            r = fut.result()
            if r is not None:
                dev_select_analyzed.append(r)

    train_analyzed.sort(key=lambda x: x["game_id"])
    dev_curate_analyzed.sort(key=lambda x: x["game_id"])
    dev_select_analyzed.sort(key=lambda x: x["game_id"])
    print(
        f"[build] Analyzed train={len(train_analyzed)}/{len(train_tasks)}, "
        f"dev_curate={len(dev_curate_analyzed)}/{len(dev_curate_tasks)}, "
        f"dev_select={len(dev_select_analyzed)}/{len(dev_select_tasks)} midgames in {time.perf_counter()-t0:.1f}s",
        flush=True,
    )

    # 3. Extract raw Tier-2a (D4 star) & Tier-2b (Axis-Invariant 4-Ray) residual patterns from Train ONLY
    raw_good_by_key: Dict[str, Dict[str, Any]] = {}
    raw_trap_by_key: Dict[str, Dict[str, Any]] = {}
    raw_ray_good_by_key: Dict[str, Dict[str, Any]] = {}
    raw_ray_trap_by_key: Dict[str, Dict[str, Any]] = {}

    for pos in train_analyzed:
        fb = FastBoard.from_move_labels(pos["moves"])
        best_mv = pos["best_move"]
        f0 = pos["focus_top5"][0]
        f0_reg = pos["focus0_regret"]

        # Good residual: teacher best move was NOT focus[0] and beat focus[0] by >= 80 (or missed in focus[:3])
        if pos["missed_in_focus3"] or (pos["missed_in_focus1"] and f0_reg is not None and f0_reg >= 80):
            bxy = xy(best_mv)
            star_raw = extract_candidate_star(fb.board, bxy, fb.now_playing)
            canon_star, _ = canonicalize_candidate_star(star_raw)
            rec = raw_good_by_key.get(canon_star)
            if rec is None:
                raw_good_by_key[canon_star] = {
                    "pattern_id": f"rg_{hashlib.sha256(canon_star.encode()).hexdigest()[:10]}",
                    "star_key": canon_star,
                    "support": 1,
                    "source_games": [pos["game_id"]],
                    "opening_families": [pos["opening_family"]],
                    "missed_in_focus3_count": int(pos["missed_in_focus3"]),
                    "helpful": 0,
                    "harmful": 0,
                    "utility": 0.0,
                }
            else:
                rec["support"] += 1
                if pos["game_id"] not in rec["source_games"]:
                    rec["source_games"].append(pos["game_id"])
                if pos["opening_family"] not in rec["opening_families"]:
                    rec["opening_families"].append(pos["opening_family"])
                rec["missed_in_focus3_count"] += int(pos["missed_in_focus3"])

            # Tier-2b: 4-Ray axis-invariant signature (require >= 3 axial stones)
            rays = extract_candidate_rays(fb.board, bxy, fb.now_playing)
            rstones = sum(ch in (SYM_MY, SYM_OPP) for r in rays for ch in r)
            if rstones >= 3:
                rkey = canonicalize_candidate_rays(rays)
                rrec = raw_ray_good_by_key.get(rkey)
                if rrec is None:
                    raw_ray_good_by_key[rkey] = {
                        "pattern_id": f"rrg_{hashlib.sha256(rkey.encode()).hexdigest()[:10]}",
                        "ray_key": rkey,
                        "support": 1,
                        "opening_families": [pos["opening_family"]],
                        "missed_in_focus3_count": int(pos["missed_in_focus3"]),
                        "helpful": 0,
                        "harmful": 0,
                        "utility": 0.0,
                    }
                else:
                    rrec["support"] += 1
                    if pos["opening_family"] not in rrec["opening_families"]:
                        rrec["opening_families"].append(pos["opening_family"])
                    rrec["missed_in_focus3_count"] += int(pos["missed_in_focus3"])

        # Trap residual: focus[0] had regret >= 250 while a better move existed
        if f0_reg is not None and f0_reg >= 250:
            fxy = xy(f0)
            star_raw = extract_candidate_star(fb.board, fxy, fb.now_playing)
            canon_star, _ = canonicalize_candidate_star(star_raw)
            rec = raw_trap_by_key.get(canon_star)
            if rec is None:
                raw_trap_by_key[canon_star] = {
                    "pattern_id": f"rt_{hashlib.sha256(canon_star.encode()).hexdigest()[:10]}",
                    "star_key": canon_star,
                    "support": 1,
                    "opening_families": [pos["opening_family"]],
                    "avg_regret": float(f0_reg),
                    "helpful": 0,
                    "harmful": 0,
                    "utility": 0.0,
                }
            else:
                n = rec["support"]
                rec["avg_regret"] = round((rec["avg_regret"] * n + float(f0_reg)) / (n + 1), 1)
                rec["support"] = n + 1
                if pos["opening_family"] not in rec["opening_families"]:
                    rec["opening_families"].append(pos["opening_family"])

            rays = extract_candidate_rays(fb.board, fxy, fb.now_playing)
            rstones = sum(ch in (SYM_MY, SYM_OPP) for r in rays for ch in r)
            if rstones >= 3:
                rkey = canonicalize_candidate_rays(rays)
                rrec = raw_ray_trap_by_key.get(rkey)
                if rrec is None:
                    raw_ray_trap_by_key[rkey] = {
                        "pattern_id": f"rrt_{hashlib.sha256(rkey.encode()).hexdigest()[:10]}",
                        "ray_key": rkey,
                        "support": 1,
                        "opening_families": [pos["opening_family"]],
                        "avg_regret": float(f0_reg),
                        "helpful": 0,
                        "harmful": 0,
                        "utility": 0.0,
                    }
                else:
                    n = rrec["support"]
                    rrec["avg_regret"] = round((rrec["avg_regret"] * n + float(f0_reg)) / (n + 1), 1)
                    rrec["support"] = n + 1
                    if pos["opening_family"] not in rrec["opening_families"]:
                        rrec["opening_families"].append(pos["opening_family"])

    raw_good = list(raw_good_by_key.values())
    raw_trap = list(raw_trap_by_key.values())
    raw_ray_good = list(raw_ray_good_by_key.values())
    raw_ray_trap = list(raw_ray_trap_by_key.values())

    # 4. Offline Dev_Curate Utility Pruning (uses Dev_Curate ONLY; Dev_Select stays 100% untouched!)
    dev_cand_views: List[Tuple[Dict[str, Any], Dict[str, Tuple[str, ...]], Dict[str, Tuple[Tuple[str, str, str, str], int]], float]] = []
    for pos in dev_curate_analyzed:
        fb = FastBoard.from_move_labels(pos["moves"])
        best_ev = float(pos["best_eval"])
        views_map: Dict[str, Tuple[str, ...]] = {}
        rays_map: Dict[str, Tuple[Tuple[str, str, str, str], int]] = {}
        for mv in pos["cand_evals"]:
            mxy = xy(mv)
            raw_s = extract_candidate_star(fb.board, mxy, fb.now_playing)
            views_map[mv] = tuple("".join(raw_s[i] for i in perm) for perm in _STAR_D4_PERMS)
            r = extract_candidate_rays(fb.board, mxy, fb.now_playing)
            rays_map[mv] = (r, sum(ch in (SYM_MY, SYM_OPP) for x in r for ch in x))
        dev_cand_views.append((pos, views_map, rays_map, best_ev))

    curation_sim_floor = 0.64
    for pat in raw_good:
        h_cnt, b_cnt = 0, 0
        skey = pat["star_key"]
        for pos, views_map, _, best_ev in dev_cand_views:
            for mv, views in views_map.items():
                if best_d4_star_similarity(views, skey) >= curation_sim_floor:
                    reg = best_ev - float(pos["cand_evals"][mv])
                    if reg <= 100.0:
                        h_cnt += 1
                    elif reg > 200.0:
                        b_cnt += 1
        pat["helpful"] = h_cnt
        pat["harmful"] = b_cnt
        pat["utility"] = round((h_cnt - 2.0 * b_cnt) / (h_cnt + b_cnt + 2.0), 4)

    for pat in raw_trap:
        h_cnt, b_cnt = 0, 0
        skey = pat["star_key"]
        for pos, views_map, _, best_ev in dev_cand_views:
            for mv, views in views_map.items():
                if best_d4_star_similarity(views, skey) >= 0.70:
                    reg = best_ev - float(pos["cand_evals"][mv])
                    if reg > 200.0:
                        h_cnt += 1
                    elif reg <= 100.0:
                        b_cnt += 1
        pat["helpful"] = h_cnt
        pat["harmful"] = b_cnt
        pat["utility"] = round((h_cnt - 2.5 * b_cnt) / (h_cnt + b_cnt + 2.0), 4)

    ray_curation_floor = 0.74
    for pat in raw_ray_good:
        h_cnt, b_cnt = 0, 0
        rparts = tuple(pat["ray_key"].split("|"))
        ps = sum(ch in (SYM_MY, SYM_OPP) for r in rparts for ch in r)
        for pos, _, rays_map, best_ev in dev_cand_views:
            for mv, (qr, qs) in rays_map.items():
                if qs < 3 or min(qs, ps) < 0.65 * max(qs, ps, 1):
                    continue
                if ray_signature_similarity(qr, rparts) >= ray_curation_floor:
                    reg = best_ev - float(pos["cand_evals"][mv])
                    if reg <= 100.0:
                        h_cnt += 1
                    elif reg > 200.0:
                        b_cnt += 1
        pat["helpful"] = h_cnt
        pat["harmful"] = b_cnt
        pat["utility"] = round((h_cnt - 2.0 * b_cnt) / (h_cnt + b_cnt + 2.0), 4)

    for pat in raw_ray_trap:
        h_cnt, b_cnt = 0, 0
        rparts = tuple(pat["ray_key"].split("|"))
        ps = sum(ch in (SYM_MY, SYM_OPP) for r in rparts for ch in r)
        for pos, _, rays_map, best_ev in dev_cand_views:
            for mv, (qr, qs) in rays_map.items():
                if qs < 3 or min(qs, ps) < 0.65 * max(qs, ps, 1):
                    continue
                if ray_signature_similarity(qr, rparts) >= 0.78:
                    reg = best_ev - float(pos["cand_evals"][mv])
                    if reg > 200.0:
                        h_cnt += 1
                    elif reg <= 100.0:
                        b_cnt += 1
        pat["helpful"] = h_cnt
        pat["harmful"] = b_cnt
        pat["utility"] = round((h_cnt - 2.5 * b_cnt) / (h_cnt + b_cnt + 2.0), 4)

    # Strict Dev utility curation: keep ONLY patterns verified helpful with low/zero harm!
    curated_good = [
        {k: v for k, v in p.items() if k != "source_games"}
        for p in raw_good
        if (p["harmful"] == 0 and (p["helpful"] >= 1 or p["support"] >= 2))
        or (p["helpful"] >= 3 and p["utility"] > 0.20)
    ]
    curated_trap = [
        dict(p)
        for p in raw_trap
        if (p["harmful"] == 0 and (p["helpful"] >= 1 or p["support"] >= 2))
        or (p["helpful"] >= 2 and p["utility"] > 0.25)
    ]
    # For Tier-2b (4-ray), require explicit Dev verification (helpful >= 2, harmful == 0, or strong utility)
    curated_ray_good = [
        dict(p)
        for p in raw_ray_good
        if (p["harmful"] == 0 and p["helpful"] >= 2)
        or (p["helpful"] >= 4 and p["utility"] > 0.30)
    ]
    curated_ray_trap = [
        dict(p)
        for p in raw_ray_trap
        if (p["harmful"] == 0 and p["helpful"] >= 2)
        or (p["helpful"] >= 3 and p["utility"] > 0.35)
    ]

    print(
        f"[build] Curated star=({len(curated_good)}/{len(raw_good)} good, {len(curated_trap)}/{len(raw_trap)} trap), "
        f"4ray=({len(curated_ray_good)}/{len(raw_ray_good)} good, {len(curated_ray_trap)}/{len(raw_ray_trap)} trap) "
        f"in {time.perf_counter()-t0:.1f}s",
        flush=True,
    )

    # Select Tier-2a threshold on UNTOUCHED Dev_Select split ONLY (zero curation leakage!)
    dev_star_grid: List[Dict[str, Any]] = []
    for sim_thr in (0.66, 0.70, 0.74, 0.78, 0.82):
        ev = _evaluate_patterns_on_positions(
            dev_select_analyzed,
            curated_good,
            curated_trap,
            min_pattern_sim=sim_thr,
            min_trap_sim=max(0.76, sim_thr + 0.04),
            opening_entries=opening_entries,
            run_sim_gate=False,
        )
        dev_star_grid.append({"sim_threshold": sim_thr, **{k: v for k, v in ev.items() if k != "details"}})

    best_thr = 0.74
    star_good_enabled = False
    best_rank = (-1, -1, -1.0)
    for row in dev_star_grid:
        prec = row["supp_precision_100"] if row["supp_precision_100"] is not None else 0.0
        blund = row["supp_blunder_rate_200"] if row["supp_blunder_rate_200"] is not None else 1.0
        if blund > 0.15 or prec < 0.60 or row["scored_supplements"] < 2:
            continue
        score_tuple = (row["rescued_from_miss3"], row["supp_near_100"], round(prec - blund, 4))
        if score_tuple > best_rank:
            best_rank = score_tuple
            best_thr = float(row["sim_threshold"])
            star_good_enabled = True

    # Select Tier-2b (4-ray) threshold on UNTOUCHED Dev_Select split ONLY
    dev_ray_grid: List[Dict[str, Any]] = []
    for r_thr in (0.76, 0.80, 0.84, 0.88):
        ev = _evaluate_patterns_on_positions(
            dev_select_analyzed,
            [],
            [],
            min_pattern_sim=1.0,
            min_trap_sim=1.0,
            ray_good_patterns=curated_ray_good,
            ray_trap_patterns=curated_ray_trap,
            min_ray_sim=r_thr,
            min_ray_trap_sim=max(0.84, r_thr + 0.04),
            opening_entries=(),
            run_sim_gate=False,
        )
        dev_ray_grid.append({"ray_threshold": r_thr, **{k: v for k, v in ev.items() if k != "details"}})

    best_ray_thr = 0.84
    ray_enabled = False
    best_ray_rank = (-1, -1, -1.0)
    for row in dev_ray_grid:
        prec = row["supp_precision_100"] if row["supp_precision_100"] is not None else 0.0
        blund = row["supp_blunder_rate_200"] if row["supp_blunder_rate_200"] is not None else 1.0
        if blund > 0.15 or prec < 0.65 or row["scored_supplements"] < 2:
            continue
        score_tuple = (row["rescued_from_miss3"], row["supp_near_100"], round(prec - blund, 4))
        if score_tuple > best_ray_rank:
            best_ray_rank = score_tuple
            best_ray_thr = float(row["ray_threshold"])
            ray_enabled = True

    active_star_good = curated_good if star_good_enabled else []
    active_ray_good = curated_ray_good if ray_enabled else []
    active_ray_trap = curated_ray_trap

    # 5. Save frozen snapshot
    snapshot = {
        "version": "residual_memory_v1",
        "metadata": {
            "train_games_count": len(train_games),
            "dev_curate_games_count": len(dev_curate_games),
            "dev_select_games_count": len(dev_select_games),
            "opening_source_games_count": len(opening_source_games),
            "train_midgames_analyzed": len(train_analyzed),
            "dev_curate_midgames_analyzed": len(dev_curate_analyzed),
            "dev_select_midgames_analyzed": len(dev_select_analyzed),
            "raw_good_patterns": len(raw_good),
            "curated_good_patterns": len(active_star_good),
            "star_good_tier_enabled_by_dev_select": star_good_enabled,
            "raw_trap_patterns": len(raw_trap),
            "curated_trap_patterns": len(curated_trap),
            "raw_ray_good_patterns": len(raw_ray_good),
            "curated_ray_good_patterns": len(active_ray_good),
            "raw_ray_trap_patterns": len(raw_ray_trap),
            "curated_ray_trap_patterns": len(active_ray_trap),
            "ray_good_tier_enabled_by_dev_select": ray_enabled,
            "opening_entries_count": len(opening_entries),
            "selected_min_pattern_sim": best_thr,
            "selected_min_trap_sim": max(0.76, best_thr + 0.04),
            "selected_min_ray_sim": best_ray_thr,
            "selected_min_ray_trap_sim": max(0.84, best_ray_thr + 0.04),
            "zero_test_game_overlap": True,
            "zero_test_board_hash_overlap": True,
        },
        "opening_entries": opening_entries,
        "good_patterns": active_star_good,
        "trap_patterns": curated_trap,
        "ray_good_patterns": active_ray_good,
        "ray_trap_patterns": active_ray_trap,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 6. Phase-1 Blind Offline Coverage Gate on frozen Test benchmarks (ZERO LLM API calls!)
    hard24_raw = json.loads((ROOT / "benchmarks/puzzles/puzzles_calibrated_hard24.json").read_text(encoding="utf-8"))["puzzles"]
    cal30_raw = json.loads((ROOT / "benchmarks/puzzles/puzzles_calibrated_gomocup30.json").read_text(encoding="utf-8"))["puzzles"]

    o2_proposals: Dict[str, List[str]] = {}
    o2_file = ROOT / "outputs/orthogonal_hard24_arena_20261227/O2_puzzles.json"
    if o2_file.is_file():
        for r in json.loads(o2_file.read_text(encoding="utf-8"))["results"]:
            o2_proposals[r["puzzle_id"]] = list(r.get("model_proposed_moves") or [])

    common_eval_kw = dict(
        min_pattern_sim=best_thr,
        min_trap_sim=max(0.76, best_thr + 0.04),
        ray_good_patterns=active_ray_good,
        ray_trap_patterns=active_ray_trap,
        min_ray_sim=best_ray_thr,
        min_ray_trap_sim=max(0.84, best_ray_thr + 0.04),
        opening_entries=opening_entries,
        test_opening_families=test_families,
    )

    hard24_focus_raw = _evaluate_patterns_on_positions(
        hard24_raw, active_star_good, curated_trap, run_sim_gate=False, **common_eval_kw,
    )
    hard24_o2_gated = _evaluate_patterns_on_positions(
        hard24_raw, active_star_good, curated_trap, run_sim_gate=True,
        baseline_proposals_map=o2_proposals, **common_eval_kw,
    )
    cal30_focus_gated = _evaluate_patterns_on_positions(
        cal30_raw, active_star_good, curated_trap, run_sim_gate=True, **common_eval_kw,
    )

    from src.unified.eval_runner import DEFAULT_BALANCED_PREFIXES
    opening_prefix_hits = []
    store_check = ResidualMemoryStore(output_path)
    for op_id, op_moves in DEFAULT_BALANCED_PREFIXES:
        fb = FastBoard.from_move_labels(list(op_moves))
        ctx = build_board_context(fb, radius=2)
        h = store_check.retrieve_verified(ctx)
        opening_prefix_hits.append({
            "opening_id": op_id,
            "kind": store_check.last_diagnostics.get("retrieval_kind"),
            "suggested_moves": h.suggested_moves,
        })

    report = {
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
        "metadata": snapshot["metadata"],
        "dev_star_threshold_grid": dev_star_grid,
        "dev_ray_threshold_grid": dev_ray_grid,
        "phase1_test_hard24_focus3_raw": hard24_focus_raw,
        "phase1_test_hard24_o2_proposals_gated": hard24_o2_gated,
        "phase1_test_gomocup30_focus3_gated": cal30_focus_gated,
        "phase1_balanced_prefixes_check": opening_prefix_hits,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gomocup-zip", type=Path, required=True)
    parser.add_argument("--rapfi-binary", type=Path, required=True)
    parser.add_argument("--rapfi-config", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "data/residual_memory_v1.json")
    parser.add_argument("--report", type=Path, default=ROOT / "outputs/residual_memory_phase1_audit.json")
    parser.add_argument("--train-midgames", type=int, default=240)
    parser.add_argument("--dev-midgames", type=int, default=80)
    parser.add_argument("--opening-games", type=int, default=500)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)

    rep = build_and_curate_residual_memory(
        gomocup_zip=args.gomocup_zip,
        rapfi_binary=args.rapfi_binary,
        rapfi_config=args.rapfi_config,
        output_path=args.output,
        report_path=args.report,
        train_midgames=args.train_midgames,
        dev_midgames=args.dev_midgames,
        opening_games=args.opening_games,
        workers=args.workers,
    )
    print(json.dumps({
        "elapsed_seconds": rep["elapsed_seconds"],
        "metadata": rep["metadata"],
        "dev_star_grid": rep["dev_star_threshold_grid"],
        "dev_ray_grid": rep["dev_ray_threshold_grid"],
        "hard24_focus3_raw": {k: v for k, v in rep["phase1_test_hard24_focus3_raw"].items() if k != "details"},
        "hard24_o2_gated": {k: v for k, v in rep["phase1_test_hard24_o2_proposals_gated"].items() if k != "details"},
        "gomocup30_gated": {k: v for k, v in rep["phase1_test_gomocup30_focus3_gated"].items() if k != "details"},
        "balanced_prefixes": rep["phase1_balanced_prefixes_check"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
