"""D4-Symmetric Episodic Memory Store for AGE-Gomoku.

Stores blunder lessons as D4-canonicalized local tactical patches with relative
coordinates, persists them to JSON, retrieves symmetry-invariant warnings for
new BoardContext states (mapping canonical offsets back to exact global board
coordinates like 'J9'), and summarizes frequent failure modes for Member D's
RSI Skill Evolver.
"""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from src.common.schemas import BoardContext, MemoryCase, MemoryHint, ThreatSummary
from src.memory.blunder_critic import coord_to_xy, xy_to_coord
from src.memory.rendering import render_lesson
from src.memory.validation import verify_advice
from src.memory.lessons import conditional_lessons
from src.memory.symmetry_d4 import (
    apply_transform_patch,
    canonicalize_patch,
    extract_patch,
    flatten_patch,
    inverse_transform_local_coord,
    patch_similarity,
)

__author__ = "Member C (D4 Memory & Blunder Critic)"


def _infer_query_threat_tags(threats: Optional[ThreatSummary]) -> Set[str]:
    """Derive normalized tactical threat tags from a BoardContext's ThreatSummary."""
    if threats is None:
        return set()
    tags: Set[str] = set()
    if threats.opp_win_moves:
        tags.add("missed_block_four")
        tags.add("urgent_defense")
    if threats.opp_open_fours or threats.opp_open_threes:
        tags.add("missed_block_open_three")
        tags.add("urgent_defense")
    if threats.opp_fork_points:
        tags.add("missed_block_fork")
        tags.add("urgent_defense")
    if threats.my_win_moves:
        tags.add("missed_win")
        tags.add("attack")
    if threats.my_open_fours:
        tags.add("missed_open_four")
        tags.add("attack")
    if threats.my_fork_points:
        tags.add("missed_fork")
        tags.add("attack")
    if threats.phase:
        tags.add(threats.phase)
    return tags


def _collect_focus_points(ctx: BoardContext, max_points: int = 5) -> List[Tuple[int, int]]:
    """Collect deduplicated candidate patch centers from ctx.last_move and top threats."""
    board_size = ctx.board_size
    points: List[Tuple[int, int]] = []
    seen: Set[Tuple[int, int]] = set()

    def _add_coord_str(coord_str: Optional[str]) -> None:
        if not coord_str or len(points) >= max_points:
            return
        try:
            pt = coord_to_xy(coord_str, board_size)
        except ValueError:
            return
        if pt not in seen:
            seen.add(pt)
            points.append(pt)

    # 1. Always prioritize opponent's last move (primary alignment point)
    _add_coord_str(ctx.last_move)

    # 2. Add top tactical threat focuses from ThreatSummary
    if ctx.threats is not None:
        priority_lists = (
            ctx.threats.opp_win_moves,
            ctx.threats.my_win_moves,
            ctx.threats.opp_open_fours,
            ctx.threats.opp_fork_points,
            ctx.threats.opp_open_threes,
            ctx.threats.my_open_fours,
            ctx.threats.my_fork_points,
        )
        for coord_list in priority_lists:
            for c in coord_list[:2]:
                _add_coord_str(c)
                if len(points) >= max_points:
                    break
            if len(points) >= max_points:
                break

    # 3. Fallback to last chronological move or board center
    if not points:
        if ctx.moves:
            lx, ly = ctx.moves[-1]
            if 0 <= lx < board_size and 0 <= ly < board_size:
                points.append((lx, ly))
        if not points:
            mid = board_size // 2
            points.append((mid, mid))

    return points


def _tag_jaccard(query_tags: Set[str], case_tags: List[str]) -> float:
    """Compute Jaccard similarity between two sets of tactical threat tags."""
    if not query_tags or not case_tags:
        return 0.0
    c_set = {t.strip().lower() for t in case_tags if t and t.strip()}
    if not c_set:
        return 0.0
    q_set = {t.strip().lower() for t in query_tags if t and t.strip()}
    union = q_set | c_set
    if not union:
        return 0.0
    return len(q_set & c_set) / len(union)


