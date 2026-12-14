"""Match runner, multi-game series evaluator, and M0-M5 ablation orchestrator.

提供：
- `run_match`: 运行完整 15x15 无禁手五子棋对局，记录每手 TurnTrace 并导出符合课程要求的棋盘文本日志
- `run_series`: 支持黑白交换的多局评测，汇总胜率、先后手统计、平均步数、延迟与 Token 消耗
- `run_ablation_matrix`: M0..M5 分层消融实验总控（题库准确率 + 对弈胜率 + 成本统计）
"""
from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import inspect
import json
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
import time
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

from src.arena.opponents import (
    BaselineOption3HarnessOpponent,
    RuleGreedyOpponent,
    coord_to_label,
    label_to_coord,
    render_board_ascii,
)
from src.common.schemas import GameRecord, PuzzleCase, TurnTrace

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

ABLATION_CONFIGS = {
    "M0": ("Option3_Baseline", "none", False, False),
    "M1": ("Core_Tools", "none", False, False),
    "M2": ("Plus_SafetyGate", "none", True, False),
    "M3": ("Static_Skills", "all", True, False),
    "M4": ("Dynamic_Skills", "dynamic", True, False),
    "M5": ("Full_AGE_Gomoku", "dynamic", True, True),
}


def _create_board() -> Any:
    """Create Member A's FastBoard if available, else fall back to Option 2 ChessBoard."""
    try:
        from src.common.board_utils import FastBoard

        return FastBoard(size=15, win_len=5)
    except ImportError:
        pass
    import sys

    opt2_dir = Path(__file__).resolve().parents[3] / "RL26Fall_final_project" / "Option2"
    if str(opt2_dir) not in sys.path:
        sys.path.insert(0, str(opt2_dir))
    from ChessBoard import ChessBoard  # type: ignore

    return ChessBoard(size=15, win_len=5)


def _get_candidates(board: Any, radius: int = 2) -> List[str]:
    """Return sorted legal candidate labels within Chebyshev `radius` of existing stones."""
    if not board.moves:
        center = board.size // 2
        return [coord_to_label((center, center))]
    if hasattr(board, "legal_candidates"):
        try:
            return list(board.legal_candidates(radius=radius))
        except TypeError:
            return list(board.legal_candidates())
    size = board.size
    grid = board.board
    pts = set()
    for mx, my in board.moves:
        for dx in range(-radius, radius + 1):
            nx = mx + dx
            if 0 <= nx < size:
                for dy in range(-radius, radius + 1):
                    ny = my + dy
                    if 0 <= ny < size and grid[nx][ny] == 0:
                        pts.add((nx, ny))
    if not pts:
        # Board nearly full: return any remaining empty cell
        for y in range(size):
            for x in range(size):
                if grid[x][y] == 0:
                    pts.add((x, y))
    return sorted(coord_to_label(p) for p in pts)


def _agent_name(agent: Any, default_label: str) -> str:
    if hasattr(agent, "name") and getattr(agent, "name"):
        return str(getattr(agent, "name"))
    cls_name = type(agent).__name__
    if cls_name == "function":
        return getattr(agent, "__name__", default_label)
    return cls_name or default_label


