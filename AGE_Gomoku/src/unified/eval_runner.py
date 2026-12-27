"""Unified Evaluation Runner for Static Puzzle Suites and Paired Full-Game Arena."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from benchmarks.puzzles.puzzle_runner import evaluate_puzzles
from benchmarks.puzzles.skill_experiment import BENCHMARKS, select_puzzles
from src.arena import evaluator
from src.common.board_utils import FastBoard, xy
from src.common.schemas import GameRecord, PuzzleCase, TurnTrace
from src.config import RuntimeConfig
from src.core.llm_client import LLMRequestError, LLMResponseError
from src.unified.agent_factory import (
    AgentSpec,
    PROJECT_ROOT,
    REPO_ROOT,
    build_unified_agent,
    get_preset_spec,
)
from src.unified.opponents_registry import build_unified_opponent, resolve_opponent_id
from src.unified.result_schema import (
    RESULT_SCHEMA_VERSION,
    build_arena_metrics_from_games,
    build_paired_comparison,
    build_puzzle_metrics,
    build_telemetry_metrics,
    utc_now_iso,
    validate_result_v2,
)
from src.viz.game_jsonl import write_game_jsonl
from src.viz.html_replay import export_game_html

# Audited Gomocup 2026 D4-distinct 8-ply balanced tournament opening prefixes (Rapfi depth-8 |eval| <= 37, ~47%-52% winrate)
DEFAULT_BALANCED_PREFIXES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("gc26_bal_01", ("H8", "H7", "K5", "J6", "H6", "G7", "I7", "J8")),
    ("gc26_bal_02", ("H8", "I7", "K10", "G7", "K7", "G8", "G6", "H7")),
    ("gc26_bal_03", ("H8", "H7", "K5", "J6", "H6", "J7", "J5", "I5")),
    ("gc26_bal_04", ("L14", "I13", "H11", "J11", "I10", "G12", "H10", "J10")),
    ("gc26_bal_05", ("H8", "H7", "H5", "I5", "J7", "I6", "I7", "J6")),
)


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=REPO_ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _play_single_paired_game(
    *,
    agent: Any,
    opponent: Any,
    game_id: str,
    arm_name: str,
    opponent_id: str,
    seed: int,
    side: str,
    candidate_radius: int,
    max_moves: int,
    opening_id: str,
    opening_moves: Sequence[str],
    game_dir: Path,
    run_dir: Path,
) -> Tuple[Dict[str, Any], List[TurnTrace]]:
    """Run one paired full game with actor-attributed failure handling and full replay archiving."""
    board = evaluator._create_board()
    black_agent, white_agent = (agent, opponent) if side == "X" else (opponent, agent)
    black_name = evaluator._agent_name(black_agent, "Black")
    white_name = evaluator._agent_name(white_agent, "White")

    if hasattr(black_agent, "reset_traces"):
        black_agent.reset_traces()
    if hasattr(white_agent, "reset_traces"):
        white_agent.reset_traces()

    moves_list: List[str] = []
    turns_list: List[TurnTrace] = []
    board_snapshots: List[Tuple[int, str, str, str, TurnTrace]] = []
    started_at = datetime.now(timezone.utc).isoformat()

    for prefix_mv in opening_moves:
        ply = len(board.moves) + 1
        is_black = board.now_playing == 1
        color_cn = "黑" if is_black else "白"
        coord = xy(prefix_mv)
        board.play_stone(coord)
        ascii_after = evaluator.render_board_ascii(board)
        prefix_trace = TurnTrace(
            turn=ply,
            side="X" if is_black else "O",
            board_ascii=ascii_after,
            final_move=prefix_mv,
            fast_path="opening_prefix",
            rationale=f"Balanced opening prefix ({opening_id}).",
        )
        moves_list.append(prefix_mv)
        turns_list.append(prefix_trace)
        board_snapshots.append((ply, color_cn, prefix_mv, ascii_after, prefix_trace))

    row: Dict[str, Any] = {
        "game_id": game_id,
        "arm": arm_name,
        "opponent": opponent_id,
        "seed": seed,
        "side": side,
        "opening_id": opening_id or "empty",
        "opening_plies": len(opening_moves),
    }

    current_actor = "agent"
    try:
        while not board.is_ended() and len(board.moves) < max_moves:
            ply = len(board.moves) + 1
            options = evaluator._get_candidates(board, radius=candidate_radius)
            if not options:
                break
            is_black = board.now_playing == 1
            current_side_char = "X" if is_black else "O"
            current_actor = "agent" if current_side_char == side else "opponent"
            current_player = black_agent if is_black else white_agent
            color_cn = "黑" if is_black else "白"

            move, trace = evaluator._invoke_agent(current_player, board, options, ply)
            coord = evaluator.label_to_coord(move)
            if move not in options or not board.is_legal(coord):
                raise ValueError(
                    f"Illegal move {move!r} from {black_name if is_black else white_name} at turn {ply}."
                )
            board.play_stone(coord)
            ascii_after = evaluator.render_board_ascii(board)
            trace.board_ascii = ascii_after
            moves_list.append(move)
            turns_list.append(trace)
            board_snapshots.append((ply, color_cn, move, ascii_after, trace))
    except LLMRequestError as exc:
        our_turns = [
            t for t in turns_list if t.side == side and t.fast_path != "opening_prefix"
        ]
        row.update(
            completed=False,
            outcome="incomplete",
            failure_actor="transport",
            failure_reason=f"{type(exc).__name__}: {exc}",
            moves=len(moves_list),
            api_calls=sum(t.api_calls for t in our_turns),
            prompt_tokens=sum(t.prompt_tokens for t in our_turns),
            completion_tokens=sum(t.completion_tokens for t in our_turns),
            latency_ms=sum(t.latency_ms for t in our_turns),
        )
        game_dir.mkdir(parents=True, exist_ok=True)
        _write_json(game_dir / "result.json", row)
        return row, our_turns
    except (LLMResponseError, ValueError, RuntimeError) as exc:
        err_msg = str(exc)
        is_transport = (
            "模型服务返回 HTTP" in err_msg
            or "无法连接模型服务" in err_msg
            or "transport retries exhausted" in err_msg.lower()
        )
        our_turns = [
            t for t in turns_list if t.side == side and t.fast_path != "opening_prefix"
        ]
        row.update(
            completed=False,
            outcome="incomplete",
            failure_actor="transport" if is_transport else current_actor,
            failure_reason=f"{type(exc).__name__}: {exc}",
            moves=len(moves_list),
            api_calls=sum(t.api_calls for t in our_turns),
            prompt_tokens=sum(t.prompt_tokens for t in our_turns),
            completion_tokens=sum(t.completion_tokens for t in our_turns),
            latency_ms=sum(t.latency_ms for t in our_turns),
        )
        game_dir.mkdir(parents=True, exist_ok=True)
        _write_json(game_dir / "result.json", row)
        return row, our_turns

    board.is_ended()
    fb_check = FastBoard.from_move_labels(moves_list)
    completed = fb_check.is_ended() or len(moves_list) >= 225
    winner = int(fb_check.winner)
    our_side_int = 1 if side == "X" else -1
    outcome = (
        "incomplete"
        if not completed
        else ("win" if winner == our_side_int else "draw" if winner == 0 else "loss")
    )

    our_turns = [t for t in turns_list if t.side == side and t.fast_path != "opening_prefix"]
    game_dir.mkdir(parents=True, exist_ok=True)
    log_txt = game_dir / f"{game_id}.txt"

    record = GameRecord(
        game_id=game_id,
        black_agent=black_name,
        white_agent=white_name,
        winner=winner,
        total_moves=len(moves_list),
        moves=moves_list,
        turns=turns_list,
        metadata={
            "timestamp_utc": started_at,
            "candidate_radius": candidate_radius,
            "highlight_turn": evaluator._find_highlight_turn(turns_list),
            "our_side": side,
            "seed": seed,
            "opponent": opponent_id,
            "arm": arm_name,
            "opening_id": opening_id or "empty",
        },
    )
    evaluator._write_course_board_log(record, board_snapshots, str(log_txt))

    paths = {
        ext: (game_dir / f"{game_id}.{ext}").relative_to(run_dir).as_posix()
        for ext in ("txt", "json", "jsonl", "html")
    }
    record.metadata["log_path"] = paths["txt"]
    _write_json(game_dir / f"{game_id}.json", record.to_dict())
    write_game_jsonl(record, game_dir / f"{game_id}.jsonl")
    export_game_html(record, str(game_dir / f"{game_id}.html"))

    row.update(
        completed=completed,
        winner=winner,
        moves=len(moves_list),
        outcome=outcome,
        api_calls=sum(t.api_calls for t in our_turns),
        prompt_tokens=sum(t.prompt_tokens for t in our_turns),
        completion_tokens=sum(t.completion_tokens for t in our_turns),
        latency_ms=sum(t.latency_ms for t in our_turns),
        files=paths,
    )
    if not completed:
        row["failure_actor"] = "unspecified"
        row["failure_reason"] = f"Reached max_moves={max_moves} before terminal state."
    _write_json(game_dir / "result.json", row)
    return row, our_turns


def _evaluate_arm_puzzles(
    agent_builder: Callable[[], Any],
    puzzles: Sequence[PuzzleCase],
    *,
    use_objective: bool,
    candidate_radius: int,
    workers: int = 1,
) -> Tuple[Dict[str, Any], List[TurnTrace]]:
    effective_puzzles = [
        p if use_objective else replace(p, objective="")
        for p in puzzles
    ]

    def _run_one_puzzle(idx_puzzle: Tuple[int, PuzzleCase]) -> Tuple[int, Dict[str, Any], Optional[TurnTrace]]:
        idx, puzzle = idx_puzzle
        local_agent = agent_builder()
        holder: List[Optional[TurnTrace]] = [None]

        def _choose_wrapper(board: Any, options: List[str]) -> Any:
            res = local_agent.choose_move(board, options)
            if isinstance(res, tuple) and len(res) >= 2 and isinstance(res[1], TurnTrace):
                holder[0] = res[1]
            elif getattr(local_agent, "last_trace", None) is not None:
                holder[0] = local_agent.last_trace
            return res

        target_callable = local_agent if use_objective else _choose_wrapper
        sub_rep = evaluate_puzzles(
            target_callable,
            puzzles=[puzzle],
            max_workers=1,
            use_objective=use_objective,
            candidate_radius=candidate_radius,
        )
        row = dict(sub_rep["results"][0])
        if use_objective and holder[0] is None and getattr(local_agent, "last_trace", None) is not None:
            holder[0] = local_agent.last_trace
        is_scored = bool(puzzle.best_moves or puzzle.acceptable_moves)
        row["scored"] = is_scored
        if not is_scored and row.get("outcome") != "error":
            row["outcome"] = "unscored_quiet"
        tr = holder[0]
        if tr is not None:
            row["memory_hits"] = list(tr.memory_hits)
            row["memory_added_candidates"] = list(tr.memory_added_candidates)
            row["policy_trace"] = getattr(tr, "policy_trace", None)
        return idx, row, tr

    indexed_items = list(enumerate(effective_puzzles))
    eff_workers = max(1, min(int(workers), len(indexed_items) or 1))
    ordered_outputs: List[Tuple[int, Dict[str, Any], Optional[TurnTrace]]] = []
    if eff_workers <= 1:
        for item in indexed_items:
            ordered_outputs.append(_run_one_puzzle(item))
    else:
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            futures = [pool.submit(_run_one_puzzle, item) for item in indexed_items]
            for fut in as_completed(futures):
                ordered_outputs.append(fut.result())
        ordered_outputs.sort(key=lambda x: x[0])

    results_rows = [row for _, row, _ in ordered_outputs]
    collected_traces = [tr for _, _, tr in ordered_outputs if tr is not None]
    completed_rows = [r for r in results_rows if r.get("outcome") != "error"]
    exact_hits = sum(1 for r in completed_rows if r.get("exact_hit"))
    acceptable_hits = sum(1 for r in completed_rows if r.get("acceptable_hit"))
    report = {
        "total": len(results_rows),
        "completed": len(completed_rows),
        "failed": len(results_rows) - len(completed_rows),
        "exact_hits": exact_hits,
        "acceptable_hits": acceptable_hits,
        "accuracy": (exact_hits / len(results_rows)) if results_rows else 0.0,
        "acceptable_rate": (acceptable_hits / len(results_rows)) if results_rows else 0.0,
        "effective_candidate_radius": candidate_radius,
        "use_puzzle_objective": use_objective,
        "results": results_rows,
    }
    return report, collected_traces


def _render_markdown_summary(result_v2: Mapping[str, Any]) -> str:
    proto = result_v2["protocol"]
    has_regret = any(
        arm.get("puzzles", {}).get("near_optimal_100") is not None
        for arm in result_v2["arms"].values()
    )
    header_cols = (
        "| 组别 | 最优命中(<=25) | 近优(<=100) | 中位Regret | 对局完赛/计划 | 胜/和/负 | 积分 | 得分率(完赛) | 得分率(计划) | 逻辑调用 | 总 Token |"
        if has_regret
        else "| 组别 | 残局命中 (完成/计划) | 残局准确率 (完成) | 对局完赛/计划 | 胜/和/负 | 积分 | 得分率 (完赛) | 得分率 (计划) | 逻辑调用 | 总 Token |"
    )
    sep_cols = (
        "| --- | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: |"
        if has_regret
        else "| --- | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: |"
    )
    lines = [
        f"# AGE-Gomoku 统一评测报告 (`{result_v2['experiment_id']}`)",
        "",
        f"- **Schema 版本**：`{result_v2['schema_version']}` | **运行模式**：`{result_v2['source_kind']}` | **Git 提交**：`{result_v2['git_commit']}`",
        f"- **模型**：`{proto['model']}` | **题库**：`{proto.get('puzzle_suite') or '无'}`（传递题面目标：`{proto['use_puzzle_objective']}`，候选半径：`{proto['puzzle_candidate_radius']}`）",
        f"- **对弈协议**：开局=`{proto['opening_mode']}`，对手=`{', '.join(proto['opponents']) or '无'}`，候选半径=`{proto['arena_candidate_radius']}`，种子=`{proto['seeds']}`",
        "",
        "## 分组评测汇总",
        "",
        header_cols,
        sep_cols,
    ]
    for arm_name, arm in result_v2["arms"].items():
        p = arm["puzzles"]
        a = arm["arena"]
        t = arm["telemetry"]
        p_hit_str = (
            f"{p['exact_hits']}/{p['scored']} ({p['completed']}/{p['planned']})"
            if p and p["planned"] > 0 and p["exact_hits"] is not None
            else "—"
        )
        p_acc_str = (
            f"{p['exact_accuracy_completed'] * 100:.1f}%"
            if p and p["exact_accuracy_completed"] is not None
            else "—"
        )
        if a and a["planned_games"] > 0:
            a_comp_str = f"{a['completed_games']}/{a['planned_games']}"
            a_wdl_str = f"{a['wins']}/{a['draws']}/{a['losses']}"
            a_pts_str = f"{a['points']:.1f}"
            a_sr_comp = f"{a['score_rate_completed'] * 100:.1f}%" if a["score_rate_completed"] is not None else "—"
            a_sr_plan = f"{a['score_rate_planned'] * 100:.1f}%" if a["score_rate_planned"] is not None else "—"
        else:
            a_comp_str = a_wdl_str = a_pts_str = a_sr_comp = a_sr_plan = "—"
        calls_str = f"{t['logical_api_calls']:,}" if t["logical_api_calls"] is not None else "—"
        tok_str = f"{t['total_tokens']:,}" if t["total_tokens"] is not None else "—"
        if has_regret:
            near_str = f"{p['near_optimal_100']}/{p['completed']}" if p.get("near_optimal_100") is not None else "—"
            med_str = f"{p['median_regret']:.1f}" if p.get("median_regret") is not None else "—"
            lines.append(
                f"| {arm_name} | {p_hit_str} | {near_str} | {med_str} | {a_comp_str} | {a_wdl_str} | "
                f"{a_pts_str} | {a_sr_comp} | {a_sr_plan} | {calls_str} | {tok_str} |"
            )
        else:
            lines.append(
                f"| {arm_name} | {p_hit_str} | {p_acc_str} | {a_comp_str} | {a_wdl_str} | "
                f"{a_pts_str} | {a_sr_comp} | {a_sr_plan} | {calls_str} | {tok_str} |"
            )
    lines.append("")
    return "\n".join(lines)


def run_unified_evaluation(
    *,
    arm_specs: Mapping[str, AgentSpec],
    runtime_cfg: RuntimeConfig,
    output_dir: Path,
    benchmark: Optional[str] = "b30",
    puzzle_split: str = "holdout",
    puzzle_ids: Sequence[str] = (),
    max_puzzles: int = 0,
    run_puzzles: bool = True,
    use_puzzle_objective: bool = False,
    puzzle_candidate_radius: int = 1,
    opponents: Sequence[str] = ("greedy",),
    num_games_per_opponent: int = 2,
    seeds: Sequence[int] = (26051,),
    arena_candidate_radius: int = 2,
    opening_mode: str = "empty",
    max_moves: int = 225,
    experiment_id: Optional[str] = None,
    workers: int = 1,
    verbose_progress: bool = False,
    resume_completed_arms: bool = False,
) -> Dict[str, Any]:
    """Execute unified puzzle + paired full-game evaluation and emit Result Schema v2 artifacts."""
    if not arm_specs:
        raise ValueError("arm_specs must contain at least one arm.")
    if num_games_per_opponent < 0 or num_games_per_opponent % 2 != 0:
        raise ValueError("num_games_per_opponent must be 0 or a positive even integer.")
    if puzzle_candidate_radius < 1 or arena_candidate_radius < 1:
        raise ValueError("Candidate radii must be positive integers.")
    if workers < 1:
        raise ValueError("workers must be >= 1.")
    if opening_mode not in ("empty", "balanced_prefixes"):
        raise ValueError("opening_mode must be 'empty' or 'balanced_prefixes'.")

    canonical_opponents = [resolve_opponent_id(o) for o in opponents] if num_games_per_opponent > 0 else []
    # Fail-fast preflight check of opponent dependencies (e.g., numpy for CourseMCTS, Rapfi binary) before running puzzles
    for opp_id in canonical_opponents:
        build_unified_opponent(opp_id, seed=int(seeds[0]) if seeds else 26, runtime_cfg=runtime_cfg)

    puzzles: List[PuzzleCase] = []
    puzzle_sha256: Optional[str] = None
    puzzle_eval_tables: Dict[str, Dict[str, float]] = {}
    if run_puzzles and benchmark:
        if benchmark not in BENCHMARKS:
            raise ValueError(f"Unknown puzzle benchmark {benchmark!r}; choose from {sorted(BENCHMARKS)}.")
        bench_path = BENCHMARKS[benchmark]
        puzzle_sha256 = _sha256_file(bench_path)
        raw_bench = json.loads(bench_path.read_text(encoding="utf-8"))
        raw_items = raw_bench.get("puzzles", []) if isinstance(raw_bench, dict) else []
        for item in raw_items:
            if isinstance(item, dict) and isinstance(item.get("candidate_evals"), dict):
                puzzle_eval_tables[str(item["puzzle_id"])] = {
                    str(k): float(v) for k, v in item["candidate_evals"].items()
                }
        effective_split = puzzle_split
        if benchmark in ("b30", "gomocup-calibrated", "gomocup-hard24", "member-a-v1", "member-a-v2") and puzzle_split not in ("all", "smoke"):
            effective_split = "all" if benchmark.startswith("member-a") else "holdout"
        puzzles = select_puzzles(
            effective_split,
            puzzle_ids=tuple(puzzle_ids),
            limit=max_puzzles,
            benchmark=benchmark,
            benchmark_path=bench_path,
        )

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    exp_id = experiment_id or f"unified_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    git_commit = _git_head()

    task_types: List[str] = []
    if puzzles:
        if puzzle_eval_tables:
            task_types.append("natural_regret_puzzles")
        task_types.append("objective_puzzles" if use_puzzle_objective else "blind_tactical_puzzles")
    if canonical_opponents and num_games_per_opponent > 0:
        task_types.append("full_games")
    if not task_types:
        task_types.append("diagnostic_audit")

    pairs_per_opp = num_games_per_opponent // 2
    match_plan: List[Tuple[str, int, str, str, Tuple[str, ...]]] = []
    for opp_id in canonical_opponents:
        for pair_idx in range(pairs_per_opp):
            seed_val = int(seeds[pair_idx % len(seeds)]) + (pair_idx // len(seeds))
            if opening_mode == "balanced_prefixes":
                op_id, op_moves = DEFAULT_BALANCED_PREFIXES[pair_idx % len(DEFAULT_BALANCED_PREFIXES)]
            else:
                op_id, op_moves = ("empty", ())
            for side in ("X", "O"):
                match_plan.append((opp_id, seed_val, side, op_id, op_moves))

    arms_payload: Dict[str, Any] = {}
    arm_puzzle_rows: Dict[str, List[Dict[str, Any]]] = {}
    arm_game_rows: Dict[str, List[Dict[str, Any]]] = {}
    all_games_index: List[Dict[str, Any]] = []

    shared_semaphore = threading.BoundedSemaphore(max(1, int(runtime_cfg.max_concurrency)))
    resumed_arms: List[str] = []

    for arm_name, spec in arm_specs.items():
        cached_arm_file = out_dir / f"{arm_name}_arm_summary.json"
        cached_puz_file = out_dir / f"{arm_name}_puzzles.json"
        if resume_completed_arms and cached_arm_file.is_file():
            cached_arm = json.loads(cached_arm_file.read_text(encoding="utf-8"))
            p_ok = (not puzzles) or (
                cached_puz_file.is_file()
                and cached_arm.get("puzzles", {}).get("failed", 1) == 0
                and cached_arm.get("puzzles", {}).get("planned") == len(puzzles)
            )
            a_ok = (
                cached_arm.get("arena", {}).get("planned_games") == len(match_plan)
                and cached_arm.get("arena", {}).get("incomplete_by_actor", {}).get("transport", 0) == 0
            )
            cached_g_rows: List[Dict[str, Any]] = []
            if a_ok:
                for slot_idx, (opp_id, seed_val, side, _, _) in enumerate(match_plan):
                    gid = f"{arm_name}_{opp_id}_s{seed_val}_p{slot_idx // 2 + 1}_{side}"
                    res_path = out_dir / "games" / gid / "result.json"
                    if not res_path.is_file():
                        a_ok = False
                        break
                    cached_g_rows.append(json.loads(res_path.read_text(encoding="utf-8")))
            if p_ok and a_ok:
                arms_payload[arm_name] = cached_arm
                arm_puzzle_rows[arm_name] = (
                    list(json.loads(cached_puz_file.read_text(encoding="utf-8"))["results"])
                    if puzzles
                    else []
                )
                arm_game_rows[arm_name] = cached_g_rows
                all_games_index.extend(cached_g_rows)
                resumed_arms.append(arm_name)
                if verbose_progress:
                    print(
                        f"[unified-eval] Resumed clean arm {arm_name} from checkpoint (transport=0).",
                        file=sys.stderr,
                        flush=True,
                    )
                continue

        effective_spec = spec.with_overrides(candidate_radius=arena_candidate_radius)
        _, agent_manifest = build_unified_agent(
            effective_spec,
            runtime_cfg,
            request_semaphore=shared_semaphore,
        )
        if verbose_progress:
            print(f"[unified-eval] Starting arm {arm_name} (puzzles={len(puzzles)}, games={len(match_plan)}, workers={workers})...", file=sys.stderr, flush=True)

        p_rows: List[Dict[str, Any]] = []
        p_traces: List[TurnTrace] = []
        if puzzles:
            p_report, p_traces = _evaluate_arm_puzzles(
                lambda _spec=effective_spec: build_unified_agent(
                    _spec,
                    runtime_cfg,
                    request_semaphore=shared_semaphore,
                )[0],
                puzzles,
                use_objective=use_puzzle_objective,
                candidate_radius=puzzle_candidate_radius,
                workers=workers,
            )
            _write_json(out_dir / f"{arm_name}_puzzles.json", p_report)
            p_rows = list(p_report["results"])
            regrets: List[float] = []
            if puzzle_eval_tables:
                for r in p_rows:
                    ev_map = puzzle_eval_tables.get(str(r.get("puzzle_id")), {})
                    chosen = str(r.get("final_move") or r.get("predicted_move") or "")
                    if ev_map and r.get("outcome") != "error":
                        best_ev = max(ev_map.values())
                        mv_ev = ev_map.get(chosen)
                        reg = (best_ev - mv_ev) if mv_ev is not None else 60000.0
                        r["rapfi_best_eval"] = best_ev
                        r["rapfi_move_eval"] = mv_ev
                        r["regret"] = reg
                        regrets.append(reg)
                _write_json(out_dir / f"{arm_name}_puzzles.json", p_report)
            completed_rows = [r for r in p_rows if r.get("outcome") != "error"]
            scored_rows = [r for r in completed_rows if r.get("scored", True)]
            puzzle_metrics = build_puzzle_metrics(
                planned=len(p_rows),
                completed=len(completed_rows),
                scored=len(scored_rows),
                failed=len(p_rows) - len(completed_rows),
                legal_count=sum(1 for r in completed_rows if r.get("legal")),
                exact_hits=sum(1 for r in scored_rows if r.get("exact_hit")),
                acceptable_hits=sum(1 for r in scored_rows if r.get("acceptable_hit")),
                near_optimal_100=sum(1 for reg in regrets if reg <= 100.0) if regrets else None,
                within_50=sum(1 for reg in regrets if reg <= 50.0) if regrets else None,
                within_200=sum(1 for reg in regrets if reg <= 200.0) if regrets else None,
                mean_regret=round(sum(regrets) / len(regrets), 2) if regrets else None,
                median_regret=round(float(median(regrets)), 2) if regrets else None,
            )
            if verbose_progress:
                print(
                    f"[unified-eval] Arm {arm_name} puzzles done: "
                    f"{puzzle_metrics['exact_hits']}/{puzzle_metrics['scored']} exact ({puzzle_metrics['completed']}/{puzzle_metrics['planned']} completed)",
                    file=sys.stderr,
                    flush=True,
                )
        else:
            puzzle_metrics = build_puzzle_metrics(
                planned=0,
                completed=0,
                scored=0,
                failed=0,
                legal_count=0,
                exact_hits=None,
                acceptable_hits=None,
            )
        arm_puzzle_rows[arm_name] = p_rows

        def _run_game_slot(
            slot_item: Tuple[int, Tuple[str, int, str, str, Tuple[str, ...]]],
            _arm_name: str = arm_name,
            _spec: AgentSpec = effective_spec,
        ) -> Tuple[int, Dict[str, Any], List[TurnTrace]]:
            slot_idx, (opp_id, seed_val, side, op_id, op_moves) = slot_item
            game_agent, _ = build_unified_agent(
                _spec,
                runtime_cfg,
                request_semaphore=shared_semaphore,
            )
            opp_agent, _ = build_unified_opponent(
                opp_id,
                seed=seed_val,
                runtime_cfg=runtime_cfg,
                request_semaphore=shared_semaphore,
            )
            gid = f"{_arm_name}_{opp_id}_s{seed_val}_p{slot_idx // 2 + 1}_{side}"
            g_dir = out_dir / "games" / gid
            g_row, our_turns = _play_single_paired_game(
                agent=game_agent,
                opponent=opp_agent,
                game_id=gid,
                arm_name=_arm_name,
                opponent_id=opp_id,
                seed=seed_val,
                side=side,
                candidate_radius=arena_candidate_radius,
                max_moves=max_moves,
                opening_id=op_id,
                opening_moves=op_moves,
                game_dir=g_dir,
                run_dir=out_dir,
            )
            if verbose_progress:
                print(
                    f"[unified-eval]   Game {gid}: {g_row.get('outcome')} ({g_row.get('moves')} plies)",
                    file=sys.stderr,
                    flush=True,
                )
            return slot_idx, g_row, our_turns

        indexed_slots = list(enumerate(match_plan))
        eff_game_workers = max(1, min(int(workers), len(indexed_slots) or 1))
        slot_outputs: List[Tuple[int, Dict[str, Any], List[TurnTrace]]] = []
        if eff_game_workers <= 1:
            for s_item in indexed_slots:
                slot_outputs.append(_run_game_slot(s_item))
        else:
            with ThreadPoolExecutor(max_workers=eff_game_workers) as pool:
                futures = [pool.submit(_run_game_slot, s_item) for s_item in indexed_slots]
                for fut in as_completed(futures):
                    slot_outputs.append(fut.result())
            slot_outputs.sort(key=lambda x: x[0])

        g_rows = [gr for _, gr, _ in slot_outputs]
        g_traces: List[TurnTrace] = []
        for _, gr, tr_list in slot_outputs:
            all_games_index.append(gr)
            g_traces.extend(tr_list)

        arm_game_rows[arm_name] = g_rows
        arena_metrics = build_arena_metrics_from_games(g_rows)

        # Aggregate telemetry across puzzles + arena turns
        p_completed = [r for r in p_rows if r.get("outcome") != "error"]
        api_calls = sum(int(r.get("api_calls", 0)) for r in p_completed) + sum(t.api_calls for t in g_traces)
        prompt_tok = sum(int(r.get("prompt_tokens", 0)) for r in p_completed) + sum(t.prompt_tokens for t in g_traces)
        comp_tok = sum(int(r.get("completion_tokens", 0)) for r in p_completed) + sum(
            t.completion_tokens for t in g_traces
        )
        estimated = any(bool(r.get("token_usage_estimated")) for r in p_completed) or any(
            bool(t.token_usage_estimated) for t in g_traces
        )
        total_lat = sum(int(r.get("latency_ms", 0)) for r in p_completed) + sum(t.latency_ms for t in g_traces)
        decision_count = len(p_completed) + len(g_traces)

        fast_paths = sum(1 for r in p_completed if r.get("fast_path")) + sum(
            1 for t in g_traces if t.fast_path
        )
        forcing_guards = sum(1 for r in p_completed if r.get("forcing_guard_move")) + sum(
            1 for t in g_traces if t.forcing_guard_move
        )
        safety_retries = sum(1 for r in p_completed if r.get("safety_retried")) + sum(
            1 for t in g_traces if t.safety_retried
        )
        skill_routed = sum(1 for r in p_completed if r.get("active_skills")) + sum(
            1 for t in g_traces if t.active_skills
        )

        all_traces = [*p_traces, *g_traces]
        mem_hits = sum(1 for t in all_traces if t.memory_hits)
        mem_supps = sum(len(t.memory_added_candidates) for t in all_traces)
        ext_tool_calls = sum(
            1
            for t in all_traces
            if t.tool_records or (t.simulation_budget and t.simulation_budget.get("backend"))
        )
        def _has_rsi_inspection(tr: TurnTrace) -> bool:
            pt = getattr(tr, "policy_trace", None)
            if isinstance(pt, dict) and pt.get("status") not in (None, "not_applicable"):
                return True
            st = getattr(tr, "simulation_table", None) or {}
            for row_val in st.values():
                if isinstance(row_val, dict) and isinstance(row_val.get("d_defense_policy"), dict):
                    if row_val["d_defense_policy"].get("status") in (
                        "unrefuted_shortlist",
                        "no_unrefuted_expansion",
                        "selected_ranked_defense",
                    ):
                        return True
            return False

        def _has_rsi_override(tr: TurnTrace) -> bool:
            pt = getattr(tr, "policy_trace", None)
            if isinstance(pt, dict) and pt.get("changed_move"):
                return True
            st = getattr(tr, "simulation_table", None) or {}
            for row_val in st.values():
                if isinstance(row_val, dict) and isinstance(row_val.get("d_defense_policy"), dict):
                    dd = row_val["d_defense_policy"]
                    if dd.get("final_move") and dd.get("parent_move") and dd.get("final_move") != dd.get("parent_move"):
                        return True
            return False

        rsi_inspections = sum(1 for t in all_traces if _has_rsi_inspection(t))
        rsi_overrides = sum(1 for t in all_traces if _has_rsi_override(t))

        telemetry = build_telemetry_metrics(
            logical_api_calls=api_calls,
            wire_api_calls=api_calls,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
            token_usage_estimated=estimated,
            total_latency_ms=total_lat,
            avg_turn_latency_ms=(total_lat / decision_count) if decision_count else None,
            fast_path_triggers=fast_paths,
            forcing_guard_triggers=forcing_guards,
            safety_gate_retries=safety_retries,
            skill_routed_decisions=skill_routed,
            memory_hit_decisions=mem_hits,
            memory_candidate_supplements=mem_supps,
            external_tool_calls=ext_tool_calls,
            rsi_policy_inspections=rsi_inspections,
            rsi_policy_overrides=rsi_overrides,
        )

        arms_payload[arm_name] = {
            "agent_manifest": agent_manifest,
            "puzzles": puzzle_metrics,
            "arena": arena_metrics,
            "telemetry": telemetry,
        }
        _write_json(out_dir / f"{arm_name}_arm_summary.json", arms_payload[arm_name])
        if verbose_progress:
            print(
                f"[unified-eval] Arm {arm_name} finished: arena points={arena_metrics['points']}/{arena_metrics['planned_games']}, "
                f"tokens={telemetry['total_tokens']:,}",
                file=sys.stderr,
                flush=True,
            )

    arm_names = list(arm_specs.keys())
    pair_tuples: List[Tuple[str, str]] = []
    if "O2" in arm_specs and any(k.startswith("O") and k not in ("O0", "O1", "O2") for k in arm_names):
        # Star / Orthogonal ablation comparisons anchored on clean A-Base (O2)
        if "O0" in arm_specs and "O1" in arm_specs:
            pair_tuples.append(("O0", "O1"))
        if "O1" in arm_specs:
            pair_tuples.append(("O1", "O2"))
        for k in arm_names:
            if k not in ("O0", "O1", "O2"):
                pair_tuples.append(("O2", k))
        if "O6" in arm_specs and "O7" in arm_specs:
            pair_tuples.append(("O6", "O7"))
    else:
        pair_tuples = [(arm_names[i], arm_names[i + 1]) for i in range(len(arm_names) - 1)]

    paired_comparisons = [
        build_paired_comparison(
            left_k,
            right_k,
            left_puzzle_rows=arm_puzzle_rows[left_k],
            right_puzzle_rows=arm_puzzle_rows[right_k],
            left_game_rows=arm_game_rows[left_k],
            right_game_rows=arm_game_rows[right_k],
        )
        for left_k, right_k in pair_tuples
    ]

    protocol = {
        "task_types": task_types,
        "model": "mock-model" if runtime_cfg.mock_mode else (runtime_cfg.model or "unspecified"),
        "reflect_model": "mock-model"
        if runtime_cfg.mock_mode
        else (runtime_cfg.reflect_model or runtime_cfg.model or "unspecified"),
        "mock": runtime_cfg.mock_mode,
        "temperature": 0.0,
        "use_json_schema": runtime_cfg.use_json_schema,
        "thinking_disabled": runtime_cfg.disable_thinking,
        "puzzle_suite": benchmark if puzzles else None,
        "puzzle_split": puzzle_split if puzzles else None,
        "puzzle_sha256": puzzle_sha256,
        "use_puzzle_objective": bool(use_puzzle_objective),
        "puzzle_candidate_radius": int(puzzle_candidate_radius),
        "arena_candidate_radius": int(arena_candidate_radius),
        "opening_mode": opening_mode,
        "opponents": canonical_opponents,
        "num_games_per_opponent": num_games_per_opponent,
        "seeds": [int(s) for s in seeds],
        "swap_sides": True,
        "max_moves": int(max_moves),
        "resumed_clean_arms": resumed_arms,
        "runtime": runtime_cfg.to_public_dict(),
    }

    result_v2: Dict[str, Any] = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "experiment_id": exp_id,
        "created_at_utc": utc_now_iso(),
        "git_commit": git_commit,
        "source_kind": "mock_run" if runtime_cfg.mock_mode else "live_run",
        "original_artifact_paths": [],
        "original_artifact_sha256": {},
        "protocol": protocol,
        "arms": arms_payload,
        "paired_comparisons": paired_comparisons,
    }

    validate_result_v2(result_v2)
    _write_json(out_dir / "protocol.json", protocol)
    _write_json(out_dir / "games_index.json", {"games": all_games_index})
    _write_json(out_dir / "unified_summary.json", result_v2)
    (out_dir / "unified_summary.md").write_text(_render_markdown_summary(result_v2), encoding="utf-8")
    return result_v2


def build_specs_from_names(
    names: Sequence[str],
    *,
    external_tool_override: Optional[str] = None,
    skill_library_override: Optional[str] = None,
    memory_mode_override: Optional[str] = None,
    rsi_policy_path_override: Optional[str] = None,
) -> Dict[str, AgentSpec]:
    specs: Dict[str, AgentSpec] = {}
    for raw_name in names:
        name = raw_name.strip()
        if not name:
            continue
        spec = get_preset_spec(name)
        changes: Dict[str, Any] = {}
        if external_tool_override and external_tool_override != "none" and spec.external_tool_mode != "none":
            changes["external_tool_mode"] = external_tool_override
        if skill_library_override and spec.skill_mode != "none":
            changes["skill_library_version"] = skill_library_override
        if memory_mode_override and spec.memory_mode != "none":
            changes["memory_mode"] = memory_mode_override
        if rsi_policy_path_override and spec.rsi_policy_kind != "none":
            changes["rsi_policy_path"] = rsi_policy_path_override
        if changes:
            spec = spec.with_overrides(**changes)
        specs[name] = spec
    return specs
