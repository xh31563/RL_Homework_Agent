"""Retrieve conditional principles when exact spatial episodes do not transfer.

Inspired by ReasoningBank's separation of reusable reasoning units from raw
episodes. This is symbolic condition retrieval, not a geometrical case match.
Author: Member C / memory enhancement.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Tuple

from src.common.schemas import BoardContext, MemoryCase, MemoryHint
from src.memory.rendering import render_lesson

# Primary tactical conditions only. A generic phase label is not enough.
_CONDITIONS = (
    ("missed_win", "my_win_moves", "Own immediate wins", 100),
    ("missed_block_four", "opp_win_moves", "Opponent immediate wins", 95),
    ("missed_block_fork", "opp_fork_points", "Opponent fork creation points", 85),
    ("missed_block_open_three", "opp_open_fours", "Opponent open-four creation points", 80),
    ("missed_open_four", "my_open_fours", "Own open-four creation points", 75),
    ("missed_fork", "my_fork_points", "Own fork creation points", 70),
)


def conditional_lessons(ctx: BoardContext, cases: List[MemoryCase], top_k: int = 2) -> Tuple[MemoryHint, Dict[str, Any]]:
    groups = defaultdict(list)
    for case in cases:
        for tag, _, _, _ in _CONDITIONS:
            if tag in case.threat_tags:
                groups[tag].append(case)
    options = []
    for tag, attribute, title, priority in _CONDITIONS:
        current = getattr(ctx.threats, attribute)
        examples = groups.get(tag, [])
        if not current or not examples:
            continue
        if ctx.threats.my_win_moves and tag != "missed_win":
            continue
        # Repeated cases from one game count as one support source.
        sources = sorted({case.game_id for case in examples})
        if len(sources) < 2:
            continue
        examples = sorted(examples, key=lambda case: (case.game_id, case.turn, case.case_id))
        representative = examples[0]
        rule = render_lesson(representative, None, None)[1]
        options.append((priority, len(sources), tag, title, list(current), representative, sources, rule))
    options.sort(key=lambda item: (-item[0], -item[1], item[2]))
    selected = options[:max(0, top_k)]
    if not selected:
        return MemoryHint(), {"retrieval_kind": "none", "conditional_groups": 0}
    blocks = [
        "[Conditional historical lessons: no geometric case match]",
        "These principles summarize independent training games. Only the listed current threat conditions are checked. "
        "No historical coordinate or historical action is transferred, and no move is proved safe. "
        "Respect the current objective and compare your own forcing attack before committing to defense.",
    ]
    matched, warnings, evidence = [], [], []
    for _, count, tag, title, points, case, sources, rule in selected:
        allowed = set(ctx.candidates)
        visible = [point for point in points if point in allowed] if allowed else points
        current_facts = title + ": " + ", ".join(visible[:8])
        matched.append(case.case_id)
        warnings.append("CONDITIONAL " + tag + ": " + current_facts + "; " + rule)
        blocks.append("- " + tag + " | independent source games=" + str(count) + " | " + current_facts + ". " + rule)
        evidence.append({"tag": tag, "representative_case_id": case.case_id,
                         "source_game_ids": sources, "current_points": visible,
                         "verification": "condition_present_only_not_action_validation"})
    return MemoryHint(matched, warnings, "\n".join(blocks)), {
        "retrieval_kind": "conditional_lesson", "conditional_groups": len(selected), "evidence": evidence,
    }