def _invoke_agent(agent: Any, board: Any, options: List[str], turn_idx: int) -> Tuple[str, TurnTrace]:
    """Invoke any compatible agent (GomokuHarnessEngine, BaseOpponent, or callable)."""
    side_str = "X" if board.now_playing == 1 else "O"
    last_opp = coord_to_label(board.moves[-1]) if board.moves else None
    t0 = time.perf_counter()

    if hasattr(agent, "choose_move"):
        result = agent.choose_move(board, options)
    elif callable(agent):
        result = agent(board, options)
    else:
        raise TypeError(f"Agent {agent!r} must implement choose_move(board, options) or be callable.")

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    move: str
    trace: Optional[TurnTrace] = None
    if isinstance(result, tuple) and len(result) == 2:
        move_raw, trace_raw = result
        move = str(move_raw).strip().upper()
        if isinstance(trace_raw, TurnTrace):
            trace = trace_raw
        elif isinstance(trace_raw, dict):
            trace = TurnTrace.from_dict(trace_raw)
    elif isinstance(result, TurnTrace):
        trace = result
        move = result.final_move.strip().upper()
    elif isinstance(result, dict):
        move = str(result.get("move") or result.get("final_move") or "").strip().upper()
        if "turn" in result:
            trace = TurnTrace.from_dict(result)
    else:
        move = str(result).strip().upper()
        maybe_trace = getattr(agent, "last_trace", None)
        if isinstance(maybe_trace, TurnTrace) and maybe_trace.final_move.strip().upper() == move:
            trace = maybe_trace

    if trace is None:
        trace = TurnTrace(
            turn=turn_idx,
            side=side_str,
            last_opponent_move=last_opp,
            phase="opening" if turn_idx <= 4 else "midgame",
            final_move=move,
            rationale=f"Selected by {_agent_name(agent, 'Agent')}.",
            latency_ms=elapsed_ms,
        )
    else:
        trace.turn = turn_idx
        trace.side = side_str
        trace.final_move = move
        if trace.last_opponent_move is None:
            trace.last_opponent_move = last_opp
        if trace.latency_ms == 0 and elapsed_ms > 0:
            trace.latency_ms = elapsed_ms

    return move, trace


def _find_highlight_turn(turns: List[TurnTrace]) -> Optional[Dict[str, Any]]:
    """Identify the single most influential Harness turn for course report & log summary."""
    best_score = -1
    best_info: Optional[Dict[str, Any]] = None
    for t in turns:
        score = 0
        reasons: List[str] = []
        if t.safety_retried:
            score += 50
            reasons.append(f"Safety Gate intercepted risky draft ({t.safety_reason or 'unsafe move'})")
        if t.memory_hits:
            score += 40
            reasons.append(f"D4 Memory retrieved {len(t.memory_hits)} historical blunder case(s)")
        if t.proposed_moves and t.final_move and t.proposed_moves[0] != t.final_move:
            score += 30
            reasons.append(f"Multi-ply verification changed draft {t.proposed_moves[0]} -> {t.final_move}")
        if t.fast_path:
            if t.fast_path == "opening_center":
                score += 3
            else:
                score += 25
            reasons.append(f"Fast-Path tactical execution ({t.fast_path})")
        if t.active_skills:
            score += 12 + (10 if t.phase in ("urgent_defense", "attack") else 0)
            reasons.append(f"Dynamic Skills routed: {', '.join(t.active_skills)}")
        if t.simulation_table:
            score += 6
        if t.api_calls > 0:
            score += 5
        if score > best_score and reasons:
            best_score = score
            best_info = {
                "turn": t.turn,
                "side": t.side,
                "move": t.final_move,
                "impact_score": score,
                "reasons": reasons,
                "rationale": t.rationale,
            }
    return best_info


