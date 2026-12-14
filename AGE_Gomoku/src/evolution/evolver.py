"""Skill Evolver: Diagnoses recurring blunders/puzzle misses and proposes targeted Skill edits.

支持双模式：
1. 在线 LLM 反思模式（调用 `llm_client.chat_json(..., use_reflect_model=True)`）
2. 离线确定性 Mock 模式（零网络调用，基于失败题型与 D4 失误标签精准生成候选规则与 Unified Diff）
"""
from __future__ import annotations

import difflib
import json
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
    "diagonal_pressure": "diagonal_awareness",
    "urgent_defense": "urgent_defense",
    "double_three": "fork_attack",
    "tempo_counterplay": "tempo_control",
    "forcing_four": "vcf_probe",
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


def describe_development_miss(row: Dict[str, Any], target_id: Optional[str] = None) -> Dict[str, Any]:
    """Extract observed evidence without attributing every miss to a Skill."""
    category = row.get("category")
    active = list(row.get("active_skills") or [])
    relevant = target_id or _CATEGORY_TO_SKILL.get(category)
    original = row.get("model_selected_move")
    final = row.get("final_move") or row.get("predicted_move")
    forcing_guard = row.get("forcing_guard_move")
    safety_retry = bool(row.get("safety_retried"))
    if row.get("fast_path") or row.get("decision_path") == "fast_path":
        diagnosis = "fast_path"
    elif forcing_guard or safety_retry:
        diagnosis = "guard_intervention"
    elif relevant and relevant not in active:
        diagnosis = "relevant_skill_not_loaded"
    elif original and active and original == final:
        diagnosis = "model_miss_with_skill_loaded"
    else:
        diagnosis = "insufficient_trace"
    return {
        "puzzle_id": row["puzzle_id"],
        "category": category,
        "objective": row.get("objective"),
        "description": row.get("description"),
        "moves": row.get("moves"),
        "side_to_move": row.get("side_to_move"),
        "best_moves": row.get("best_moves"),
        "active_skills": active,
        "relevant_skill": relevant,
        "model_proposed_moves": row.get("model_proposed_moves") or row.get("proposed_moves"),
        "simulation_table": row.get("simulation_table"),
        "model_selected_move": original,
        "final_move": final,
        "forcing_guard_move": forcing_guard,
        "safety_retried": safety_retry,
        "safety_reason": row.get("safety_reason"),
        "diagnosis": diagnosis,
    }


