"""Dynamic Skill Library and Context-Aware Skill Router package.

动态技能库与上下文路由包，对外暴露 `SkillLibrary` 与 `SkillRouter`。
"""
from __future__ import annotations

from src.skills.loader import SkillLibrary, format_skill_markdown, parse_skill_markdown
from src.skills.router import SkillRouter, VALID_ROUTER_MODES

__author__ = "Member B (Skills & Tactical Puzzles)"

__all__ = [
    "SkillLibrary",
    "SkillRouter",
    "VALID_ROUTER_MODES",
    "parse_skill_markdown",
    "format_skill_markdown",
]