def _write_course_board_log(record: GameRecord, board_snapshots: List[Tuple[int, str, str, str, TurnTrace]], log_path: str) -> str:
    """Write a complete step-by-step board log strictly matching course submission requirements."""
    out = Path(log_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    winner_cn = {1: "黑胜 (Black X Wins)", -1: "白胜 (White O Wins)", 0: "和棋 (Draw)"}.get(record.winner, "未知")
    lines: List[str] = [
        "=" * 68,
        f"AGE-Gomoku 完整对局日志 (15x15 无禁手五子棋)",
        f"对局编号 (Game ID): {record.game_id}",
        f"黑方 (X): {record.black_agent}",
        f"白方 (O): {record.white_agent}",
        f"记录时间 (UTC): {record.metadata.get('timestamp_utc', '')}",
        "=" * 68,
        "",
    ]

    for ply, color_cn, move, ascii_board, trace in board_snapshots:
        lines.append(f"第 {ply} 手　{color_cn} {move}")
        notes: List[str] = []
        if trace.fast_path:
            notes.append(f"FastPath={trace.fast_path}")
        if trace.active_skills:
            notes.append(f"Skills={','.join(trace.active_skills)}")
        if trace.memory_hits:
            notes.append(f"MemoryHits={','.join(trace.memory_hits)}")
        if trace.proposed_moves:
            notes.append(f"Proposed={','.join(trace.proposed_moves)}")
        if trace.safety_retried:
            notes.append(f"[SAFETY RETRY: {trace.safety_reason or 'blocked unsafe draft'}]")
        if notes:
            lines.append("  [Harness] " + " | ".join(notes))
        if trace.rationale:
            lines.append(f"  [Rationale] {trace.rationale}")
        lines.append(ascii_board)
        lines.append("")

    lines.append("=" * 68)
    lines.append(f"终局　{winner_cn} | 总手数: {record.total_moves}")
    total_api = sum(t.api_calls for t in record.turns)
    total_in = sum(t.prompt_tokens for t in record.turns)
    total_out = sum(t.completion_tokens for t in record.turns)
    latencies = [t.latency_ms for t in record.turns if t.latency_ms > 0]
    avg_lat = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
    lines.append(
        f"统计: API Calls={total_api}, Prompt Tokens={total_in}, Completion Tokens={total_out}, Avg Latency={avg_lat}ms"
    )
    highlight = record.metadata.get("highlight_turn")
    if highlight:
        lines.append("-" * 68)
        lines.append(
            f"关键框架影响回合 (Most Influential Framework Turn): 第 {highlight['turn']} 手 ({highlight['side']} {highlight['move']})"
        )
        for r in highlight.get("reasons", []):
            lines.append(f"  - {r}")
        if highlight.get("rationale"):
            lines.append(f"  说明: {highlight['rationale']}")
    lines.append("=" * 68)

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(out)


def run_match(
    black_agent: Any,
    white_agent: Any,
    game_id: Optional[str] = None,
    candidate_radius: int = 2,
    log_path: Optional[str] = None,
    verbose: bool = False,
    max_moves: int = 225,
) -> GameRecord:
    """Run a full 15x15 freestyle Gomoku match and return a rich GameRecord.

    Args:
        black_agent: Agent playing Black (X, first mover).
        white_agent: Agent playing White (O, second mover).
        game_id: Optional identifier string; auto-generated if omitted.
        candidate_radius: Chebyshev radius around existing stones for legal candidate pool.
        log_path: Optional path to write the step-by-step course board log (.txt).
        verbose: If True, stream every move and board state to stdout.
        max_moves: Safety cap on total plies (default 225 = full 15x15 board).

    Returns:
        GameRecord with full move list, TurnTrace list, and match metadata.
    """
    board = _create_board()
    gid = game_id or f"game_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    black_name = _agent_name(black_agent, "Black")
    white_name = _agent_name(white_agent, "White")

    if hasattr(black_agent, "reset_traces"):
        black_agent.reset_traces()
    if hasattr(white_agent, "reset_traces"):
        white_agent.reset_traces()

    moves_list: List[str] = []
    turns_list: List[TurnTrace] = []
    board_snapshots: List[Tuple[int, str, str, str, TurnTrace]] = []
    started_at = datetime.now(timezone.utc).isoformat()

    while not board.is_ended() and len(board.moves) < max_moves:
        ply = len(board.moves) + 1
        options = _get_candidates(board, radius=candidate_radius)
        if not options:
            break

        is_black = board.now_playing == 1
        current_agent = black_agent if is_black else white_agent
        color_cn = "黑" if is_black else "白"

        move, trace = _invoke_agent(current_agent, board, options, ply)
        coord = label_to_coord(move)
        if move not in options or not board.is_legal(coord):
            raise ValueError(
                f"Illegal move {move!r} from {black_name if is_black else white_name} at turn {ply}. "
                f"Expected one of {options[:10]}..."
            )

        board.play_stone(coord)
        ascii_after = render_board_ascii(board)
        trace.board_ascii = ascii_after

        moves_list.append(move)
        turns_list.append(trace)
        board_snapshots.append((ply, color_cn, move, ascii_after, trace))

        if verbose:
            print(f"第 {ply} 手　{color_cn} {move}\n{ascii_after}\n", flush=True)

    # Ensure winner is finalized
    board.is_ended()
    winner = int(getattr(board, "winner", 0))
    if verbose:
        print("终局　" + {1: "黑胜", -1: "白胜", 0: "和棋"}.get(winner, "和棋"), flush=True)

    highlight = _find_highlight_turn(turns_list)
    metadata: Dict[str, Any] = {
        "timestamp_utc": started_at,
        "candidate_radius": candidate_radius,
        "highlight_turn": highlight,
    }

    record = GameRecord(
        game_id=gid,
        black_agent=black_name,
        white_agent=white_name,
        winner=winner,
        total_moves=len(moves_list),
        moves=moves_list,
        turns=turns_list,
        metadata=metadata,
    )

    if log_path:
        written = _write_course_board_log(record, board_snapshots, log_path)
        record.metadata["log_path"] = written

    return record


def _call_factory(factory: Callable[..., Any], game_idx: int) -> Any:
    """Instantiate an agent via a 0-arg or 1-arg (game_idx) factory."""
    try:
        sig = inspect.signature(factory)
        params = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
    except (TypeError, ValueError):
        return factory()
    if params:
        return factory(game_idx)
    return factory()


def run_series(
    agent_factory: Callable[..., Any],
    opponent_factory: Callable[..., Any],
    num_games: int = 4,
    swap_sides: bool = True,
    candidate_radius: int = 2,
    log_dir: Optional[str] = None,
    verbose: bool = False,
    on_game: Optional[Callable[[GameRecord, Dict[str, Any]], None]] = None,
    game_id_prefix: str = "series",
) -> Dict[str, Any]:
    """Run a multi-game series (optionally swapping Black/White) and aggregate metrics.

    Args:
        agent_factory: Callable creating the evaluated agent (accepts 0 args or `game_idx`).
        opponent_factory: Callable creating the opponent (accepts 0 args or `game_idx`).
        num_games: Number of games to play.
        swap_sides: If True, even games put our agent as Black, odd games as White.
        candidate_radius: Candidate search radius passed to `run_match`.
        log_dir: Optional directory where per-game `.txt` logs are saved.
        verbose: Whether to print board states during play.
        on_game: Optional callback to persist each completed record with its summary.
        game_id_prefix: Identifies the evaluation that owns these games.

    Returns:
        Aggregated statistics dictionary including `win_rate`, `as_black`, `as_white`,
        `avg_moves`, `avg_latency_ms`, `total_tokens`, and `records`.
    """
    wins = 0
    losses = 0
    draws = 0
    black_stats = {"games": 0, "wins": 0, "losses": 0, "draws": 0}
    white_stats = {"games": 0, "wins": 0, "losses": 0, "draws": 0}
    records: List[GameRecord] = []
    game_summaries: List[Dict[str, Any]] = []

    agent_latencies: List[int] = []
    total_api_calls = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    safety_retries = 0
    memory_hits_turns = 0

    for i in range(num_games):
        our_agent = _call_factory(agent_factory, i)
        opp_agent = _call_factory(opponent_factory, i)
        our_side = 1 if (not swap_sides or i % 2 == 0) else -1
        our_side_str = "X" if our_side == 1 else "O"

        gid = f"{game_id_prefix}_g{i + 1:02d}_{'B' if our_side == 1 else 'W'}"
        log_path = str(Path(log_dir) / f"{gid}.txt") if log_dir else None

        if our_side == 1:
            rec = run_match(our_agent, opp_agent, game_id=gid, candidate_radius=candidate_radius, log_path=log_path, verbose=verbose)
        else:
            rec = run_match(opp_agent, our_agent, game_id=gid, candidate_radius=candidate_radius, log_path=log_path, verbose=verbose)

        rec.metadata["our_side"] = our_side_str
        rec.metadata["seed"] = getattr(opp_agent, "seed", None)
        records.append(rec)
        side_bucket = black_stats if our_side == 1 else white_stats
        side_bucket["games"] += 1

        if rec.winner == our_side:
            wins += 1
            side_bucket["wins"] += 1
            outcome = "win"
        elif rec.winner == -our_side:
            losses += 1
            side_bucket["losses"] += 1
            outcome = "loss"
        else:
            draws += 1
            side_bucket["draws"] += 1
            outcome = "draw"

        # Aggregate telemetry strictly for our evaluated agent's turns
        for t in rec.turns:
            if t.side == our_side_str:
                total_api_calls += t.api_calls
                total_prompt_tokens += t.prompt_tokens
                total_completion_tokens += t.completion_tokens
                if t.latency_ms > 0:
                    agent_latencies.append(t.latency_ms)
                if t.safety_retried:
                    safety_retries += 1
                if t.memory_hits:
                    memory_hits_turns += 1

        game_summaries.append(
            {
                "game_id": rec.game_id,
                "our_side": our_side_str,
                "black_agent": rec.black_agent,
                "white_agent": rec.white_agent,
                "winner": rec.winner,
                "outcome": outcome,
                "total_moves": rec.total_moves,
            }
        )
        if on_game is not None:
            on_game(rec, game_summaries[-1])

    total_games = max(len(records), 1)
    black_stats["win_rate"] = round(black_stats["wins"] / black_stats["games"], 4) if black_stats["games"] else 0.0
    white_stats["win_rate"] = round(white_stats["wins"] / white_stats["games"], 4) if white_stats["games"] else 0.0

    return {
        "total_games": len(records),
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate": round(wins / total_games, 4) if records else 0.0,
        "score_rate": round((wins + 0.5 * draws) / total_games, 4) if records else 0.0,
        "as_black": black_stats,
        "as_white": white_stats,
        "avg_moves": round(sum(r.total_moves for r in records) / total_games, 2) if records else 0.0,
        "avg_latency_ms": round(sum(agent_latencies) / len(agent_latencies), 2) if agent_latencies else 0.0,
        "total_api_calls": total_api_calls,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_tokens": total_prompt_tokens + total_completion_tokens,
        "safety_retries": safety_retries,
        "memory_hits_turns": memory_hits_turns,
        "game_summaries": game_summaries,
        "records": records,
    }


def _write_ablation_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
    try:
        pending.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def _input_hash(value: Any) -> str:
    serialized = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _archive_ablation_game(
    record: GameRecord, summary: Dict[str, Any], directory: Path, run_dir: Path
) -> None:
    from src.viz.game_jsonl import write_game_jsonl
    from src.viz.html_replay import export_game_html

    stem = directory / record.game_id
    paths = {suffix: stem.with_suffix(f".{suffix}") for suffix in ("txt", "json", "jsonl", "html")}
    summary["files"] = {extension: path.relative_to(run_dir).as_posix() for extension, path in paths.items()}
    record.metadata["log_path"] = summary["files"]["txt"]
    _write_ablation_json(paths["json"], record.to_dict())
    write_game_jsonl(record, paths["jsonl"])
    export_game_html(record, str(paths["html"]))


def run_ablation_matrix(
    llm_client_factory: Callable[[], Any],
    skill_library: Optional[Any] = None,
    memory_store: Optional[Any] = None,
    puzzles: Optional[List[PuzzleCase]] = None,
    opponent_factory: Optional[Callable[..., Any]] = None,
    num_games: int = 2,
    configs: Optional[List[str]] = None,
    candidate_radius: int = 2,
    output_json_path: Optional[str] = None,
    *,
    seed: int = 26,
    forcing_proof: bool = False,
    evaluation_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate M0–M5 against the same puzzles and paired match plan.

    The opponent factory receives a pair index. Construct a fresh opponent per
    call, with the same seed for both colors in that pair.
    """
    from benchmarks.puzzles.puzzle_runner import evaluate_puzzles
    from benchmarks.puzzles.skill_experiment import score_completed, summarize_results
    from src.core.engine import GomokuHarnessEngine
    from src.skills.loader import SkillLibrary
    from src.skills.router import SkillRouter

    selected = configs or list(ABLATION_CONFIGS)
    if len(set(selected)) != len(selected) or any(tag not in ABLATION_CONFIGS for tag in selected):
        raise ValueError(f"Expected distinct ablation configs from {', '.join(ABLATION_CONFIGS)}.")
    if num_games < 0 or num_games % 2:
        raise ValueError("Ablation games must be zero or a positive even number.")

    output = Path(output_json_path).resolve() if output_json_path else None
    run_dir = None
    history = None
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        run_dir = Path(mkdtemp(prefix="run_", dir=output.parent))
        history = run_dir / output.name

    skill_snapshot = skill_library.snapshot() if skill_library is not None else {}
    if run_dir is not None and skill_library is not None:
        skill_library = SkillLibrary(str(run_dir / "skills"))
        skill_library.restore(skill_snapshot)

    memory = deepcopy(memory_store)
    if memory is not None:
        memory.store_path = None
    memory_reader = SimpleNamespace(retrieve=memory.retrieve) if memory is not None else None
    memory_snapshot = {
        "patch_size": memory.patch_size if memory is not None else None,
        "cases": [case.to_dict() for case in memory.cases] if memory is not None else [],
    }
    puzzle_snapshot = [puzzle.to_dict() for puzzle in puzzles] if puzzles is not None else []
    pair_seeds = [seed + pair for pair in range(num_games // 2)]
    game_plan = [
        {"game_index": idx, "pair": idx // 2 + 1, "seed": pair_seeds[idx // 2], "our_side": "X" if idx % 2 == 0 else "O"}
        for idx in range(num_games)
    ]
    opponents = opponent_factory or (lambda pair: RuleGreedyOpponent(seed=pair_seeds[pair]))
    if run_dir is not None:
        _write_ablation_json(run_dir / "puzzle_inputs.json", puzzle_snapshot)

    def options(tag: str) -> Dict[str, Any]:
        name, mode, safety, use_memory = ABLATION_CONFIGS[tag]
        return {
            "name": f"{tag}_{name}",
            "agent": "option3_adapter" if tag == "M0" else "age_gomoku",
            "uses_puzzle_objective_when_present": tag != "M0",
            "simulation_depth": 1 if tag == "M0" else 2,
            "fast_path": tag != "M0",
            "safety_gate": safety,
            "skill_mode": mode if skill_library is not None else "none",
            "memory_enabled": use_memory and memory_reader is not None,
            "forcing_proof": tag != "M0" and forcing_proof,
        }

    def make_agent(tag: str, settings: Dict[str, Any]) -> Any:
        client = llm_client_factory()
        if tag == "M0":
            return BaselineOption3HarnessOpponent(client, name=settings["name"])
        mode = settings["skill_mode"]
        router = SkillRouter(library=skill_library, mode=mode) if mode != "none" else None
        engine = GomokuHarnessEngine(
            llm_client=client,
            skill_router=router,
            memory_store=memory_reader if settings["memory_enabled"] else None,
            enable_fast_path=settings["fast_path"],
            enable_tools=True,
            enable_safety_gate=settings["safety_gate"],
            enable_skills=router is not None,
            enable_memory=settings["memory_enabled"],
            enable_forcing_proof=settings["forcing_proof"],
            candidate_radius=candidate_radius,
            sim_depth=settings["simulation_depth"],
        )
        engine.name = settings["name"]
        return engine

    rows = [
        "| Config | Puzzle Exact | Puzzle Acceptable | Arena Win Rate | Arena W-L-D | Avg Moves | Total Tokens | Status |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "configs": selected,
        "evaluation": {
            **(evaluation_config or {}),
            "arena_candidate_radius": candidate_radius,
            "puzzle_candidates": "board_candidates (fixed puzzle runner protocol)",
            "game_plan": game_plan,
            "puzzle_ids": [puzzle["puzzle_id"] for puzzle in puzzle_snapshot],
            "selected_puzzles_sha256": _input_hash(puzzle_snapshot),
            "puzzle_inputs": "puzzle_inputs.json" if run_dir is not None else None,
            "skill_sha256": _input_hash(skill_snapshot),
            "skill_snapshot": "skills" if run_dir is not None and skill_library is not None else None,
            "skill_versions": {card.skill_id: card.version for card in skill_library.list_skills()}
            if skill_library is not None else {},
            "memory_sha256": _input_hash(memory_snapshot),
            "memory_cases": len(memory_snapshot["cases"]),
        },
        "results": {},
        "markdown_table": "\n".join(rows),
    }
    if history is not None:
        report.update(run_dir=str(run_dir), output_json_path=str(history))
        _write_ablation_json(history, report)

    for tag in selected:
        settings = options(tag)
        entry = {"config": tag, "settings": settings, "status": "completed", "errors": []}
        run_games = []
        exact_score = acceptable_score = "-"

        if puzzles is not None:
            try:
                raw = evaluate_puzzles(make_agent(tag, settings), puzzles=puzzles)
            except Exception as exc:
                entry["errors"].append({"stage": "puzzles", "error": f"{type(exc).__name__}: {exc}"})
            else:
                cases = raw["results"]
                counts = summarize_results(cases)
                summary = {**counts, "token_usage": raw["token_usage"], "avg_latency_ms": raw["avg_latency_ms"]}
                score_completed(summary, counts)
                by_category = {}
                for category in raw["by_category"]:
                    category_counts = summarize_results([case for case in cases if case["category"] == category])
                    score_completed(category_counts, category_counts)
                    by_category[category] = category_counts
                summary["by_category"] = by_category
                summary["requested"] = len(puzzles)
                entry["puzzles"] = summary
                error_ids = [case["puzzle_id"] for case in cases if case["outcome"] == "error"]
                row_ids = [case["puzzle_id"] for case in cases]
                if error_ids or row_ids != report["evaluation"]["puzzle_ids"]:
                    entry["errors"].append({"stage": "puzzles", "failed_puzzle_ids": error_ids})
                completed = counts["completed"]
                if completed:
                    exact_score = f"{counts['exact_hits']}/{completed}"
                    acceptable_score = f"{counts['acceptable_hits']}/{completed}"
                if run_dir is not None:
                    relative = f"{tag}/puzzles.json"
                    summary["file"] = relative
                    _write_ablation_json(run_dir / relative, {"summary": summary, "results": cases})

        def record_game(record: GameRecord, summary: Dict[str, Any]) -> None:
            plan = game_plan[len(run_games)]
            summary.update(plan)
            record.metadata.update(plan)
            record.metadata["ablation_config"] = tag
            if run_dir is not None:
                _archive_ablation_game(record, summary, run_dir / tag / "games", run_dir)
            run_games.append(summary)

        if num_games:
            try:
                series = run_series(
                    agent_factory=lambda _idx: make_agent(tag, settings),
                    opponent_factory=lambda idx: _call_factory(opponents, idx // 2),
                    num_games=num_games,
                    swap_sides=True,
                    candidate_radius=candidate_radius,
                    log_dir=str(run_dir / tag / "games") if run_dir is not None else None,
                    on_game=record_game,
                )
            except Exception as exc:
                entry["errors"].append(
                    {"stage": "arena", "game": game_plan[len(run_games)], "error": f"{type(exc).__name__}: {exc}"}
                )
                entry["arena"] = {"requested": num_games, "total_games": len(run_games), "game_summaries": run_games}
            else:
                entry["arena"] = {key: value for key, value in series.items() if key != "records"}

        if entry["errors"]:
            entry["status"] = "incomplete"
        report["results"][tag] = entry
        arena = entry.get("arena", {})
        win_rate = f"{arena['win_rate'] * 100:.1f}%" if "win_rate" in arena else "-"
        wld = f"{arena['wins']}-{arena['losses']}-{arena['draws']}" if "wins" in arena else "-"
        avg_moves = f"{arena['avg_moves']:.1f}" if "avg_moves" in arena else "-"
        puzzle_tokens = entry.get("puzzles", {}).get("token_usage", {}).get("total_tokens", 0)
        tokens = puzzle_tokens + arena.get("total_tokens", 0)
        rows.append(
            f"| {tag} | {exact_score} | {acceptable_score} | {win_rate} | {wld} | "
            f"{avg_moves} | {tokens} | {entry['status']} |"
        )
        report["markdown_table"] = "\n".join(rows)
        if history is not None:
            _write_ablation_json(history, report)

    report["status"] = "completed" if all(row["status"] == "completed" for row in report["results"].values()) else "incomplete"
    if history is not None:
        _write_ablation_json(history, report)
        _write_ablation_json(output, report)
    return report
