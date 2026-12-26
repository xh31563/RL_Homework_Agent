"""Context-aware Dynamic Skill Router for AGE-Gomoku.

上下文感知动态技能路由器：
根据 `BoardContext` 中的局面阶段（phase）、威胁摘要（ThreatSummary）、手数以及
棋盘上的斜线/跳型局部结构，动态打分并注入最相关的 Top-K 战术技能卡，
同时支持 `all`（全量注入）与 `none`（消融关闭）两种对照模式。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from src.common.schemas import BoardContext, SkillDoc, SkillInjection
from src.skills.loader import SkillLibrary

__author__ = "Member B (Skills & Tactical Puzzles)"

VALID_ROUTER_MODES = ("dynamic", "all", "none")

# Four Gomoku line directions: horizontal, vertical, main diagonal (\), anti-diagonal (/)
_DIRECTIONS: Tuple[Tuple[int, int], ...] = ((1, 0), (0, 1), (1, 1), (1, -1))
_DIAGONAL_DIRECTIONS: Tuple[Tuple[int, int], ...] = ((1, 1), (1, -1))


def _detect_board_patterns(ctx: BoardContext) -> Tuple[bool, bool]:
    """Scan the board matrix for diagonal pressure and jump-threat structures.

    扫描棋盘矩阵，检测是否存在：
    1. `has_diagonal_pressure`：主/副对角线上出现同色 >=2 子的近距离连势；
    2. `has_jump_pattern`：任一方向上存在形如 `X . X X` / `X X . X` / `X . X . X` 的隔空跳型。
    """
    matrix = ctx.board_matrix
    if not matrix:
        return False, False
    size = len(matrix)
    has_diagonal_pressure = False
    has_jump_pattern = False

    # Scan diagonal pressure (at least 2 same-color stones within a 4-cell diagonal window with open space)
    for dx, dy in _DIAGONAL_DIRECTIONS:
        for x in range(size):
            for y in range(size):
                end_x = x + 3 * dx
                end_y = y + 3 * dy
                if not (0 <= end_x < size and 0 <= end_y < size):
                    continue
                window = [matrix[x + k * dx][y + k * dy] for k in range(4)]
                if window.count(1) >= 2 and window.count(-1) == 0 and window.count(0) >= 1:
                    has_diagonal_pressure = True
                    break
                if window.count(-1) >= 2 and window.count(1) == 0 and window.count(0) >= 1:
                    has_diagonal_pressure = True
                    break
            if has_diagonal_pressure:
                break
        if has_diagonal_pressure:
            break

    # Scan jump patterns (e.g., [c, 0, c, c], [c, c, 0, c], [c, 0, c, 0, c], [c, c, 0, c, c])
    for dx, dy in _DIRECTIONS:
        for x in range(size):
            for y in range(size):
                end4_x = x + 3 * dx
                end4_y = y + 3 * dy
                if 0 <= end4_x < size and 0 <= end4_y < size:
                    w4 = [matrix[x + k * dx][y + k * dy] for k in range(4)]
                    for color in (1, -1):
                        if w4 == [color, 0, color, color] or w4 == [color, color, 0, color]:
                            has_jump_pattern = True
                            break
                if has_jump_pattern:
                    break
                end5_x = x + 4 * dx
                end5_y = y + 4 * dy
                if 0 <= end5_x < size and 0 <= end5_y < size:
                    w5 = [matrix[x + k * dx][y + k * dy] for k in range(5)]
                    for color in (1, -1):
                        if w5 == [color, 0, color, 0, color]:
                            has_jump_pattern = True
                            break
                if has_jump_pattern:
                    break
            if has_jump_pattern:
                break
        if has_jump_pattern:
            break

    return has_diagonal_pressure, has_jump_pattern


def _extract_active_signals(ctx: BoardContext) -> Dict[str, float]:
    """Convert BoardContext & ThreatSummary into weighted routing signal tags.

    将 BoardContext 与 ThreatSummary 映射为带权重的上下文触发标签。
    """
    threats = ctx.threats
    move_count = len(ctx.moves)
    phase = (threats.phase or "midgame").strip().lower()
    signals: Dict[str, float] = {}

    def bump(tag: str, weight: float) -> None:
        if weight > signals.get(tag, 0.0):
            signals[tag] = weight

    has_opp_critical = bool(
        threats.opp_win_moves
        or threats.opp_open_fours
        or threats.opp_rush_fours
        or threats.opp_open_threes
    )
    has_my_attack = bool(
        threats.my_win_moves
        or threats.my_open_fours
        or threats.my_rush_fours
        or threats.my_fork_points
        or threats.my_open_threes
    )

    # 1. Urgent defense signals
    if threats.opp_win_moves:
        bump("opp_win_moves", 95.0)
        bump("urgent_defense", 60.0)
    if threats.opp_open_fours:
        bump("opp_open_fours", 85.0)
        bump("urgent_defense", 55.0)
    if threats.opp_rush_fours:
        bump("opp_rush_fours", 55.0)
        bump("urgent_defense", 45.0)
    if threats.opp_open_threes:
        bump("opp_open_threes", 46.0)
        bump("urgent_defense", 40.0)
    if threats.opp_fork_points:
        bump("opp_fork_points", 42.0)
        bump("urgent_defense", 32.0)
    if phase == "urgent_defense":
        bump("urgent_defense", 42.0)

    # 2. Attack / VCF / Fork signals
    if threats.my_win_moves:
        bump("my_win_moves", 62.0)
        bump("vcf", 50.0)
        bump("attack", 40.0)
    if threats.my_open_fours:
        bump("my_open_fours", 58.0)
        bump("vcf", 48.0)
        bump("attack", 38.0)
    if threats.my_fork_points:
        bump("my_fork_points", 56.0)
        bump("attack", 40.0)
    if threats.my_rush_fours:
        bump("my_rush_fours", 48.0)
        bump("vcf", 44.0)
        bump("attack", 32.0)
    if threats.my_open_threes:
        bump("my_open_threes", 38.0)
        bump("attack", 28.0)
    if phase == "attack":
        bump("attack", 36.0)

    # 3. Opening signals (yield to urgent_defense if an immediate tactical threat appears early)
    if phase == "opening" or move_count <= 8:
        if not has_opp_critical and not threats.my_win_moves and not threats.my_fork_points:
            bump("opening", 60.0)
            bump("early_game", 45.0)
            if move_count <= 8:
                bump("move_le_8", 40.0)
        else:
            bump("opening", 12.0)

    # 4. Diagonal & jump-threat awareness signals
    has_diagonal, has_jump = _detect_board_patterns(ctx)
    if has_jump:
        bump("jump_threat", 34.0)
    if has_diagonal:
        bump("diagonal", 28.0)

    # 5. Midgame & tempo control signals
    if phase == "midgame" and move_count > 8:
        bump("midgame", 26.0)
        bump("tempo", 34.0)
    if not has_opp_critical and not has_my_attack and move_count > 8:
        bump("balanced", 38.0)
        bump("tempo", 36.0)

    return signals


def _format_skills_for_prompt(skills: List[SkillDoc]) -> str:
    """Format selected SkillDocs into a compact prompt section."""
    if not skills:
        return ""
    blocks: List[str] = ["## 动态激活战术技能（Active Tactical Skills）"]
    for doc in skills:
        blocks.append(f"### [{doc.skill_id} v{doc.version}] {doc.title}\n{doc.content.strip()}")
    return "\n\n".join(blocks)


class SkillRouter:
    """Routes board context to relevant tactical skill cards.

    技能路由器：
    - `mode="dynamic"`：按上下文信号动态打分，仅注入 Top-`max_skills` 技能卡（默认 2 张），
      在保持高战术命中率的同时严格控制 Prompt Token 消耗；
    - `mode="all"`：注入全部技能卡（用于消融实验对比 Prompt 膨胀与注意力稀释）；
    - `mode="none"`：不注入任何技能卡（用于无技能基线消融）。
    """

    def __init__(
        self,
        library: Optional[SkillLibrary] = None,
        mode: str = "dynamic",
        max_skills: int = 2,
        *,
        allow_general_checks: bool = False,
        enable_candidate_checks: bool = True,
    ) -> None:
        if mode not in VALID_ROUTER_MODES:
            raise ValueError(f"Invalid router mode {mode!r}; expected one of {VALID_ROUTER_MODES}")
        if max_skills < 0:
            raise ValueError(f"max_skills must be >= 0, got {max_skills}")
        self.library: SkillLibrary = library if library is not None else SkillLibrary()
        self.mode: str = mode
        self.max_skills: int = max_skills
        self.allow_general_checks: bool = bool(allow_general_checks)
        self.enable_candidate_checks: bool = bool(enable_candidate_checks)

    def route(
        self,
        ctx: BoardContext,
        objective: str = "",
        *,
        allow_general_checks: Optional[bool] = None,
    ) -> SkillInjection:
        """Select skills for `ctx` and build a `SkillInjection` payload."""
        if self.mode == "none" or self.max_skills == 0:
            return SkillInjection(
                selected_ids=[],
                prompt_text="",
                routing_reason=f"mode={self.mode}, max_skills={self.max_skills}: skill injection disabled",
            )

        all_skills = self.library.list_skills()
        if not all_skills:
            return SkillInjection(
                selected_ids=[],
                prompt_text="",
                routing_reason=f"mode={self.mode}: skill library is empty",
            )

        goal = objective.casefold()
        target_check = ""
        if "diagonal" in goal and "open three" in goal:
            target_check = "check_diagonal_lines"
        elif "fork threat" in goal and "open three" in goal:
            target_check = "check_counterplay"

        effective_general_checks = (
            self.allow_general_checks
            if allow_general_checks is None
            else bool(allow_general_checks)
        )

        def checks(skills):
            if not self.enable_candidate_checks:
                return []
            available = {tag for s in skills for tag in s.triggers}
            if target_check:
                return [target_check] if target_check in available else []
            if objective and not effective_general_checks:
                return []
            wanted = []
            if "check_diagonal_lines" in available and ctx.threats.my_open_threes:
                wanted.append("check_diagonal_lines")
            if "check_counterplay" in available and ctx.threats.opp_fork_points and ctx.threats.my_open_threes:
                wanted.append("check_counterplay")
            return wanted

        if self.mode == "all":
            selected = list(all_skills)
            return SkillInjection(
                selected_ids=[s.skill_id for s in selected],
                prompt_text=_format_skills_for_prompt(selected),
                routing_reason=f"mode=all: injected all {len(selected)} skills",
                candidate_checks=checks(selected),
            )

        # Dynamic context-aware scoring
        active_signals = _extract_active_signals(ctx)
        if target_check:
            active_signals[target_check] = 250.0
        elif (not objective or effective_general_checks) and ctx.threats.opp_fork_points and ctx.threats.my_open_threes:
            active_signals["check_counterplay"] = 125.0
        scored: List[Tuple[float, int, SkillDoc, List[str]]] = []
        for skill in all_skills:
            score, matched = self._score_skill(skill, active_signals)
            scored.append((score, skill.priority, skill, matched))

        scored.sort(key=lambda item: (-item[0], -item[1], item[2].skill_id))
        chosen_tuples = scored[: self.max_skills]
        selected = [item[2] for item in chosen_tuples]

        details = [
            f"{item[2].skill_id}({item[0]:.1f}:{'+'.join(item[3]) or 'priority'})"
            for item in chosen_tuples
        ]
        phase = ctx.threats.phase if ctx.threats else "unknown"
        reason = f"mode=dynamic, phase={phase}, moves={len(ctx.moves)} -> " + ", ".join(details)

        return SkillInjection(
            selected_ids=[s.skill_id for s in selected],
            prompt_text=_format_skills_for_prompt(selected),
            routing_reason=reason,
            candidate_checks=checks(selected),
        )

    def route_for_objective(
        self,
        ctx: BoardContext,
        objective: str,
        *,
        allow_general_checks: Optional[bool] = None,
    ) -> SkillInjection:
        return self.route(ctx, objective=objective, allow_general_checks=allow_general_checks)

    @staticmethod
    def _score_skill(skill: SkillDoc, active_signals: Dict[str, float]) -> Tuple[float, List[str]]:
        matched: List[str] = []
        score = 0.0
        seen = set()
        for trig in skill.triggers:
            key = trig.strip().lower()
            if key in seen:
                continue
            seen.add(key)
            if key in active_signals:
                score += active_signals[key]
                matched.append(key)
        # Small priority tie-breaker (max +15.0 for priority=100) so context match dominates
        score += skill.priority * 0.15
        return score, matched