class SkillEvolver:
    """Proposes targeted, hypothesis-driven edits to one Skill markdown document at a time."""

    def __init__(self, llm_client: Optional[Any], skill_library: Any, target_id: Optional[str] = None) -> None:
        self.llm_client = llm_client
        self.skill_library = skill_library
        self.target_id = target_id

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

        if self.target_id is not None:
            return skill_map[self.target_id]

        # Tally votes per skill_id from failed puzzles and memory threat tags
        votes: Dict[str, int] = {s.skill_id: 0 for s in skills}
        for fp in failed_puzzles:
            cat = str(fp.get("category", "")).strip()
            mapped = _CATEGORY_TO_SKILL.get(cat)
            if mapped and mapped in votes:
                votes[mapped] += 3
            elif fp.get("diagnosis") == "model_miss_with_skill_loaded":
                for skill_id in fp["active_skills"]:
                    if skill_id in votes:
                        votes[skill_id] += 1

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

        Real proposals replace one exact span of a single Skill body. An explicit
        skip or invalid response carries evidence without producing a candidate.
        """
        use_mock = self.llm_client is None or bool(getattr(self.llm_client, "mock_mode", False))
        if use_mock:
            target = self._select_target_skill(failure_summary, failed_puzzles, rejected_history)
            return self._mock_propose(target, failure_summary, failed_puzzles, generation)

        actionable = [
            evidence for evidence in (describe_development_miss(row, self.target_id) for row in failed_puzzles)
            if evidence["diagnosis"] == "model_miss_with_skill_loaded"
        ]
        lessons = {
            f"memory:{item['case_id']}": item
            for item in failure_summary.get("recent_lessons", [])
            if item.get("case_id") and (item.get("failure_reason") or item.get("lesson_rule"))
        }
        if not actionable and not lessons:
            return {"mode": "no_proposal", "proposal_reason": "No actionable development miss or documented memory lesson."}

        # Choose a card supported by the observed development misses where possible.
        target = self._select_target_skill({} if actionable else failure_summary, actionable)
        examples = {
            row["puzzle_id"]: row for row in actionable if target.skill_id in row["active_skills"]
        }
        examples = dict(list(examples.items())[:6])
        allowed_ids = list(examples) + list(lessons)
        system_prompt = (
            "Propose one testable, general Gomoku rule change to the specified Skill body. "
            "Cite the development or memory evidence that supports the change. "
            "Copy a fragment from one existing Markdown line verbatim and supply a single-line replacement. "
            "Do not reproduce case IDs or answer coordinates in the rule, or edit card metadata. "
            "Return exactly one JSON object."
        )
        user_prompt = (
            f"Generation: {generation}\nTarget Skill: {target.skill_id}\n"
            f"Current Skill body:\n{target.content}\n\n"
            f"Development evidence by ID:\n{json.dumps(examples, ensure_ascii=False)}\n\n"
            f"Recent memory lessons by ID:\n{json.dumps(lessons, ensure_ascii=False)}\n\n"
            "Use exactly these five JSON keys at the top level, with no wrapper or additional fields:\n"
            '{"skill_id":"<target ID>","evidence_ids":["<supporting ID>"],'
            '"hypothesis":"<reason>","old_fragment":"<verbatim text>","new_fragment":"<replacement>"}'
        )
        fields = ("skill_id", "evidence_ids", "hypothesis", "old_fragment", "new_fragment")
        schema = {
            "type": "object",
            "properties": {
                "skill_id": {"type": "string", "enum": [target.skill_id]},
                "evidence_ids": {"type": "array", "items": {"type": "string", "enum": allowed_ids}},
                "hypothesis": {"type": "string"},
                "old_fragment": {"type": "string"},
                "new_fragment": {"type": "string"},
            },
            "required": list(fields),
            "additionalProperties": False,
        }
        data, usage = self.llm_client.chat_json(
            system_prompt=system_prompt, user_prompt=user_prompt, schema=schema,
            use_reflect_model=True, temperature=0.2,
        )
        proposal = {
            "skill_id": target.skill_id,
            "old_version": target.version,
            "proposal_model": usage.get("model") or getattr(self.llm_client, "reflect_model", None)
            or getattr(self.llm_client, "model", None),
            "proposal_token_usage": usage,
            "available_evidence_ids": allowed_ids,
        }
        try:
            if not isinstance(data, dict):
                raise ValueError(f"Expected a JSON object, received {type(data).__name__}.")
            if set(data) != set(fields):
                missing = sorted(set(fields) - set(data))
                unexpected = sorted(set(data) - set(fields))
                raise ValueError(f"Invalid patch fields: missing={missing}, unexpected={unexpected}.")
            if data["skill_id"] != target.skill_id:
                raise ValueError("Patch targeted a different Skill.")
            evidence_ids = data["evidence_ids"]
            if not isinstance(evidence_ids, list) or not evidence_ids or any(
                not isinstance(item, str) or item not in allowed_ids for item in evidence_ids
            ):
                raise ValueError("Patch cited missing or unknown evidence IDs.")
            old = data["old_fragment"]
            new = data["new_fragment"]
            hypothesis = data["hypothesis"]
            if any(not isinstance(value, str) or not value.strip() for value in (old, new, hypothesis)):
                raise ValueError("Both patch fragments and the hypothesis must be non-empty text.")
            if any(fragment.splitlines() != [fragment] for fragment in (old, new)):
                raise ValueError("An RSI patch must stay within one Markdown line.")
            start = target.content.find(old)
            if start < 0 or target.content.find(old, start + 1) != -1:
                raise ValueError("The old fragment must match the Skill body exactly once.")
            new_content = target.content.replace(old, new, 1).strip()
            if not new_content or new_content == target.content.strip():
                raise ValueError("The patch made no effective change.")
        except ValueError as exc:
            return {**proposal, "mode": "invalid_proposal", "proposal_reason": str(exc)}
        return {
            **proposal,
            "mode": "llm_reflect",
            "evidence_ids": evidence_ids,
            "hypothesis": hypothesis.strip(),
            "new_version": _bump_version(target.version),
            "new_content": new_content,
            "diff_summary": compute_unified_diff(target.content, new_content, f"{target.skill_id}.md"),
        }

    def apply_proposal(self, proposal: Dict[str, Any]) -> SkillDoc:
        """Persist a proposed Skill mutation into the SkillLibrary."""
        return self.skill_library.save_skill_content(
            skill_id=proposal["skill_id"],
            new_content=proposal["new_content"],
            new_version=proposal.get("new_version"),
        )
