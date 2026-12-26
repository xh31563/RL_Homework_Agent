"""Member A independent tactical benchmarks and reference solvers.

Ensure sibling helper modules (`reference_solver`, `reference_v2`) resolve cleanly
both when invoked as standalone scripts and via `python -m benchmarks.member_a.*`.
"""
from __future__ import annotations

from pathlib import Path
import sys

_PACKAGE_DIR = str(Path(__file__).resolve().parent)
if _PACKAGE_DIR not in sys.path:
    sys.path.insert(0, _PACKAGE_DIR)
