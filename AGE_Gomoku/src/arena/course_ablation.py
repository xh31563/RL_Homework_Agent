"""Run the course M0–M5 matrix on the integrated A/B/C/D implementation."""
from __future__ import annotations

import argparse
from dataclasses import replace
from functools import lru_cache
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import FunctionType, SimpleNamespace

from benchmarks.puzzles.puzzle_runner import evaluate_puzzles, load_puzzles
from src.arena import evaluator
from src.arena.course_mcts import CourseMCTSOpponent
from src.arena.opponents import RandomAdjacentOpponent, RuleGreedyOpponent
from src.common.board_utils import FastBoard
from src.common.schemas import TurnTrace
from src.core import llm_client
from src.core.engine import GomokuHarnessEngine
from src.evolution.defense_policy import DefenseEngine, DefensePolicy
from src.evolution.policy_runtime import A_ENHANCEMENT_FLAGS, policy_runtime
from src.memory.episodes import CombinedMemoryStore, LocalSummaryStore, WholeGameMemoryStore
from src.skills.loader import SkillLibrary
from src.skills.router import SkillRouter

__author__ = "Member D (Arena, RSI Evolution & Visualization)"

PROJECT = Path(__file__).resolve().parents[2]
ROOT = PROJECT.parent
COURSE = ROOT / "RL26Fall_final_project"
D_OUTPUT = PROJECT / "outputs/member_d"
SKILLS = PROJECT / "src/skills/library_tactical_v3"
C_MEMORY = ROOT / "docs/results/memories"
GROUPS = ("M0", "M1", "M2", "M3", "M4", "M5")
OPPONENTS = ("random", "greedy", "mcts200", "mcts500", "option3")


@lru_cache(maxsize=1)
def _course_functions():
    prior = sys.path[:]
    try:
        namespace = runpy.run_path(str(COURSE / "Option3/harness.py"))
    finally:
        sys.path[:] = prior
    return namespace["ask_model"], namespace["choose_move"]


def _with_globals(function, **changes):
    return FunctionType(function.__code__, {**function.__globals__, **changes},
                        function.__name__, function.__defaults__)


class CourseAgent:
    """Preserve the original Option2/3 decisions and share the matrix transport."""

    def __init__(self, harness, mock):
        self.harness = harness
        self.mock = mock
        self.name = "Course Option3" if harness else "Course Option2"
        self.last_trace = None

    def choose_move(self, board, options):
        original_ask, original_harness = _course_functions()
        trace = TurnTrace(turn=len(board.moves) + 1, side="X" if board.now_playing == 1 else "O")
        self.last_trace = trace
        drafts = []

        def send(request, timeout):
            trace.api_calls += 1
            if self.mock:
                trace.token_usage_estimated = True
                return BytesIO(json.dumps({
                    "choices": [{"message": {"content": json.dumps({"move": options[0]})}}],
                }).encode())
            with llm_client.urlopen(request, timeout=timeout) as response:
                raw = response.read()
            usage = json.loads(raw).get("usage") or {}
            trace.prompt_tokens += usage.get("prompt_tokens", 0)
            trace.completion_tokens += usage.get("completion_tokens", 0)
            return BytesIO(raw)

        environ = os.environ
        if self.mock:
            environ = {"GOMOKU_BASE_URL": "https://offline.invalid",
                       "GOMOKU_MODEL": "mock", "GOMOKU_JSON_SCHEMA": "0"}
        ask = _with_globals(original_ask, urlopen=send, os=SimpleNamespace(environ=environ))

        def record_ask(position, candidates, feedback=""):
            choice = ask(position, candidates, feedback)
            drafts.append(choice)
            return choice

        if self.harness:
            simulate = original_harness.__globals__["simulate"]

            def record_simulate(position, move):
                result = simulate(position, move)
                trace.simulation_table[move] = result
                return result

            choose = _with_globals(original_harness, ask_model=record_ask,
                                   simulate=record_simulate, print=lambda *args, **kwargs: None)
        else:
            choose = record_ask
        trace.final_move = trace.model_selected_move = choose(board, options)
        trace.model_proposed_moves = trace.proposed_moves = drafts[:1]
        return trace.final_move, trace


