"""Standard Result Schema v2 builders, paired comparison statistics, and strict schema validation."""
from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence

RESULT_SCHEMA_VERSION = "2.0"

VALID_SOURCE_KINDS = frozenset({
    "live_run",
    "mock_run",
    "historical_archive_adapter",
})

VALID_TASK_TYPES = frozenset({
    "objective_puzzles",
    "blind_tactical_puzzles",
    "natural_regret_puzzles",
    "full_games",
    "rsi_evolution",
    "diagnostic_audit",
})

_SECRET_PATTERN = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._+/=-]{16,}|gh[pousr]_[A-Za-z0-9]{16,})"
)
_ABS_MACHINE_PATH_PATTERN = re.compile(
    r"(?:/" + r"Users/[^\"'\s]+|/home/[^\"'\s]+|[A-Za-z]:\\Users\\[^\"'\s]+)"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def safe_rate(numerator: float, denominator: int) -> Optional[float]:
    if denominator <= 0:
        return None
    return round(float(numerator) / float(denominator), 4)


def compute_mcnemar_exact_p(improved: int, regressed: int) -> float:
    """Exact two-sided binomial McNemar p-value on discordant pairs `(improved, regressed)`."""
    b = max(0, int(improved))
    c = max(0, int(regressed))
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return round(min(1.0, 2.0 * tail), 6)


def build_puzzle_metrics(
    *,
    planned: int,
    completed: int,
    scored: Optional[int] = None,
    failed: Optional[int] = None,
    legal_count: Optional[int] = None,
    exact_hits: Optional[int] = None,
    acceptable_hits: Optional[int] = None,
    near_optimal_100: Optional[int] = None,
    within_50: Optional[int] = None,
    within_200: Optional[int] = None,
    median_regret: Optional[float] = None,
    mean_regret: Optional[float] = None,
) -> Dict[str, Any]:
    planned_n = max(0, int(planned))
    completed_n = max(0, int(completed))
    scored_n = completed_n if scored is None else max(0, int(scored))
    failed_n = max(0, planned_n - completed_n) if failed is None else max(0, int(failed))
    legal_n = completed_n if legal_count is None else max(0, int(legal_count))

    exact_n = None if exact_hits is None else max(0, int(exact_hits))
    accept_n = exact_n if (acceptable_hits is None and exact_n is not None) else (
        None if acceptable_hits is None else max(0, int(acceptable_hits))
    )

    denom_completed = scored_n if scored_n > 0 else completed_n
    denom_planned = scored_n if (scored is not None and scored_n > 0 and scored_n < planned_n) else planned_n

    return {
        "planned": planned_n,
        "completed": completed_n,
        "scored": scored_n,
        "failed": failed_n,
        "legal_count": legal_n,
        "exact_hits": exact_n,
        "acceptable_hits": accept_n,
        "exact_accuracy_completed": safe_rate(exact_n, denom_completed) if exact_n is not None else None,
        "exact_accuracy_planned": safe_rate(exact_n, denom_planned) if exact_n is not None else None,
        "acceptable_accuracy_completed": safe_rate(accept_n, denom_completed) if accept_n is not None else None,
        "near_optimal_100": near_optimal_100,
        "within_50": within_50,
        "within_200": within_200,
        "median_regret": median_regret,
        "mean_regret": mean_regret,
    }


def _build_color_split(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    planned = len(rows)
    completed_rows = [r for r in rows if r.get("completed")]
    completed = len(completed_rows)
    wins = sum(1 for r in completed_rows if r.get("outcome") == "win")
    draws = sum(1 for r in completed_rows if r.get("outcome") == "draw")
    losses = sum(1 for r in completed_rows if r.get("outcome") == "loss")
    incomplete = planned - completed
    points = round(wins + 0.5 * draws, 4)
    return {
        "planned": planned,
        "completed": completed,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "incomplete": incomplete,
        "points": points,
    }


def build_arena_metrics(
    *,
    planned_games: int,
    wins: int,
    draws: int,
    losses: int,
    completed_games: Optional[int] = None,
    incomplete_by_actor: Optional[Mapping[str, int]] = None,
    as_black: Optional[Mapping[str, Any]] = None,
    as_white: Optional[Mapping[str, Any]] = None,
    avg_moves_completed: Optional[float] = None,
) -> Dict[str, Any]:
    planned_n = max(0, int(planned_games))
    w = max(0, int(wins))
    d = max(0, int(draws))
    l = max(0, int(losses))
    comp_n = (w + d + l) if completed_games is None else max(0, int(completed_games))
    inc_n = max(0, planned_n - comp_n)
    points = round(w + 0.5 * d, 4)

    actor_counts = {"agent": 0, "opponent": 0, "transport": 0, "unspecified": 0}
    if incomplete_by_actor:
        for k, v in incomplete_by_actor.items():
            key = k if k in actor_counts else "unspecified"
            actor_counts[key] += max(0, int(v))
    elif inc_n > 0:
        actor_counts["unspecified"] = inc_n

    return {
        "planned_games": planned_n,
        "completed_games": comp_n,
        "incomplete_games": inc_n,
        "incomplete_by_actor": actor_counts,
        "wins": w,
        "draws": d,
        "losses": l,
        "points": points,
        "win_rate_completed": safe_rate(w, comp_n),
        "win_rate_planned": safe_rate(w, planned_n),
        "score_rate_completed": safe_rate(points, comp_n),
        "score_rate_planned": safe_rate(points, planned_n),
        "as_black": dict(as_black) if as_black is not None else None,
        "as_white": dict(as_white) if as_white is not None else None,
        "avg_moves_completed": round(float(avg_moves_completed), 2) if avg_moves_completed is not None else None,
    }


def build_arena_metrics_from_games(game_rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    planned = len(game_rows)
    completed_rows = [r for r in game_rows if r.get("completed")]
    wins = sum(1 for r in completed_rows if r.get("outcome") == "win")
    draws = sum(1 for r in completed_rows if r.get("outcome") == "draw")
    losses = sum(1 for r in completed_rows if r.get("outcome") == "loss")

    actor_counts = {"agent": 0, "opponent": 0, "transport": 0, "unspecified": 0}
    for r in game_rows:
        if not r.get("completed"):
            actor = str(r.get("failure_actor") or "unspecified")
            actor_counts[actor if actor in actor_counts else "unspecified"] += 1

    black_rows = [r for r in game_rows if r.get("side") in ("X", "black", "B", 1)]
    white_rows = [r for r in game_rows if r.get("side") in ("O", "white", "W", -1)]
    moves_vals = [int(r["moves"]) for r in completed_rows if isinstance(r.get("moves"), (int, float))]
    avg_moves = (sum(moves_vals) / len(moves_vals)) if moves_vals else None

    return build_arena_metrics(
        planned_games=planned,
        completed_games=len(completed_rows),
        wins=wins,
        draws=draws,
        losses=losses,
        incomplete_by_actor=actor_counts,
        as_black=_build_color_split(black_rows) if black_rows else None,
        as_white=_build_color_split(white_rows) if white_rows else None,
        avg_moves_completed=avg_moves,
    )


def build_telemetry_metrics(
    *,
    logical_api_calls: Optional[int] = 0,
    wire_api_calls: Optional[int] = None,
    prompt_tokens: Optional[int] = 0,
    completion_tokens: Optional[int] = 0,
    total_tokens: Optional[int] = None,
    token_usage_estimated: bool = False,
    total_latency_ms: Optional[int] = 0,
    avg_turn_latency_ms: Optional[float] = None,
    fast_path_triggers: int = 0,
    forcing_guard_triggers: int = 0,
    safety_gate_retries: int = 0,
    skill_routed_decisions: int = 0,
    memory_hit_decisions: int = 0,
    memory_candidate_supplements: int = 0,
    external_tool_calls: int = 0,
    rsi_policy_inspections: int = 0,
    rsi_policy_overrides: int = 0,
) -> Dict[str, Any]:
    p_tok = None if prompt_tokens is None else max(0, int(prompt_tokens))
    c_tok = None if completion_tokens is None else max(0, int(completion_tokens))
    if total_tokens is not None:
        t_tok = max(0, int(total_tokens))
    elif p_tok is not None and c_tok is not None:
        t_tok = p_tok + c_tok
    elif p_tok is not None:
        t_tok = p_tok
    else:
        t_tok = None

    l_calls = None if logical_api_calls is None else max(0, int(logical_api_calls))
    w_calls = l_calls if wire_api_calls is None else max(0, int(wire_api_calls))

    return {
        "logical_api_calls": l_calls,
        "wire_api_calls": w_calls,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": t_tok,
        "token_usage_estimated": bool(token_usage_estimated),
        "total_latency_ms": None if total_latency_ms is None else max(0, int(total_latency_ms)),
        "avg_turn_latency_ms": round(float(avg_turn_latency_ms), 2) if avg_turn_latency_ms is not None else None,
        "fast_path_triggers": max(0, int(fast_path_triggers)),
        "forcing_guard_triggers": max(0, int(forcing_guard_triggers)),
        "safety_gate_retries": max(0, int(safety_gate_retries)),
        "skill_routed_decisions": max(0, int(skill_routed_decisions)),
        "memory_hit_decisions": max(0, int(memory_hit_decisions)),
        "memory_candidate_supplements": max(0, int(memory_candidate_supplements)),
        "external_tool_calls": max(0, int(external_tool_calls)),
        "rsi_policy_inspections": max(0, int(rsi_policy_inspections)),
        "rsi_policy_overrides": max(0, int(rsi_policy_overrides)),
    }


def build_paired_comparison(
    left_arm: str,
    right_arm: str,
    *,
    left_puzzle_rows: Optional[Sequence[Mapping[str, Any]]] = None,
    right_puzzle_rows: Optional[Sequence[Mapping[str, Any]]] = None,
    left_game_rows: Optional[Sequence[Mapping[str, Any]]] = None,
    right_game_rows: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    puzzles_common = 0
    improved = 0
    regressed = 0
    same = 0
    if left_puzzle_rows and right_puzzle_rows:
        left_by_id = {
            str(r["puzzle_id"]): r
            for r in left_puzzle_rows
            if r.get("outcome") != "error" and r.get("scored", True)
        }
        right_by_id = {
            str(r["puzzle_id"]): r
            for r in right_puzzle_rows
            if r.get("outcome") != "error" and r.get("scored", True)
        }
        common_ids = sorted(set(left_by_id) & set(right_by_id))
        puzzles_common = len(common_ids)
        for pid in common_ids:
            lh = bool(left_by_id[pid].get("exact_hit"))
            rh = bool(right_by_id[pid].get("exact_hit"))
            if not lh and rh:
                improved += 1
            elif lh and not rh:
                regressed += 1
            else:
                same += 1

    games_common_completed = 0
    points_delta: Optional[float] = None
    if left_game_rows is not None and right_game_rows is not None:
        left_slots = {
            (r.get("opponent"), r.get("seed"), r.get("side"), r.get("opening_id", "")): r
            for r in left_game_rows
        }
        right_slots = {
            (r.get("opponent"), r.get("seed"), r.get("side"), r.get("opening_id", "")): r
            for r in right_game_rows
        }
        for slot in set(left_slots) & set(right_slots):
            if left_slots[slot].get("completed") and right_slots[slot].get("completed"):
                games_common_completed += 1
        left_pts = sum(
            1.0 if r.get("outcome") == "win" else 0.5 if r.get("outcome") == "draw" else 0.0
            for r in left_game_rows
            if r.get("completed")
        )
        right_pts = sum(
            1.0 if r.get("outcome") == "win" else 0.5 if r.get("outcome") == "draw" else 0.0
            for r in right_game_rows
            if r.get("completed")
        )
        points_delta = round(right_pts - left_pts, 4)

    return {
        "left_arm": left_arm,
        "right_arm": right_arm,
        "puzzles_common": puzzles_common,
        "puzzles_improved": improved,
        "puzzles_regressed": regressed,
        "puzzles_same_outcome": same,
        "mcnemar_exact_p": compute_mcnemar_exact_p(improved, regressed) if puzzles_common > 0 else None,
        "games_common_completed": games_common_completed,
        "games_points_delta_planned": points_delta,
    }


def _scan_security_and_paths(value: Any, path_prefix: str = "$") -> None:
    if isinstance(value, str):
        if _SECRET_PATTERN.search(value):
            raise ValueError(f"Potential secret detected in Result Schema v2 at {path_prefix}.")
        if _ABS_MACHINE_PATH_PATTERN.search(value):
            raise ValueError(f"Machine-local absolute path detected in Result Schema v2 at {path_prefix}: {value!r}")
    elif isinstance(value, Mapping):
        for k, v in value.items():
            _scan_security_and_paths(k, f"{path_prefix}.<key>")
            _scan_security_and_paths(v, f"{path_prefix}.{k}")
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _scan_security_and_paths(item, f"{path_prefix}[{idx}]")


def validate_result_v2(payload: Mapping[str, Any]) -> None:
    """Strictly validate a Result Schema v2 dictionary; raise `ValueError` on any violation."""
    if not isinstance(payload, Mapping):
        raise ValueError("Result Schema v2 payload must be a mapping.")
    if payload.get("schema_version") != RESULT_SCHEMA_VERSION:
        raise ValueError(
            f"Expected schema_version={RESULT_SCHEMA_VERSION!r}, got {payload.get('schema_version')!r}."
        )

    required_top = (
        "schema_version",
        "experiment_id",
        "created_at_utc",
        "git_commit",
        "source_kind",
        "original_artifact_paths",
        "original_artifact_sha256",
        "protocol",
        "arms",
        "paired_comparisons",
    )
    missing = [k for k in required_top if k not in payload]
    if missing:
        raise ValueError(f"Missing required Result Schema v2 top-level keys: {missing}")

    if payload["source_kind"] not in VALID_SOURCE_KINDS:
        raise ValueError(f"Invalid source_kind {payload['source_kind']!r}.")
    if not isinstance(payload["experiment_id"], str) or not payload["experiment_id"].strip():
        raise ValueError("experiment_id must be a non-empty string.")
    if not isinstance(payload["original_artifact_paths"], list):
        raise ValueError("original_artifact_paths must be a list.")
    if not isinstance(payload["original_artifact_sha256"], Mapping):
        raise ValueError("original_artifact_sha256 must be a mapping.")

    protocol = payload["protocol"]
    if not isinstance(protocol, Mapping):
        raise ValueError("protocol must be a mapping.")
    task_types = protocol.get("task_types")
    if not isinstance(task_types, list) or not task_types:
        raise ValueError("protocol.task_types must be a non-empty list.")
    unknown_tasks = [t for t in task_types if t not in VALID_TASK_TYPES]
    if unknown_tasks:
        raise ValueError(f"Unknown task_types in protocol: {unknown_tasks}")

    arms = payload["arms"]
    if not isinstance(arms, Mapping) or not arms:
        raise ValueError("arms must be a non-empty mapping.")

    for arm_name, arm_data in arms.items():
        if not isinstance(arm_data, Mapping):
            raise ValueError(f"Arm {arm_name!r} must be a mapping.")
        for key in ("agent_manifest", "puzzles", "arena", "telemetry"):
            if key not in arm_data:
                raise ValueError(f"Arm {arm_name!r} missing required section {key!r}.")

        puzzles = arm_data["puzzles"]
        if puzzles is not None:
            for p_key in ("planned", "completed", "scored", "failed", "exact_accuracy_completed", "exact_accuracy_planned"):
                if p_key not in puzzles:
                    raise ValueError(f"Arm {arm_name!r} puzzles missing {p_key!r}.")
            if puzzles["completed"] > puzzles["planned"]:
                raise ValueError(f"Arm {arm_name!r} puzzles completed > planned.")

        arena = arm_data["arena"]
        if arena is not None:
            for a_key in (
                "planned_games",
                "completed_games",
                "incomplete_games",
                "wins",
                "draws",
                "losses",
                "points",
                "win_rate_completed",
                "win_rate_planned",
                "score_rate_completed",
                "score_rate_planned",
            ):
                if a_key not in arena:
                    raise ValueError(f"Arm {arm_name!r} arena missing {a_key!r}.")
            if arena["completed_games"] > arena["planned_games"]:
                raise ValueError(f"Arm {arm_name!r} arena completed_games > planned_games.")
            if arena["wins"] + arena["draws"] + arena["losses"] != arena["completed_games"]:
                raise ValueError(f"Arm {arm_name!r} arena W+D+L != completed_games.")

        telemetry = arm_data["telemetry"]
        if not isinstance(telemetry, Mapping) or "total_tokens" not in telemetry:
            raise ValueError(f"Arm {arm_name!r} telemetry must be a mapping containing 'total_tokens'.")

    if not isinstance(payload["paired_comparisons"], list):
        raise ValueError("paired_comparisons must be a list.")

    _scan_security_and_paths(payload)
