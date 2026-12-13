"""Explicit, bounded tactical predicates; no puzzle labels or answer files.

Reuses AGE's directional classifier and consecutive-four solver. A passed
predicate is a statement about that finite tactical family, not optimal play.
Unknown free-text objectives are never silently treated as satisfied.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from src.common.board_utils import candidates as board_candidates, label, xy
from src.core.forcing import forcing_lines, point, label as forcing_label
from src.core.tools import _DIRECTIONS, _T_OPEN_THREE, _classify_cell_direction, _scan_side_threats


@dataclass(frozen=True)
class ObjectiveSpec:
    kind: str
    plies: int

    def __post_init__(self):
        if self.kind not in {"diagonal_three", "double_three", "counterplay", "defend_vcf", "shortest_vcf"}:
            raise ValueError("Unsupported structured objective kind")
        if type(self.plies) is not int or self.plies not in (1, 3, 5, 7):
            raise ValueError("Objective horizon must be 1, 3, 5 or 7 plies")


_TEXT_SPECS = {
    "create exactly one open three on a diagonal and prevent any opponent consecutive-four win within five plies.": ObjectiveSpec("diagonal_three", 5),
    "stop every opponent fork threat, create your own open three, and prevent any opponent consecutive-four win within five plies.": ObjectiveSpec("counterplay", 5),
    "找出最短连续四威胁的第一手。": ObjectiveSpec("shortest_vcf", 7),
    "create two open threes in different directions and prevent any opponent consecutive-four win within five plies.": ObjectiveSpec("double_three", 5),
}


def parse_objective(text):
    """Conservative adapter for supported assignment text; not a keyword router."""
    if isinstance(text, ObjectiveSpec):
        return text
    if not isinstance(text, str):
        raise ValueError("Objective must be text or ObjectiveSpec")
    normalized = " ".join(text.casefold().split())
    if normalized in _TEXT_SPECS:
        return _TEXT_SPECS[normalized]
    match = re.fullmatch(r"prevent all opponent forced wins by consecutive fours within (1|3|5|7) plies\.", normalized)
    if match:
        return ObjectiveSpec("defend_vcf", int(match.group(1)))
    match = re.fullmatch(r"create (?:a double open three|at least two open threes)[,.]? and prevent any opponent consecutive-four win within five plies\.", normalized)
    if match:
        return ObjectiveSpec("double_three", 5)
    return None


def allowed_options(board, options=None):
    """Use caller's exact contract, or the course's one-cell neighborhood."""
    if board.clone().is_ended():
        raise ValueError("No options after game end")
    result = board_candidates(board, radius=1) if options is None else options
    if not isinstance(result, list) or not result:
        raise ValueError("Provide a nonempty allowed option list")
    normalized = [label(xy(move)) for move in result]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate allowed options")
    if any(not board.is_legal(xy(move)) for move in normalized):
        raise ValueError("Allowed option is occupied or out of bounds")
    return normalized


def verify_objective(board, options, objective):
    """Check every permitted option, without selecting or ranking a final move."""
    options = allowed_options(board, options)
    spec = parse_objective(objective)
    if spec is None:
        return {"status": "unsupported", "spec": None, "scope": "unknown objective; no acceptance inferred",
                "candidates": {move: {"status": "unknown", "satisfies": None} for move in options},
                "qualifying_moves": []}
    history = [label(p) for p in board.moves]
    black = sum(point(m) for m in history[::2])
    white = sum(point(m) for m in history[1::2])
    own, opp = (black, white) if board.now_playing == 1 else (white, black)
    preparations = (spec.plies - 1) // 2
    own_lines = forcing_lines(own, opp, preparations) if spec.kind == "shortest_vcf" else {}
    # Shortest is measured across the whole caller-supplied domain, not just the
    # model's proposal. Otherwise a longer winning proposal could pass by default.
    lengths = [len(own_lines[point(m)]) for m in options if point(m) in own_lines]
    shortest = min(lengths) if lengths else None
    before_forks = set(_scan_side_threats(board, -board.now_playing)["fork_points"]) if spec.kind == "counterplay" else set()
    facts = {}
    for move in options:
        x, y = xy(move)
        axes = [name for (dx, dy), name in zip(_DIRECTIONS, ("row", "column", "diagonal_down", "diagonal_up"))
                if _classify_cell_direction(board.board, 15, x, y, dx, dy, board.now_playing) == _T_OPEN_THREE]
        trial = board.clone()
        trial.play_stone((x, y))
        terminal = trial.is_ended()
        reply_lines = {} if terminal else forcing_lines(opp, own | point(move), preparations)
        remaining = sorted(before_forks & set(_scan_side_threats(trial, -board.now_playing)["fork_points"])) if before_forks and not terminal else []
        shape_ok = (len(axes) == 1 and axes[0].startswith("diagonal") if spec.kind == "diagonal_three"
                    else len(axes) >= 2 if spec.kind == "double_three"
                    else bool(axes) and not remaining if spec.kind == "counterplay" else True)
        line = own_lines.get(point(move))
        satisfies = bool(line and len(line) == shortest) if spec.kind == "shortest_vcf" else shape_ok and not reply_lines
        facts[move] = {"status": "checked", "satisfies": satisfies,
            "open_three_axes": axes, "opponent_remaining_original_fork_points": remaining,
            "opponent_vcf_lines": {forcing_label(p): [forcing_label(step) for step in seq] for p, seq in reply_lines.items()},
            "own_vcf_line": [forcing_label(step) for step in line] if line else [],
            "shortest_own_vcf_plies_in_allowed_options": shortest,
            "terminal_winner": trial.winner if terminal else None}
    return {"status": "checked", "spec": asdict(spec),
            "scope": "exact listed shape and bounded consecutive-four family only; not a general win proof",
            "candidates": facts, "qualifying_moves": [m for m in options if facts[m]["satisfies"]]}


def prepare_candidates(board, proposed, options, objective, limit=8):
    """Preserve legal proposals; add missing objective-qualified alternatives.

    No answer access, score sorting or automatic final move. All options are
    checked first, even if only a few additions fit into the analysis budget.
    """
    if type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError("Candidate limit must be 1..8")
    options = allowed_options(board, options)
    normalized = [label(xy(m)) for m in proposed]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Duplicate proposed candidates")
    if len(normalized) > limit:
        raise ValueError("Too many proposed candidates; refusing silent truncation")
    candidates = [m for m in normalized if m in options]
    rejected = [m for m in normalized if m not in options]
    verification = verify_objective(board, options, objective)
    additions = [m for m in verification["qualifying_moves"] if m not in candidates][:limit - len(candidates)]
    candidates += additions
    if not candidates:
        # Preserve a legal route for unrecognized/infeasible tasks, without
        # claiming that an arbitrary legal fallback satisfies the objective.
        candidates = options[:min(3, limit)]
    return {"candidates": candidates, "added_candidates": additions, "rejected_outside_options": rejected,
            "verification": verification,
            "candidate_sources": {m: "model_proposal" if m in normalized else "objective_verifier" if m in additions else "legal_fallback" for m in candidates}}
