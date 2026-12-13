"""Interactive HTML Replay Visualization package for AGE-Gomoku.

Provides self-contained single-file HTML board replay generation without any
external CDN or third-party dependencies.
"""
from __future__ import annotations

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

from .html_replay import export_game_html

__all__ = ["export_game_html"]
