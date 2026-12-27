"""Unified Opponent Registry disambiguating MCTS variants, Option3 variants, and external Rapfi."""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.arena.opponents import (
    BaselineOption3HarnessOpponent,
    PurePythonMCTSOpponent,
    RandomAdjacentOpponent,
    RuleGreedyOpponent,
)
from src.common.board_utils import FastBoard, label
from src.config import RuntimeConfig
from src.unified.agent_factory import UnifiedCourseAgent


@dataclass(frozen=True)
class OpponentDescriptor:
    canonical_id: str
    aliases: Tuple[str, ...]
    tier: str
    deterministic_given_seed: bool
    tree_reuse: Optional[bool]
    requires_numpy: bool
    requires_llm: bool
    requires_external_binary: bool
    description: str


OPPONENT_SPECS: Dict[str, OpponentDescriptor] = {
    "random": OpponentDescriptor(
        canonical_id="random",
        aliases=("random",),
        tier="tier0_random",
        deterministic_given_seed=True,
        tree_reuse=None,
        requires_numpy=False,
        requires_llm=False,
        requires_external_binary=False,
        description="Random legal move within supplied candidate neighborhood.",
    ),
    "greedy": OpponentDescriptor(
        canonical_id="greedy",
        aliases=("greedy", "rulegreedy"),
        tier="tier1_heuristic",
        deterministic_given_seed=True,
        tree_reuse=None,
        requires_numpy=False,
        requires_llm=False,
        requires_external_binary=False,
        description="RuleGreedy tactical heuristic opponent (win -> block -> open-four -> fork -> scored shape).",
    ),
    "mcts-pure": OpponentDescriptor(
        canonical_id="mcts-pure",
        aliases=("mcts-pure", "mcts"),
        tier="tier2_mcts_pure",
        deterministic_given_seed=True,
        tree_reuse=False,
        requires_numpy=False,
        requires_llm=False,
        requires_external_binary=False,
        description="Pure-Python UCB1 MCTS without cross-turn tree reuse (stdlib only).",
    ),
    "course-mcts": OpponentDescriptor(
        canonical_id="course-mcts",
        aliases=("course-mcts",),
        tier="tier2_course_mcts",
        deterministic_given_seed=True,
        tree_reuse=True,
        requires_numpy=True,
        requires_llm=False,
        requires_external_binary=False,
        description="Course Option1 MCTS with cross-turn root subtree reuse (configurable budget).",
    ),
    "mcts200": OpponentDescriptor(
        canonical_id="mcts200",
        aliases=("mcts200",),
        tier="tier2_course_mcts_200",
        deterministic_given_seed=True,
        tree_reuse=True,
        requires_numpy=True,
        requires_llm=False,
        requires_external_binary=False,
        description="Course Option1 MCTS with 200 searches per move and cross-turn tree reuse.",
    ),
    "mcts500": OpponentDescriptor(
        canonical_id="mcts500",
        aliases=("mcts500",),
        tier="tier2_course_mcts_500",
        deterministic_given_seed=True,
        tree_reuse=True,
        requires_numpy=True,
        requires_llm=False,
        requires_external_binary=False,
        description="Course Option1 MCTS with 500 searches per move and cross-turn tree reuse.",
    ),
    "option3-strict": OpponentDescriptor(
        canonical_id="option3-strict",
        aliases=("option3-strict", "option3"),
        tier="tier3_llm_strict",
        deterministic_given_seed=False,
        tree_reuse=None,
        requires_numpy=False,
        requires_llm=True,
        requires_external_binary=False,
        description="Unmodified Course Option3 single-step simulation harness (aborts after 3 invalid outputs).",
    ),
    "option3-adapter": OpponentDescriptor(
        canonical_id="option3-adapter",
        aliases=("option3-adapter", "baseline"),
        tier="tier3_llm_adapter",
        deterministic_given_seed=False,
        tree_reuse=None,
        requires_numpy=False,
        requires_llm=True,
        requires_external_binary=False,
        description="Adapted Option3 harness with LLMClient JSON extraction and legal fallback.",
    ),
    "rapfi": OpponentDescriptor(
        canonical_id="rapfi",
        aliases=("rapfi",),
        tier="tier4_external_engine",
        deterministic_given_seed=True,
        tree_reuse=None,
        requires_numpy=False,
        requires_llm=False,
        requires_external_binary=True,
        description="External Gomocup Rapfi alpha-beta/NNUE engine constrained to supplied candidate options.",
    ),
}

_ALIAS_TO_CANONICAL: Dict[str, str] = {
    alias: canonical
    for canonical, desc in OPPONENT_SPECS.items()
    for alias in desc.aliases
}

SUPPORTED_OPPONENT_NAMES: Tuple[str, ...] = tuple(sorted(_ALIAS_TO_CANONICAL))


def resolve_opponent_id(name: str) -> str:
    key = name.strip().lower()
    if key not in _ALIAS_TO_CANONICAL:
        raise ValueError(
            f"Unsupported opponent {name!r}; choose from {', '.join(SUPPORTED_OPPONENT_NAMES)}."
        )
    return _ALIAS_TO_CANONICAL[key]


