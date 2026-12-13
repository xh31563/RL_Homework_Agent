"""Skill Evolver: Diagnoses recurring blunders/puzzle misses and proposes targeted Skill edits.

支持双模式：
1. 在线 LLM 反思模式（调用 `llm_client.chat_json(..., use_reflect_model=True)`）
2. 离线确定性 Mock 模式（零网络调用，基于失败题型与 D4 失误标签精准生成候选规则与 Unified Diff）
"""
from __future__ import annotations

import difflib
from typing import Any, Dict, List, Optional

from src.common.schemas import SkillDoc

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

_CATEGORY_TO_SKILL: Dict[str, str] = {
    "diagonal_defense": "diagonal_awareness",
    "jump_threat_defense": "urgent_defense",
    "fork_creation": "fork_attack",
    "counter_attack_vs_defense": "vcf_probe",
    "midgame_tempo": "tempo_control",
    "opening": "opening_center",
}

_EXACT_TAG_TO_SKILL: Dict[str, str] = {
    # Member C BlunderCritic exact threat_tags
    "missed_block_four": "urgent_defense",
    "missed_block_open_three": "urgent_defense",
    "missed_block_fork": "urgent_defense",
    "urgent_defense": "urgent_defense",
    "forced_loss_endgame": "urgent_defense",
    "missed_fork": "fork_attack",
    "missed_win": "vcf_probe",
    "missed_open_four": "vcf_probe",
    "attack": "vcf_probe",
    "heuristic_drop": "tempo_control",
    "diagonal_defense": "diagonal_awareness",
    "diagonal_open_three": "diagonal_awareness",
    "opening": "opening_center",
}

_TAG_TO_SKILL: Dict[str, str] = {
    "missed_block": "urgent_defense",
    "urgent_defense": "urgent_defense",
    "forced_loss": "urgent_defense",
    "opp_win": "urgent_defense",
    "opp_open_four": "urgent_defense",
    "opp_fork": "urgent_defense",
    "opp_open_three": "urgent_defense",
    "diagonal": "diagonal_awareness",
    "missed_fork": "fork_attack",
    "my_fork": "fork_attack",
    "fork": "fork_attack",
    "missed_win": "vcf_probe",
    "missed_open_four": "vcf_probe",
    "vcf": "vcf_probe",
    "attack": "vcf_probe",
    "heuristic_drop": "tempo_control",
    "tempo": "tempo_control",
    "midgame": "tempo_control",
    "opening": "opening_center",
}


def _bump_version(version: str) -> str:
    """Increment semantic minor version (e.g. '1.0' -> '1.1', '1.9' -> '1.10')."""
    parts = (version or "1.0").strip().split(".")
    if len(parts) >= 2 and parts[-1].isdigit():
        parts[-1] = str(int(parts[-1]) + 1)
        return ".".join(parts)
    return f"{version}.1"


def compute_unified_diff(old_text: str, new_text: str, label: str = "skill.md") -> str:
    """Return a readable unified diff string between old and new skill markdown bodies."""
    diff_lines = difflib.unified_diff(
        old_text.splitlines(),
        new_text.splitlines(),
        fromfile=f"a/{label}",
        tofile=f"b/{label}",
        lineterm="",
    )
    return "\n".join(diff_lines)