def build_agent(group, *, mock, skill_library, empty_cases, local_plans, whole_games, policy):
    if group not in GROUPS:
        raise ValueError(f"Unknown course group {group!r}")
    if group in ("M0", "M1"):
        return CourseAgent(group == "M1", mock)
    if any(os.environ.get(flag) != "1" for flag in A_ENHANCEMENT_FLAGS):
        raise ValueError("All five Member A enhancements must be enabled for M2–M5.")
    skill_enabled = group in ("M3", "M4", "M5")
    memory_enabled = group in ("M4", "M5")
    store = None
    if memory_enabled:
        store = CombinedMemoryStore(LocalSummaryStore(empty_cases, local_plans),
                                    WholeGameMemoryStore(whole_games))
    engine = GomokuHarnessEngine(
        llm_client.LLMClient(mock_mode=mock),
        skill_router=SkillRouter(skill_library, mode="dynamic", max_skills=2) if skill_enabled else None,
        enable_skills=skill_enabled, enable_forcing_proof=skill_enabled,
        memory_store=store, enable_memory=memory_enabled,
        # Share the C candidate-preservation policy and budget across core groups.
        preserve_memory_candidates=True, sim_depth=3,
        continuation_node_budget=112, continuation_max_plies=12,
    )
    engine.name = group
    return DefenseEngine(engine, policy) if group == "M5" else engine


def effective_config(agent):
    if isinstance(agent, CourseAgent):
        return {"entry": agent.name, "a_enhancements": dict.fromkeys(A_ENHANCEMENT_FLAGS, False),
                "skills": False, "forcing_proof": False, "memory": None, "rsi": False}
    rsi = isinstance(agent, DefenseEngine)
    core = agent.engine if rsi else agent
    store = core.memory_store
    return {
        "entry": type(core).__name__,
        "a_enhancements": dict(zip(A_ENHANCEMENT_FLAGS, (
            core.enable_context_replay, core.enable_evidence_bound,
            os.environ.get("GOMOKU_A_PERCEPTION") == "1",
            os.environ.get("GOMOKU_A_LOOKAHEAD") == "1", core.enable_adaptive_budget,
        ))),
        "skills": core.skill_router.mode if core.enable_skills else False,
        "forcing_proof": core.enable_forcing_proof,
        "memory": None if store is None else {
            "implementation": type(store).__name__, "local_plans": len(store.local.plans),
            "whole_games": len(store.whole.episodes), "legacy_cases": len(store.local.legacy),
            "writes": False,
        },
        "candidate_preservation": core.preserve_memory_candidates,
        "continuation_nodes": core.continuation_node_budget,
        "continuation_max_plies": core.continuation_max_plies,
        "candidate_analyzer": type(core.candidate_analyzer).__name__ if core.candidate_analyzer is not None else None,
        "rsi": rsi,
    }


def _opponent(kind, seed, mock):
    if kind == "option3":
        return CourseAgent(True, mock)
    if kind == "random":
        return RandomAdjacentOpponent(seed)
    if kind == "greedy":
        return RuleGreedyOpponent(seed)
    return CourseMCTSOpponent(int(kind[4:]), seed)


