"""Frozen shared data contracts for AGE-Gomoku Agent Harness.

All four modules (Core/A, Skills/B, Memory/C, Evolution+Arena+Viz/D) depend
strictly on these dataclasses so they can be developed and tested in parallel.
Compatible with Python 3.9+ standard library only.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

__author__ = "Team Shared Contract (A/B/C/D)"


@dataclass
class ThreatSummary:
    my_win_moves: List[str] = field(default_factory=list)
    opp_win_moves: List[str] = field(default_factory=list)
    my_open_fours: List[str] = field(default_factory=list)
    opp_open_fours: List[str] = field(default_factory=list)
    my_rush_fours: List[str] = field(default_factory=list)
    opp_rush_fours: List[str] = field(default_factory=list)
    my_open_threes: List[str] = field(default_factory=list)
    opp_open_threes: List[str] = field(default_factory=list)
    my_fork_points: List[str] = field(default_factory=list)
    opp_fork_points: List[str] = field(default_factory=list)
    phase: str = "midgame"  # opening | urgent_defense | attack | midgame
    heuristic_score: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BoardContext:
    board_size: int
    board_matrix: List[List[int]]          # [x][y]: 1=Black(X), -1=White(O), 0=Empty
    moves: List[Tuple[int, int]]           # Chronological (x, y) moves
    side: int                              # 1 (Black/X) or -1 (White/O)
    last_move: Optional[str]
    candidates: List[str]                  # Full legal candidate pool
    focus_candidates: List[str]            # Prioritized top-K candidates
    board_ascii: str
    ray_views: str
    threats: ThreatSummary

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SkillDoc:
    skill_id: str
    title: str
    version: str = "1.0"
    triggers: List[str] = field(default_factory=list)
    priority: int = 50
    content: str = ""
    file_path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SkillInjection:
    selected_ids: List[str] = field(default_factory=list)
    prompt_text: str = ""
    routing_reason: str = ""
    candidate_checks: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MemoryCase:
    case_id: str
    game_id: str
    turn: int
    canonical_key: str
    patch_size: int
    threat_tags: List[str] = field(default_factory=list)
    bad_move_local: Tuple[int, int] = (0, 0)         # (dx, dy) in canonical frame
    better_move_local: Optional[Tuple[int, int]] = None
    failure_reason: str = ""
    lesson_rule: str = ""
    created_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["bad_move_local"] = list(self.bad_move_local)
        if self.better_move_local is not None:
            d["better_move_local"] = list(self.better_move_local)
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MemoryCase":
        bad = tuple(data.get("bad_move_local", (0, 0)))
        better_raw = data.get("better_move_local")
        better = tuple(better_raw) if better_raw is not None else None
        return cls(
            case_id=data["case_id"],
            game_id=data.get("game_id", ""),
            turn=int(data.get("turn", 0)),
            canonical_key=data["canonical_key"],
            patch_size=int(data.get("patch_size", 9)),
            threat_tags=list(data.get("threat_tags", [])),
            bad_move_local=(int(bad[0]), int(bad[1])),
            better_move_local=(int(better[0]), int(better[1])) if better else None,
            failure_reason=data.get("failure_reason", ""),
            lesson_rule=data.get("lesson_rule", ""),
            created_at=data.get("created_at", ""),
        )


@dataclass
class MemoryHint:
    matched_case_ids: List[str] = field(default_factory=list)
    mapped_warnings: List[str] = field(default_factory=list)
    prompt_text: str = ""
    suggested_moves: List[str] = field(default_factory=list)
    plans: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TurnTrace:
    turn: int
    side: str                              # "X" or "O"
    board_ascii: str = ""
    last_opponent_move: Optional[str] = None
    fast_path: Optional[str] = None
    phase: str = "midgame"
    heuristic_score: float = 0.0
    threats_summary: Dict[str, Any] = field(default_factory=dict)
    ray_views: str = ""
    active_skills: List[str] = field(default_factory=list)
    memory_hits: List[str] = field(default_factory=list)
    memory_warnings: List[str] = field(default_factory=list)
    proposed_moves: List[str] = field(default_factory=list)
    simulation_table: Dict[str, Any] = field(default_factory=dict)
    safety_retried: bool = False
    safety_reason: Optional[str] = None
    final_move: str = ""
    rationale: str = ""
    api_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    skill_routing_reason: str = ""
    model_proposed_moves: List[str] = field(default_factory=list)
    model_selected_move: Optional[str] = None
    token_usage_estimated: bool = False
    forcing_proofs: Dict[str, List[str]] = field(default_factory=dict)
    forcing_guard_move: Optional[str] = None
    skill_candidate_checks: List[str] = field(default_factory=list)
    skill_checked_candidates: List[str] = field(default_factory=list)
    baseline_candidates: List[str] = field(default_factory=list)
    memory_added_candidates: List[str] = field(default_factory=list)
    memory_plan_evidence: List[Dict[str, Any]] = field(default_factory=list)
    simulation_budget: Dict[str, Any] = field(default_factory=dict)
    tool_records: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TurnTrace":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class GameRecord:
    game_id: str
    black_agent: str
    white_agent: str
    winner: int                            # 1=Black, -1=White, 0=Draw
    total_moves: int
    moves: List[str] = field(default_factory=list)
    turns: List[TurnTrace] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "game_id": self.game_id,
            "black_agent": self.black_agent,
            "white_agent": self.white_agent,
            "winner": self.winner,
            "total_moves": self.total_moves,
            "moves": list(self.moves),
            "turns": [t.to_dict() for t in self.turns],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GameRecord":
        return cls(
            game_id=data["game_id"],
            black_agent=data.get("black_agent", "black"),
            white_agent=data.get("white_agent", "white"),
            winner=int(data.get("winner", 0)),
            total_moves=int(data.get("total_moves", len(data.get("moves", [])))),
            moves=list(data.get("moves", [])),
            turns=[TurnTrace.from_dict(t) for t in data.get("turns", [])],
            metadata=dict(data.get("metadata", {})),
        )


@dataclass
class PuzzleCase:
    puzzle_id: str
    category: str
    description: str
    moves: List[str]
    side_to_move: int                      # 1=Black(X), -1=White(O)
    best_moves: List[str]
    acceptable_moves: List[str] = field(default_factory=list)
    explanation: str = ""
    difficulty: Optional[str] = None
    split: Optional[str] = None
    regression_group: Optional[str] = None
    objective: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PuzzleCase":
        return cls(
            puzzle_id=data["puzzle_id"],
            category=data["category"],
            description=data["description"],
            moves=list(data["moves"]),
            side_to_move=int(data["side_to_move"]),
            best_moves=list(data["best_moves"]),
            acceptable_moves=list(data.get("acceptable_moves", [])),
            explanation=data.get("explanation", ""),
            difficulty=data.get("difficulty"),
            split=data.get("split"),
            regression_group=data.get("regression_group"),
            objective=data.get("objective"),
        )
