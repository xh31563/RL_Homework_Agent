"""Render transferred lessons from relative actions, never stale source coordinates.

Author: Member C / memory enhancement. Legacy free text remains in the store for
provenance; coordinate-bearing text is not reused as a current-board instruction.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from src.common.schemas import MemoryCase

_SPATIAL_TEXT = re.compile(r"\b[A-O](?:1[0-5]|[1-9])\b|horizontal|vertical|left|right|above|below", re.I)
_LESSONS = (
    ("missed_win", "missed an immediate winning move", "Check immediate wins before other plans."),
    ("missed_block_four", "left an opponent immediate winning point", "Block the immediate threat unless you can win now."),
    ("missed_block_open_three", "left an opponent open-three continuation", "Compare defensive continuations and forcing counterattacks in all four directions."),
    ("missed_block_fork", "left an opponent double-threat intersection", "Check every remaining fork point, not only the historical one."),
    ("missed_open_four", "missed an open-four opportunity", "Compare forcing attacks against the opponent's current threats."),
    ("missed_fork", "missed a double-threat opportunity", "Verify the fork and the opponent's faster replies before committing."),
    ("heuristic_drop", "lost tactical initiative", "Recheck both sides' threats before following the historical alternative."),
)


def render_lesson(case: MemoryCase, bad: Optional[str], better: Optional[str]) -> Tuple[str, str]:
    for tag, failure, rule in _LESSONS:
        if tag in case.threat_tags:
            action = "The analogous historical choice"
            if bad:
                action += " (mapped to " + bad + ")"
            reason = action + " " + failure + "."
            if better:
                reason += " The historical alternative maps to " + better + "."
            return reason, rule
    # Unstructured legacy prose may mention old absolute coordinates or axes.
    # Do not guess at how to rewrite its spatial claims under an arbitrary D4.
    reason = case.failure_reason
    rule = case.lesson_rule
    if _SPATIAL_TEXT.search(reason):
        reason = "A similar historical position contained a tactical mistake; use only the mapped actions above."
    if _SPATIAL_TEXT.search(rule):
        rule = "Verify the transferred alternative against the current board before using it."
    return reason, rule