def _play(agent, opponent, directory, group, kind, seed, side):
    game_id = f"{group}_{kind}_{seed}_{side}"
    folder = directory / "games" / game_id
    folder.mkdir(parents=True)
    row = {"game_id": game_id, "group": group, "opponent": kind, "seed": seed, "side": side}
    black, white = (agent, opponent) if side == "X" else (opponent, agent)
    try:
        record = evaluator.run_match(black, white, game_id=game_id,
                                     log_path=str(folder / f"{game_id}.txt"))
    except (ValueError, RuntimeError) as exc:
        row.update(completed=False, error=str(exc))
    else:
        turns = [turn for turn in record.turns if turn.side == side]
        completed = FastBoard.from_move_labels(record.moves).is_ended()
        our_side = 1 if side == "X" else -1
        outcome = {our_side: "win", 0: "draw", -our_side: "loss"}[record.winner]
        row.update(completed=completed, winner=record.winner, moves=record.total_moves,
                   outcome=outcome if completed else "incomplete",
                   api_calls=sum(turn.api_calls for turn in turns),
                   prompt_tokens=sum(turn.prompt_tokens for turn in turns),
                   completion_tokens=sum(turn.completion_tokens for turn in turns),
                   latency_ms=sum(turn.latency_ms for turn in turns))
        record.metadata.update(our_side=side, seed=seed, opponent=kind, group=group)
        evaluator._archive_ablation_game(record, row, folder, directory)
    evaluator._write_ablation_json(folder / "result.json", row)
    return row


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _puzzle_report(agent, puzzles):
    traces = []

    def choose(board, options):
        traces.append(None)
        move, trace = agent.choose_move(board, options)
        traces[-1] = trace
        return move, trace

    report = evaluate_puzzles(choose, puzzles)
    for row, trace in zip(report["results"], traces, strict=True):
        if trace is not None:
            row["memory_hits"] = trace.memory_hits
            row["memory_added_candidates"] = trace.memory_added_candidates
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--puzzles", type=Path, default=D_OUTPUT / "gated-proof-search/b30-holdout.json")
    parser.add_argument("--local-plans", type=Path, default=C_MEMORY / "training_v015.json")
    parser.add_argument("--whole-games", type=Path, default=C_MEMORY / "whole_training15.json")
    parser.add_argument("--policy", type=Path, default=D_OUTPUT / "urgent-defense-evolution/version_lock.json")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--seeds", nargs="+", type=int, default=[26051])
    parser.add_argument("--opponents", nargs="*", choices=OPPONENTS, default=OPPONENTS)
    args = parser.parse_args(argv)
    if (args.limit is not None and args.limit < 1) or any(
        len(values) != len(set(values)) for values in (args.seeds, args.opponents)
    ):
        parser.error("Use a positive puzzle limit and unique seeds and opponents.")
    puzzles = [replace(case, objective="") for case in load_puzzles(str(args.puzzles))[:args.limit]]
    if not puzzles or len({case.puzzle_id for case in puzzles}) != len(puzzles):
        parser.error("The puzzle set must contain distinct puzzle IDs.")
    policy_data = json.loads(args.policy.read_bytes())
    policy = DefensePolicy.from_dict(policy_data["final"]["policy"] if "final" in policy_data else policy_data)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    empty_cases = args.output_dir / "empty_legacy_cases.json"
    evaluator._write_ablation_json(empty_cases, {"cases": []})
    library = SkillLibrary(str(SKILLS))

    def agent(group):
        return build_agent(group, mock=args.mock, skill_library=library, empty_cases=empty_cases,
                           local_plans=args.local_plans, whole_games=args.whole_games, policy=policy)

    inputs = [args.puzzles, args.local_plans, args.whole_games, args.policy, *sorted(SKILLS.glob("*.md"))]
    sources = [Path(__file__), Path(evaluator.__file__), *(PROJECT / "src/core").glob("*.py"),
               PROJECT / "src/evolution/policy_runtime.py", PROJECT / "src/evolution/defense_policy.py",
               *(PROJECT / "src/memory").glob("*.py"), *(PROJECT / "src/skills").glob("*.py"),
               COURSE / "Option2/llm_agent.py", COURSE / "Option2/game.py",
               COURSE / "Option3/harness.py", *(COURSE / "Option1/MCTS").glob("*.py")]
    with policy_runtime(args.mock, enable_a_enhancements=True) as (profile, _):
        config = {group: effective_config(agent(group)) for group in GROUPS}
        evaluator._write_ablation_json(args.output_dir / "protocol.json", {
            "mock": args.mock, "runtime": profile, "groups": config, "puzzle_objective": False,
            "puzzle_ids": [case.puzzle_id for case in puzzles], "opponents": list(args.opponents),
            "seeds": args.seeds, "colors": ["X", "O"], "puzzle_radius": 1, "game_radius": 2,
            "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "source_sha256": {p.relative_to(ROOT).as_posix(): _digest(p) for p in sources},
            "inputs_sha256": {p.name: _digest(p) for p in inputs},
        })
        puzzle_counts = {}
        for group in GROUPS:
            report = _puzzle_report(agent(group), puzzles)
            evaluator._write_ablation_json(args.output_dir / f"{group}_puzzles.json", report)
            puzzle_counts[group] = {k: report[k] for k in ("total", "exact_hits", "acceptable_hits")}
            puzzle_counts[group]["valid"] = sum(row["legal"] and not row["error"] for row in report["results"])
        games = [_play(agent(group), _opponent(kind, seed, args.mock),
                       args.output_dir, group, kind, seed, side)
                 for seed in args.seeds for kind in args.opponents
                 for side in ("X", "O") for group in GROUPS]
        arena = {}
        for group in GROUPS:
            rows = [row for row in games if row["group"] == group]
            counts = {outcome: sum(row.get("outcome") == outcome for row in rows)
                      for outcome in ("win", "draw", "loss")}
            arena[group] = {"planned": len(rows), "completed": sum(row["completed"] for row in rows),
                            **counts, "points": counts["win"] + 0.5 * counts["draw"]}
        success = (all(count["valid"] == count["total"] for count in puzzle_counts.values())
                   and all(row["completed"] for row in games))
        evaluator._write_ablation_json(args.output_dir / "summary.json", {
            "mock": args.mock, "status": "complete" if success else "incomplete",
            "puzzles": puzzle_counts, "planned_games": len(games),
            "completed_games": sum(row["completed"] for row in games), "arena": arena, "games": games,
        })
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