class RapfiArenaOpponent:
    """Rapfi opponent wrapper honoring supplied `options` with explicit fallback if Top-32 misses `options`."""

    def __init__(
        self,
        binary_path: Path,
        config_path: Path,
        *,
        depth: int = 1,
        nodes: int = 0,
        timeout: int = 30,
    ) -> None:
        from benchmarks.memory.gomocup_external import Rapfi

        self.engine = Rapfi(binary_path, config_path)
        self.depth = max(1, int(depth))
        self.nodes = max(0, int(nodes))
        self.timeout = max(5, int(timeout))
        self.name = f"Rapfi(depth={self.depth})"
        self.last_metadata: Dict[str, Any] = {}

    def choose_move(self, board: Any, options: Optional[List[str]] = None) -> str:
        from src.core.tools import scan_threats

        fb = board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)
        allowed = set(options) if options else None
        threats = scan_threats(fb)
        my_wins = [m for m in threats.my_win_moves if allowed is None or m in allowed]
        if my_wins:
            self.last_metadata = {"selection_mode": "immediate_win_verified_locally", "depth": 0}
            return sorted(my_wins)[0]
        opp_wins = [m for m in threats.opp_win_moves if allowed is None or m in allowed]
        if opp_wins:
            self.last_metadata = {"selection_mode": "immediate_block_verified_locally", "depth": 0}
            return sorted(opp_wins)[0]

        moves = [label(pt) for pt in fb.moves]
        rec = self.engine.analyze(
            moves,
            nodes=self.nodes,
            max_depth=self.depth,
            start_depth=1,
            multipv=32,
            timeout=self.timeout,
            require_evaluation=False,
        )
        eligible = [
            line
            for line in (rec.get("lines") or [])
            if (line.get("bestline") or [])
            and (allowed is None or line["bestline"][0] in allowed)
            and isinstance(line.get("eval"), (int, float))
        ]
        if eligible:
            best_line = max(eligible, key=lambda item: float(item["eval"]))
            self.last_metadata = {"selection_mode": "multipv_max_eval", "depth": self.depth}
            return str(best_line["bestline"][0])

        best_move = rec.get("best_move")
        if best_move and (allowed is None or best_move in allowed):
            self.last_metadata = {"selection_mode": "best_move_unscored", "depth": self.depth}
            return str(best_move)

        # Fallback: evaluate each allowed option from opponent's turn rather than crashing the game
        if options:
            best_cand = options[0]
            best_val = float("-inf")
            for cand in options:
                sub = self.engine.analyze(
                    [*moves, cand],
                    nodes=self.nodes,
                    max_depth=max(1, self.depth),
                    start_depth=1,
                    multipv=1,
                    timeout=self.timeout,
                    require_evaluation=False,
                )
                lines = sub.get("lines") or []
                if lines and isinstance(lines[0].get("eval"), (int, float)):
                    score = -float(lines[0]["eval"])
                    if score > best_val:
                        best_val = score
                        best_cand = cand
            self.last_metadata = {
                "selection_mode": "per_option_fallback_evaluation",
                "depth": self.depth,
            }
            return best_cand

        raise RuntimeError("Rapfi returned no legal move for non-terminal board.")


def build_unified_opponent(
    kind: str,
    *,
    seed: int = 26,
    mcts_searches: int = 200,
    runtime_cfg: Optional[RuntimeConfig] = None,
    llm_client: Optional[Any] = None,
    request_semaphore: Optional[Any] = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Instantiate `(opponent, opponent_manifest)` for any canonical or legacy opponent name."""
    canonical = resolve_opponent_id(kind)
    spec = OPPONENT_SPECS[canonical]
    cfg = runtime_cfg or RuntimeConfig(mock_mode=True)

    if canonical == "random":
        opp = RandomAdjacentOpponent(seed=seed)
        effective_budget = None
    elif canonical == "greedy":
        opp = RuleGreedyOpponent(seed=seed)
        effective_budget = None
    elif canonical == "mcts-pure":
        opp = PurePythonMCTSOpponent(max_searches=mcts_searches, seed=seed)
        effective_budget = int(mcts_searches)
    elif canonical in ("course-mcts", "mcts200", "mcts500"):
        if importlib.util.find_spec("numpy") is None:
            raise ValueError(
                f"Opponent {kind!r} (Course Option1 MCTS) requires numpy (`pip install numpy`), "
                "or use `--opponent mcts-pure` for stdlib-only MCTS."
            )
        from src.arena.course_mcts import CourseMCTSOpponent

        searches = (
            200 if canonical == "mcts200" else 500 if canonical == "mcts500" else int(mcts_searches)
        )
        opp = CourseMCTSOpponent(max_searches=searches, seed=seed)
        effective_budget = searches
    elif canonical == "option3-strict":
        opp = UnifiedCourseAgent(
            harness=True,
            runtime_cfg=cfg,
            request_semaphore=request_semaphore,
        )
        effective_budget = None
    elif canonical == "option3-adapter":
        client = (
            llm_client
            if llm_client is not None
            else cfg.build_llm_client(request_semaphore=request_semaphore)
        )
        opp = BaselineOption3HarnessOpponent(llm_client=client)
        effective_budget = None
    elif canonical == "rapfi":
        if not cfg.rapfi_binary or not cfg.rapfi_config:
            raise ValueError(
                "Opponent 'rapfi' requires GOMOKU_RAPFI_BINARY and GOMOKU_RAPFI_CONFIG "
                "(or --rapfi-binary and --rapfi-config)."
            )
        opp_depth = 1
        opp = RapfiArenaOpponent(
            Path(cfg.rapfi_binary).resolve(),
            Path(cfg.rapfi_config).resolve(),
            depth=opp_depth,
            nodes=0,
            timeout=max(15, cfg.tool_timeout),
        )
        effective_budget = opp_depth
    else:
        raise ValueError(f"Unhandled opponent {canonical!r}.")

    manifest = {
        "requested_name": kind,
        "canonical_id": canonical,
        "class_name": type(opp).__name__,
        "tier": spec.tier,
        "seed": seed,
        "search_budget": effective_budget,
        "tree_reuse": spec.tree_reuse,
        "deterministic_given_seed": spec.deterministic_given_seed,
    }
    return opp, manifest