class SkillEvolver:
    """Proposes targeted, hypothesis-driven edits to one Skill markdown document at a time."""

    def __init__(self, llm_client: Optional[Any], skill_library: Any) -> None:
        self.llm_client = llm_client
        self.skill_library = skill_library

    def _select_target_skill(
        self,
        failure_summary: Dict[str, Any],
        failed_puzzles: List[Dict[str, Any]],
        rejected_history: Optional[List[Dict[str, Any]]] = None,
    ) -> SkillDoc:
        """Select the most relevant SkillDoc based on failed puzzle categories and memory tags."""
        skills = self.skill_library.list_skills()
        if not skills:
            raise ValueError("SkillLibrary contains no loaded skills to evolve.")
        skill_map = {s.skill_id: s for s in skills}

        # Tally votes per skill_id from failed puzzles and memory threat tags
        votes: Dict[str, int] = {s.skill_id: 0 for s in skills}
        for fp in failed_puzzles:
            cat = str(fp.get("category", "")).strip()
            mapped = _CATEGORY_TO_SKILL.get(cat)
            if mapped and mapped in votes:
                votes[mapped] += 3

        for item in failure_summary.get("top_threat_tags", []):
            tag = str(item.get("tag", "")).strip().lower()
            cnt = int(item.get("count", 1))
            exact_sid = _EXACT_TAG_TO_SKILL.get(tag)
            if exact_sid and exact_sid in votes:
                votes[exact_sid] += cnt * 2
                continue
            for key, sid in _TAG_TO_SKILL.items():
                if key in tag and sid in votes:
                    votes[sid] += cnt * 2
                    break

        # Mild penalty for skills that were just rejected in the previous generation so we explore broadly
        if rejected_history:
            for rej in rejected_history[-2:]:
                sid = rej.get("skill_id")
                if sid in votes:
                    votes[sid] = max(0, votes[sid] - 2)

        ranked = sorted(skills, key=lambda s: (votes.get(s.skill_id, 0), s.priority), reverse=True)
        return ranked[0]

    def _mock_propose(
        self,
        target: SkillDoc,
        failure_summary: Dict[str, Any],
        failed_puzzles: List[Dict[str, Any]],
        generation: int,
    ) -> Dict[str, Any]:
        """Deterministic offline proposal generator for unit tests and mock-mode demos."""
        cat_counts: Dict[str, int] = {}
        sample_ids: List[str] = []
        for fp in failed_puzzles:
            c = str(fp.get("category", "tactical"))
            cat_counts[c] = cat_counts.get(c, 0) + 1
            if len(sample_ids) < 3 and fp.get("puzzle_id"):
                sample_ids.append(str(fp["puzzle_id"]))

        top_cat = max(cat_counts.items(), key=lambda kv: kv[1])[0] if cat_counts else "general_tactics"
        recent_lessons = failure_summary.get("recent_lessons", [])
        lesson_hint = ""
        if recent_lessons:
            lesson_hint = str(recent_lessons[0].get("lesson_rule", "")).strip()

        extra_rule = (
            f"\n\n### RSI Refinement (Gen {generation} — {top_cat})\n"
            f"- Before finalizing any candidate move, verify all 4 ray axes (horizontal, vertical, both diagonals) "
            f"for hidden jump-three (`X.XX`) and fork intersections flagged in cases {', '.join(sample_ids) or 'recent games'}.\n"
        )
        if lesson_hint:
            extra_rule += f"- Historical Blunder Guard: {lesson_hint}\n"

        old_content = target.content.rstrip()
        new_content = old_content + extra_rule
        new_version = _bump_version(target.version)
        diff_text = compute_unified_diff(old_content, new_content, f"{target.skill_id}.md")
        hypothesis = (
            f"Targeting `{target.skill_id}` to address {len(failed_puzzles)} missed puzzle(s) "
            f"(primary category: {top_cat}) and {failure_summary.get('total_cases', 0)} episodic blunder case(s) "
            f"by adding an explicit 4-axis verification & historical blunder guard checklist."
        )
        return {
            "skill_id": target.skill_id,
            "old_version": target.version,
            "new_version": new_version,
            "hypothesis": hypothesis,
            "new_content": new_content,
            "diff_summary": diff_text,
            "mode": "offline_deterministic",
        }

    def propose_mutation(
        self,
        failure_summary: Dict[str, Any],
        failed_puzzles: List[Dict[str, Any]],
        generation: int = 1,
        rejected_history: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Propose a targeted edit to a single Skill `.md` file.

        Returns a proposal dict containing:
            `skill_id`, `old_version`, `new_version`, `hypothesis`, `new_content`, `diff_summary`, `mode`.
        """
        target = self._select_target_skill(failure_summary, failed_puzzles, rejected_history)

        use_mock = self.llm_client is None or bool(getattr(self.llm_client, "mock_mode", False))
        if use_mock:
            return self._mock_propose(target, failure_summary, failed_puzzles, generation)

        # Build concise reflection prompt for the LLM reflect model
        skills_overview = "\n".join(
            f"- `{s.skill_id}` (v{s.version}, priority={s.priority}, triggers={s.triggers}): {s.title}"
            for s in self.skill_library.list_skills()
        )
        failed_preview = "\n".join(
            f"- {fp.get('puzzle_id')} [{fp.get('category')}]: predicted={fp.get('predicted_move')}, "
            f"best={fp.get('best_moves')}, desc={fp.get('description', '')}"
            for fp in failed_puzzles[:8]
        ) or "(No failed puzzles)"

        rej_preview = ""
        if rejected_history:
            rej_lines = [
                f"- Gen {r.get('generation')} ({r.get('skill_id')}): delta={r.get('delta')}, "
                f"hypothesis={r.get('hypothesis', '')[:120]}"
                for r in rejected_history[-4:]
            ]
            rej_preview = "\nPreviously REJECTED edits (do NOT repeat these):\n" + "\n".join(rej_lines)

        system_prompt = (
            "You are a Gomoku Agent Harness Skill Engineer running a Gated Recursive Self-Improvement (RSI) loop.\n"
            "Given failure statistics from episodic memory and missed tactical puzzles, propose ONE focused, "
            "concise improvement to ONE Skill markdown document. Do NOT bloat the skill (>40 lines); keep rules "
            "actionable, concrete, and directly tied to observed errors. Return strictly valid JSON."
        )
        user_prompt = (
            f"Generation: {generation}\n"
            f"Available Skills:\n{skills_overview}\n\n"
            f"Recommended Target Skill: `{target.skill_id}`\n"
            f"Current Content of `{target.skill_id}`:\n```markdown\n{target.content}\n```\n\n"
            f"Episodic Failure Summary:\n{failure_summary.get('summary_text', str(failure_summary))}\n\n"
            f"Sample Failed Puzzles:\n{failed_preview}\n"
            f"{rej_preview}\n\n"
            "Return JSON with keys: skill_id, hypothesis, new_content (full updated markdown body without YAML frontmatter)."
        )
        schema = {
            "type": "object",
            "properties": {
                "skill_id": {"type": "string", "enum": [s.skill_id for s in self.skill_library.list_skills()]},
                "hypothesis": {"type": "string"},
                "new_content": {"type": "string"},
            },
            "required": ["skill_id", "hypothesis", "new_content"],
            "additionalProperties": False,
        }

        try:
            data, _usage = self.llm_client.chat_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                schema=schema,
                use_reflect_model=True,
                temperature=0.2,
            )
            chosen_id = str(data.get("skill_id", target.skill_id)).strip()
            chosen_doc = self.skill_library.get(chosen_id) or target
            new_content = str(data.get("new_content", "")).strip()
            hypothesis = str(data.get("hypothesis", "")).strip()
            if not new_content or new_content == chosen_doc.content.strip():
                return self._mock_propose(chosen_doc, failure_summary, failed_puzzles, generation)
            diff_text = compute_unified_diff(chosen_doc.content, new_content, f"{chosen_doc.skill_id}.md")
            return {
                "skill_id": chosen_doc.skill_id,
                "old_version": chosen_doc.version,
                "new_version": _bump_version(chosen_doc.version),
                "hypothesis": hypothesis or f"LLM-guided refinement for {chosen_doc.skill_id}.",
                "new_content": new_content,
                "diff_summary": diff_text,
                "mode": "llm_reflect",
            }
        except Exception:
            return self._mock_propose(target, failure_summary, failed_puzzles, generation)

    def apply_proposal(self, proposal: Dict[str, Any]) -> SkillDoc:
        """Persist a proposed Skill mutation into the SkillLibrary."""
        return self.skill_library.save_skill_content(
            skill_id=proposal["skill_id"],
            new_content=proposal["new_content"],
            new_version=proposal.get("new_version"),
        )