class EpisodicMemoryStore:
    """Persistent D4-invariant episodic memory store for Gomoku blunder cases.

    持久化 D4 对称情景记忆库：
    - load / save / clear / add_cases（按 canonical_key + bad_move_local 去重）
    - retrieve: 围绕 last_move 与高优威胁焦点提取补丁，执行 D4 对齐与混合相似度检索，
      并将命中案例的局部失误/推荐偏移逆变换回当前棋盘精确全局坐标（如 'J9'）
    - summarize_frequent_failures: 汇总高频失误模式与近期教训，供 Member D 的 RSI 进化器消费
    """

    def __init__(
        self,
        store_path: Optional[str] = None,
        patch_size: int = 9,
        verify_current: bool = False,
        enable_conditional_lessons: bool = True,
    ) -> None:
        if patch_size <= 0 or patch_size % 2 == 0:
            raise ValueError(f"patch_size must be a positive odd integer, got {patch_size}")
        self.store_path: Optional[str] = store_path
        self.patch_size: int = patch_size
        self.verify_current = bool(verify_current)
        self.enable_conditional_lessons = bool(enable_conditional_lessons)
        self.last_diagnostics: Dict[str, Any] = {}
        self.cases: List[MemoryCase] = []
        self._dedup_keys: Set[Tuple[str, Tuple[int, int]]] = set()
        if self.store_path and os.path.exists(self.store_path):
            self.load()

    def __len__(self) -> int:
        return len(self.cases)

    def _case_dedup_key(self, case: MemoryCase) -> Tuple[str, Tuple[int, int]]:
        return (case.canonical_key, (int(case.bad_move_local[0]), int(case.bad_move_local[1])))

    def load(self) -> List[MemoryCase]:
        """Load MemoryCase entries from `store_path` (JSON file)."""
        self.cases = []
        self._dedup_keys = set()
        if not self.store_path or not os.path.exists(self.store_path):
            return list(self.cases)

        with open(self.store_path, "r", encoding="utf-8") as fh:
            raw = fh.read().strip()
        if not raw:
            return list(self.cases)

        data = json.loads(raw)
        if isinstance(data, dict):
            raw_cases = data.get("cases", [])
        elif isinstance(data, list):
            raw_cases = data
        else:
            raw_cases = []

        for item in raw_cases:
            if not isinstance(item, dict):
                continue
            case = MemoryCase.from_dict(item)
            dk = self._case_dedup_key(case)
            if dk not in self._dedup_keys:
                self._dedup_keys.add(dk)
                self.cases.append(case)
        return list(self.cases)

    def save(self) -> None:
        """Persist current MemoryCase entries to `store_path` as UTF-8 JSON."""
        if not self.store_path:
            return
        parent = os.path.dirname(os.path.abspath(self.store_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            "version": 1,
            "patch_size": self.patch_size,
            "total_cases": len(self.cases),
            "cases": [c.to_dict() for c in self.cases],
        }
        with open(self.store_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)

    def clear(self) -> None:
        """Remove all stored cases in memory (and overwrite store_path if set)."""
        self.cases = []
        self._dedup_keys = set()
        if self.store_path:
            self.save()

    def add_cases(self, cases: List[MemoryCase]) -> int:
        """Add new MemoryCases deduplicated by (canonical_key, bad_move_local).

        Returns:
            Number of genuinely new cases added.
        """
        added = 0
        for case in cases:
            dk = self._case_dedup_key(case)
            if dk in self._dedup_keys:
                continue
            self._dedup_keys.add(dk)
            self.cases.append(case)
            added += 1
        if added > 0 and self.store_path:
            self.save()
        return added

    def _map_local_to_global(
        self,
        local_offset: Tuple[int, int],
        focus_xy: Tuple[int, int],
        transform_id: int,
        board_size: int,
    ) -> Optional[Tuple[int, int]]:
        """Inversely transform a canonical local offset back to a valid on-board (x, y)."""
        dx, dy = inverse_transform_local_coord(
            local_offset[0], local_offset[1], transform_id
        )
        gx = focus_xy[0] + dx
        gy = focus_xy[1] + dy
        if 0 <= gx < board_size and 0 <= gy < board_size:
            return (gx, gy)
        return None

    def retrieve(
        self,
        ctx: BoardContext,
        top_k: int = 2,
        min_similarity: float = 0.65,
    ) -> MemoryHint:
        return self._retrieve(ctx, top_k, min_similarity, self.verify_current)

    def retrieve_verified(self, ctx: BoardContext, top_k: int = 2,
                          min_similarity: float = 0.65) -> MemoryHint:
        """Production engine path; standalone geometric retrieval remains compatible."""
        hint = self._retrieve(ctx, top_k, min_similarity, True)
        if hint.matched_case_ids:
            self.last_diagnostics["retrieval_kind"] = "geometric_case"
            return hint
        if self.enable_conditional_lessons:
            hint, diagnostics = conditional_lessons(ctx, self.cases, top_k)
            self.last_diagnostics.update(diagnostics)
            self.last_diagnostics["accepted"] = len(hint.matched_case_ids)
        return hint

    def _retrieve(self, ctx: BoardContext, top_k: int, min_similarity: float,
                  verify_current: bool) -> MemoryHint:
        """Retrieve symmetry-matched blunder warnings mapped to exact global coordinates.

        检索流程：
        1. 提取 ctx.last_move 及高优威胁焦点周围的视角归一化局部补丁；
        2. 预计算每个焦点补丁在 D4 群全部 8 个对称变换下的展平表示；
        3. 计算补丁加权相似度与威胁标签 Jaccard 混合得分；
        4. 对命中的 Top-K 记忆案例执行逆 D4 变换，将历史失误点与建议点精确映射回当前棋盘坐标并校验边界合法性。
        """
        self.last_diagnostics = {"candidate_cases": 0, "accepted": 0, "rejected": [],
                                 "validation_enabled": verify_current}
        if not self.cases or top_k <= 0:
            return MemoryHint()

        board_size = ctx.board_size
        focus_points = _collect_focus_points(ctx, max_points=5)
        query_tags = _infer_query_threat_tags(ctx.threats)

        # Precompute all 8 D4 flattened patch strings for each focus point
        focus_views: List[Tuple[Tuple[int, int], str, int, List[str]]] = []
        for fxy in focus_points:
            patch = extract_patch(ctx.board_matrix, fxy, ctx.side, self.patch_size)
            flats = [flatten_patch(apply_transform_patch(patch, t)) for t in range(8)]
            canon_key, canon_t = canonicalize_patch(patch)
            focus_views.append((fxy, canon_key, canon_t, flats))

        # Best match across focus points for each stored case_id
        best_per_case: Dict[str, Tuple[float, float, Tuple[int, int], int, MemoryCase]] = {}

        for case in self.cases:
            if case.patch_size != self.patch_size:
                continue

            c_key = case.canonical_key
            tag_sim = _tag_jaccard(query_tags, case.threat_tags)
            has_both_tags = bool(query_tags) and bool(case.threat_tags)

            for fxy, canon_key, canon_t, flats in focus_views:
                if c_key == canon_key:
                    p_sim = 1.0
                    # Among exact D4 stabilizer transforms, prefer one mapping better/bad moves cleanly to empty cells
                    candidate_ts = [t for t in range(8) if flats[t] == c_key]
                    best_t = self._pick_best_tying_transform(
                        candidate_ts, case, fxy, ctx.board_matrix, board_size, default_t=canon_t
                    )
                else:
                    best_p = -1.0
                    tying_ts: List[int] = []
                    for t in range(8):
                        sim = patch_similarity(flats[t], c_key)
                        if sim > best_p + 1e-9:
                            best_p = sim
                            tying_ts = [t]
                        elif abs(sim - best_p) <= 1e-9:
                            tying_ts.append(t)
                    p_sim = max(0.0, best_p)
                    best_t = self._pick_best_tying_transform(
                        tying_ts, case, fxy, ctx.board_matrix, board_size, default_t=tying_ts[0]
                    )

                # Guardrail: require non-trivial geometric patch overlap
                if p_sim < 0.50:
                    continue

                if has_both_tags:
                    hybrid_sim = 0.85 * p_sim + 0.15 * tag_sim
                else:
                    hybrid_sim = p_sim

                if hybrid_sim < min_similarity:
                    continue

                prev = best_per_case.get(case.case_id)
                if prev is None or (hybrid_sim, p_sim) > (prev[0], prev[1]):
                    best_per_case[case.case_id] = (hybrid_sim, p_sim, fxy, best_t, case)

        if not best_per_case:
            return MemoryHint()

        self.last_diagnostics["candidate_cases"] = len(best_per_case)
        ranked = sorted(
            best_per_case.values(),
            key=lambda item: (-item[0], -item[1], item[4].case_id),
        )[:max(top_k, top_k * 4)]

        matched_ids: List[str] = []
        mapped_warnings: List[str] = []
        prompt_lines: List[str] = [
            "[Episodic Memory Warnings — D4-Symmetric Past Blunders]"
        ]
        allowed = set(ctx.candidates) if ctx.candidates else None
        verification_cache: Dict[str, Any] = {}

        for idx, (hybrid_sim, p_sim, fxy, best_t, case) in enumerate(ranked, start=1):
            bad_xy = self._map_local_to_global(
                case.bad_move_local, fxy, best_t, board_size
            )
            better_xy = (
                self._map_local_to_global(
                    case.better_move_local, fxy, best_t, board_size
                )
                if case.better_move_local is not None
                else None
            )

            bad_coord: Optional[str] = None
            if bad_xy is not None:
                bad_coord = xy_to_coord(bad_xy[0], bad_xy[1], board_size)

            better_coord: Optional[str] = None
            if better_xy is not None:
                # Recommend better_coord when on-board (and ideally empty)
                if ctx.board_matrix[better_xy[0]][better_xy[1]] == 0:
                    better_coord = xy_to_coord(better_xy[0], better_xy[1], board_size)

            # A legal board cell may still be outside a caller's restricted pool.
            if allowed is not None:
                if bad_coord not in allowed:
                    bad_coord = None
                if better_coord not in allowed:
                    better_coord = None

            evidence = None
            if verify_current:
                validation = verify_advice(ctx, case, bad_coord, better_coord, verification_cache)
                if not validation["accepted"]:
                    self.last_diagnostics["rejected"].append({"case_id": case.case_id,
                                                              "reason": validation["reason"]})
                    continue
                bad_coord, better_coord = validation["bad"], validation["better"]
                evidence = validation["evidence"]

            action_parts: List[str] = []
            if bad_coord is not None and ctx.board_matrix[bad_xy[0]][bad_xy[1]] == 0:
                action_parts.append(f"AVOID {bad_coord}")
            elif bad_coord is not None:
                action_parts.append(f"Past blunder zone {bad_coord}")

            if better_coord is not None:
                action_parts.append(f"CONSIDER {better_coord}")

            if not action_parts:
                continue

            failure_reason, lesson_rule = render_lesson(case, bad_coord, better_coord)

            action_str = "; ".join(action_parts) if action_parts else "Tactical caution"
            warning = (
                f"{action_str} (sim={hybrid_sim:.2f}, tags={','.join(case.threat_tags)}): "
                f"{failure_reason}"
            )
            matched_ids.append(case.case_id)
            mapped_warnings.append(warning)

            prompt_lines.append(
                f"{idx}. [{case.case_id} | sim={hybrid_sim:.2f} (patch={p_sim:.2f})] {action_str}"
            )
            if failure_reason:
                prompt_lines.append(f"   - Failure: {failure_reason}")
            if lesson_rule:
                prompt_lines.append(f"   - Lesson: {lesson_rule}")
            if evidence:
                prompt_lines.append("   - Current bounded checks: " + json.dumps(evidence, ensure_ascii=False))
            if len(matched_ids) >= top_k:
                break

        self.last_diagnostics["accepted"] = len(matched_ids)

        return MemoryHint(
            matched_case_ids=matched_ids,
            mapped_warnings=mapped_warnings,
            prompt_text="\n".join(prompt_lines) if matched_ids else "",
        )

    def _pick_best_tying_transform(
        self,
        candidate_ts: List[int],
        case: MemoryCase,
        focus_xy: Tuple[int, int],
        board_matrix: List[List[int]],
        board_size: int,
        default_t: int,
    ) -> int:
        """Break ties among identical-similarity D4 transforms by preferring valid empty target coords."""
        if len(candidate_ts) <= 1:
            return candidate_ts[0] if candidate_ts else default_t

        best_t = default_t
        best_score = -1
        for t in candidate_ts:
            score = 0
            bad_xy = self._map_local_to_global(
                case.bad_move_local, focus_xy, t, board_size
            )
            if bad_xy is not None:
                score += 1
                if board_matrix[bad_xy[0]][bad_xy[1]] == 0:
                    score += 2
            if case.better_move_local is not None:
                better_xy = self._map_local_to_global(
                    case.better_move_local, focus_xy, t, board_size
                )
                if better_xy is not None:
                    score += 2
                    if board_matrix[better_xy[0]][better_xy[1]] == 0:
                        score += 3
            if score > best_score:
                best_score = score
                best_t = t
        return best_t

    def summarize_frequent_failures(self, limit: int = 10) -> Dict[str, Any]:
        """Aggregate top failure tags, common blunder patterns, and recent lessons for RSI.

        汇总记忆库中的高频失误标签、典型错误模式与近期教训，供 Member D 的
        Skill Evolver 生成新战术技能补丁。
        """
        total = len(self.cases)
        tag_counter: Counter = Counter()
        reasons_by_tag: Dict[str, List[str]] = defaultdict(list)
        lessons_by_tag: Dict[str, List[str]] = defaultdict(list)

        for case in self.cases:
            tags = case.threat_tags if case.threat_tags else ["unclassified"]
            for tg in tags:
                tag_counter[tg] += 1
                if case.failure_reason and case.failure_reason not in reasons_by_tag[tg]:
                    if len(reasons_by_tag[tg]) < 3:
                        reasons_by_tag[tg].append(case.failure_reason)
                if case.lesson_rule and case.lesson_rule not in lessons_by_tag[tg]:
                    if len(lessons_by_tag[tg]) < 3:
                        lessons_by_tag[tg].append(case.lesson_rule)

        top_tags = [
            {"tag": tag, "count": count}
            for tag, count in tag_counter.most_common(limit)
        ]
        common_patterns = [
            {
                "tag": item["tag"],
                "count": item["count"],
                "sample_reasons": reasons_by_tag[item["tag"]],
                "sample_lessons": lessons_by_tag[item["tag"]],
            }
            for item in top_tags
        ]

        recent_slice = self.cases[-limit:] if limit > 0 else []
        recent_lessons = [
            {
                "case_id": c.case_id,
                "game_id": c.game_id,
                "turn": c.turn,
                "threat_tags": list(c.threat_tags),
                "failure_reason": c.failure_reason,
                "lesson_rule": c.lesson_rule,
            }
            for c in reversed(recent_slice)
        ]

        lines: List[str] = [f"Total episodic memory cases: {total}"]
        if common_patterns:
            lines.append("Top frequent failure patterns:")
            for p in common_patterns[:limit]:
                sample = p["sample_lessons"][0] if p["sample_lessons"] else ""
                lines.append(f"- {p['tag']} ({p['count']}x): {sample}")
        else:
            lines.append("No recorded failure cases yet.")

        return {
            "total_cases": total,
            "top_threat_tags": top_tags,
            "common_patterns": common_patterns,
            "recent_lessons": recent_lessons,
            "summary_text": "\n".join(lines),
        }
