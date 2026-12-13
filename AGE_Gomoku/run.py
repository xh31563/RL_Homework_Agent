"""Unified CLI entrypoint for AGE-Gomoku Agent Harness.

支持全功能模式：
- `--mode demo-offline` : 全离线零 API 成本演示（Mock LLM 对弈 + 课程文本日志 + 交互式 HTML 复盘 + 复盘反思入库 + 1 代门控 RSI 演化）
- `--mode live`         : 在线大模型 API 实战对弈（支持对手 random / greedy / mcts / baseline，支持执黑/执白）
- `--mode human`        : 人类终端交互对战 AGE-Gomoku Harness
- `--mode puzzle`       : 运行 30 道高难战术题库评测（支持 --skill-mode dynamic|all|none）
- `--mode skill-compare`: 运行无 Skill、全量 Skill 和动态 Skill 对照实验
- `--mode ablation`     : 运行 M0..M5 分层消融实验矩阵
- `--mode rsi`          : 运行多代门控 RSI Skill 自演化闭环
- `--compat-option2`    : 直接调用课程 `Option2/game.py:play_game`，验证 100% 接口兼容
"""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import sys
from tempfile import mkdtemp
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
GOMOCUP_BENCHMARK = ROOT / "benchmarks" / "puzzles" / "puzzles_gomocup_2026.json"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.puzzles.skill_experiment import (
    BENCHMARKS,
    PUZZLE_SPLITS,
    ExperimentConfigError,
    run_skill_experiment,
    select_puzzles,
)
from src.arena.evaluator import ABLATION_CONFIGS, run_ablation_matrix, run_match
from src.arena.opponents import (
    BaselineOption3HarnessOpponent,
    HumanCLIOpponent,
    PurePythonMCTSOpponent,
    RandomAdjacentOpponent,
    RuleGreedyOpponent,
)
from src.evolution.evolver import SkillEvolver
from src.evolution.rsi_loop import RSIEvolutionLoop
from src.skills.loader import SkillLibrary
from src.viz.game_jsonl import write_game_jsonl
from src.viz.html_replay import export_game_html

__author__ = "Member D (Arena, RSI Evolution & Visualization)"


def _build_opponent(kind: str, seed: int, mcts_searches: int, llm_client: Any) -> Any:
    k = kind.strip().lower()
    if k == "random":
        return RandomAdjacentOpponent(seed=seed)
    if k == "greedy":
        return RuleGreedyOpponent(seed=seed)
    if k == "mcts":
        return PurePythonMCTSOpponent(max_searches=mcts_searches, seed=seed)
    if k == "course-mcts":
        from src.arena.course_mcts import CourseMCTSOpponent

        return CourseMCTSOpponent(max_searches=mcts_searches, seed=seed)
    if k == "baseline":
        return BaselineOption3HarnessOpponent(llm_client=llm_client)
    raise ValueError(f"Unsupported opponent type: {kind!r}. Choose from random|greedy|mcts|course-mcts|baseline.")


def _build_engine(
    mock_mode: bool,
    skill_library: Optional[Any] = None,
    skill_mode: str = "dynamic",
    memory_store: Optional[Any] = None,
    candidate_radius: int = 2,
    enable_memory: bool = True,
) -> Any:
    from src.core.engine import GomokuHarnessEngine
    from src.core.llm_client import LLMClient
    from src.skills.router import SkillRouter

    client = LLMClient(mock_mode=mock_mode)
    lib = skill_library if skill_library is not None else SkillLibrary()
    router = SkillRouter(library=lib, mode=skill_mode)
    engine = GomokuHarnessEngine(
        llm_client=client,
        skill_router=router,
        memory_store=memory_store,
        enable_fast_path=True,
        enable_tools=True,
        enable_safety_gate=True,
        enable_skills=(skill_mode != "none"),
        enable_memory=(enable_memory and memory_store is not None),
        candidate_radius=candidate_radius,
    )
    setattr(engine, "name", f"AGE-Gomoku({'mock' if mock_mode else 'live'},skills={skill_mode})")
    return engine, client, lib


def _load_skill_library(skill_dir: Optional[str]) -> SkillLibrary:
    if skill_dir is not None and (not skill_dir or not Path(skill_dir).is_dir()):
        raise ExperimentConfigError(f"--skill-dir is not a directory: {skill_dir!r}")

    try:
        library = SkillLibrary(library_dir=skill_dir)
    except (OSError, UnicodeError) as exc:
        raise ExperimentConfigError(f"Could not load Skill cards: {exc}") from exc
    if skill_dir is not None and not library.list_skills():
        raise ExperimentConfigError(f"--skill-dir contains no Markdown cards: {skill_dir!r}")
    return library


def _run_compat_option2(args: argparse.Namespace) -> int:
    """Prove 100% compatibility with RL26Fall_final_project/Option2/game.py:play_game."""
    opt2_dir = ROOT.parent / "RL26Fall_final_project" / "Option2"
    if not opt2_dir.exists():
        raise FileNotFoundError(f"Option2 directory not found at {opt2_dir}")
    if str(opt2_dir) not in sys.path:
        sys.path.insert(0, str(opt2_dir))

    from game import play_game  # type: ignore

    from src.memory.store import EpisodicMemoryStore

    mem_path = Path(args.memory_path) if args.memory_path else ROOT / "data" / "memory_cases.json"
    mem_store = EpisodicMemoryStore(store_path=str(mem_path)) if mem_path.exists() else None
    engine, _client, _lib = _build_engine(
        mock_mode=args.mock,
        skill_mode=args.skill_mode,
        memory_store=mem_store,
        candidate_radius=1,
    )
    print(
        f"[Option2 Compat] Running RL26Fall_final_project/Option2/game.py:play_game "
        f"(mock={args.mock}, seed={args.seed})...",
        flush=True,
    )
    board = play_game(engine.make_play_game_callback(), seed=args.seed)
    print(
        f"[Option2 Compat] Finished! winner={board.winner}, total_moves={len(board.moves)}",
        flush=True,
    )
    return 0


def _run_demo_offline(args: argparse.Namespace) -> int:
    """Full end-to-end offline demonstration with zero external API calls."""
    from src.core.llm_client import LLMClient
    from src.memory.blunder_critic import BlunderCritic
    from src.memory.store import EpisodicMemoryStore

    out_dir = Path(args.output_dir or (ROOT / "outputs" / "demo_offline")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 68)
    print("AGE-Gomoku Full Offline Demo (Zero External Network Calls)")
    print("=" * 68)

    # 1. Isolated demo memory store & mock Harness
    demo_mem_path = out_dir / "demo_memory.json"
    mem_store = EpisodicMemoryStore(store_path=str(demo_mem_path))
    engine, client, lib = _build_engine(
        mock_mode=True,
        skill_mode=args.skill_mode,
        memory_store=mem_store,
        candidate_radius=args.candidate_radius,
    )
    opp_kind = args.opponent if args.opponent else "greedy"
    opponent = _build_opponent(opp_kind, seed=args.seed, mcts_searches=args.mcts_searches, llm_client=client)

    # 2. Run a full 15x15 game and export .txt board log + .html interactive replay
    log_txt = out_dir / "demo_match_log.txt"
    replay_html = out_dir / "demo_replay.html"
    record_json = out_dir / "demo_record.json"

    print(f"\n[1/4] Playing offline match: {engine.name} (Black) vs {opponent.name} (White)...")
    record = run_match(
        black_agent=engine,
        white_agent=opponent,
        game_id="demo_offline_001",
        candidate_radius=args.candidate_radius,
        log_path=str(log_txt),
        verbose=args.verbose,
    )
    record_json.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    html_written = export_game_html(record, str(replay_html))
    winner_str = {1: "Black (X)", -1: "White (O)", 0: "Draw"}.get(record.winner, "Draw")
    print(f"      Result: {winner_str} in {record.total_moves} moves.")
    print(f"      Course Board Log : {log_txt}")
    print(f"      Interactive HTML : {html_written}")

    # 3. Run BlunderCritic & persist extracted D4 memory cases
    print("\n[2/4] Running BlunderCritic reflection & D4 EpisodicMemoryStore persistence...")
    critic = BlunderCritic(llm_client=None)
    losing_side = -record.winner if record.winner != 0 else -1
    cases = critic.reflect_and_extract(record, losing_side=losing_side)
    added = mem_store.add_cases(cases)
    mem_store.save()
    summary = mem_store.summarize_frequent_failures(limit=5)
    print(f"      Extracted {len(cases)} case(s), stored {added} new case(s) at {demo_mem_path}")
    print(f"      Failure summary: total_cases={summary.get('total_cases', 0)}")

    # 4. Run 1 mock Gated RSI cycle in an isolated copy of the skill library
    print("\n[3/4] Running 1-generation Gated RSI Evolution cycle (isolated skill sandbox)...")
    sandbox_skills_dir = out_dir / "sandbox_skills"
    if sandbox_skills_dir.exists():
        shutil.rmtree(sandbox_skills_dir)
    src_skills_dir = ROOT / "src" / "skills" / "library"
    shutil.copytree(src_skills_dir, sandbox_skills_dir)

    sandbox_lib = SkillLibrary(library_dir=str(sandbox_skills_dir))
    puzzles = select_puzzles("holdout", limit=6)  # Small, separate splits for the offline demo
    evolver = SkillEvolver(llm_client=LLMClient(mock_mode=True), skill_library=sandbox_lib)
    rsi_out = out_dir / "rsi_sandbox"

    def make_sandbox_engine(library: SkillLibrary, memory: Any) -> Any:
        eng, _, _ = _build_engine(
            mock_mode=True,
            skill_library=library,
            skill_mode="dynamic",
            memory_store=memory,
            candidate_radius=args.candidate_radius,
        )
        return eng

    rsi_loop = RSIEvolutionLoop(
        engine_factory=make_sandbox_engine,
        skill_library=sandbox_lib,
        memory_store=mem_store,
        puzzles=puzzles,
        development_puzzles=select_puzzles("dev", limit=6),
        evolver=evolver,
        output_dir=str(rsi_out),
        validation_games=0,
    )
    rsi_report = rsi_loop.run(num_generations=1)
    if rsi_report["status"] == "incomplete":
        print(f"      RSI evaluation incomplete. See {rsi_report['history_path']}", file=sys.stderr)
        return 1
    gen1 = rsi_report["generations"][0]
    print(
        f"      Gen 1 Target={gen1['skill_id']} | Status={gen1['status'].upper()} | "
        f"Score {gen1['score_before']:.4f} -> {gen1['score_after']:.4f} (delta={gen1['delta']:+.4f})"
    )
    print(f"      RSI History JSON : {rsi_report['history_path']}")

    print("\n[4/4] Offline demo completed successfully with zero network calls!")
    return 0


def _run_live_match(args: argparse.Namespace) -> int:
    """Run a live (or --mock) match against a selected Arena opponent."""
    from src.memory.blunder_critic import BlunderCritic
    from src.memory.store import EpisodicMemoryStore

    library = _load_skill_library(args.skill_dir)
    out_dir = Path(args.output_dir or (ROOT / "outputs" / "live")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    mem_path = Path(args.memory_path) if args.memory_path else ROOT / "data" / "memory_cases.json"
    mem_store = EpisodicMemoryStore(store_path=str(mem_path))
    engine, client, _lib = _build_engine(
        mock_mode=args.mock,
        skill_library=library,
        skill_mode=args.skill_mode,
        memory_store=mem_store,
        candidate_radius=args.candidate_radius,
    )
    engine.enable_forcing_proof = args.forcing_proof
    opponent = _build_opponent(args.opponent, seed=args.seed, mcts_searches=args.mcts_searches, llm_client=client)

    is_black = args.side.lower() == "black"
    black_agent = engine if is_black else opponent
    white_agent = opponent if is_black else engine

    gid = f"live_{args.side}_{args.opponent}_s{args.seed}"
    log_txt = out_dir / f"{gid}.txt"
    replay_html = out_dir / f"{gid}.html"
    record_json = out_dir / f"{gid}.json"

    record = run_match(
        black_agent=black_agent,
        white_agent=white_agent,
        game_id=gid,
        candidate_radius=args.candidate_radius,
        log_path=str(log_txt),
        verbose=True,
    )
    record_json.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    write_game_jsonl(record, record_json.with_suffix(".jsonl"))
    export_game_html(record, str(replay_html))
    print(f"\nSaved board log: {log_txt}")
    print(f"Saved HTML replay: {replay_html}")

    our_side = 1 if is_black else -1
    if record.winner == -our_side:
        critic = BlunderCritic(llm_client=None if args.mock else client)
        cases = critic.reflect_and_extract(record, losing_side=our_side)
        added = mem_store.add_cases(cases)
        mem_store.save()
        print(f"[BlunderCritic] Learned {added} new D4 memory case(s) into {mem_path}.")
    return 0


def _run_human_match(args: argparse.Namespace) -> int:
    """Interactive human CLI vs AGE-Gomoku Harness."""
    from src.memory.store import EpisodicMemoryStore

    library = _load_skill_library(args.skill_dir)
    out_dir = Path(args.output_dir or (ROOT / "outputs" / "human")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    mem_path = Path(args.memory_path) if args.memory_path else ROOT / "data" / "memory_cases.json"
    mem_store = EpisodicMemoryStore(store_path=str(mem_path)) if mem_path.exists() else None
    engine, _client, _lib = _build_engine(
        mock_mode=args.mock,
        skill_library=library,
        skill_mode=args.skill_mode,
        memory_store=mem_store,
        candidate_radius=args.candidate_radius,
    )
    engine.enable_forcing_proof = args.forcing_proof
    human = HumanCLIOpponent(name="Human")

    harness_is_black = args.side.lower() == "black"
    black_agent = engine if harness_is_black else human
    white_agent = human if harness_is_black else engine

    gid = f"human_vs_harness_{args.side}"
    log_txt = out_dir / f"{gid}.txt"
    replay_html = out_dir / f"{gid}.html"
    try:
        record = run_match(
            black_agent=black_agent,
            white_agent=white_agent,
            game_id=gid,
            candidate_radius=args.candidate_radius,
            log_path=str(log_txt),
            verbose=False,
        )
        export_game_html(record, str(replay_html))
        print(f"\nMatch over! Winner={record.winner}, Moves={record.total_moves}")
        print(f"Saved log: {log_txt}\nSaved HTML replay: {replay_html}")
    except KeyboardInterrupt:
        print("\nMatch exited by human player.")
    return 0


def _run_puzzle_benchmark(args: argparse.Namespace) -> int:
    return run_skill_experiment(args, ROOT, _build_engine)


def _run_ablation(args: argparse.Namespace) -> int:
    """Run a paired, archived M0–M5 experiment."""
    from src.core.llm_client import LLMClient
    from src.memory.store import EpisodicMemoryStore

    configs = [config.strip() for config in args.configs.split(",") if config.strip()]
    if not configs or len(set(configs)) != len(configs) or any(config not in ABLATION_CONFIGS for config in configs):
        raise ExperimentConfigError(f"--configs needs distinct tags from {', '.join(ABLATION_CONFIGS)}.")
    if args.num_games < 0 or args.num_games % 2:
        raise ExperimentConfigError("--num-games must be zero or a positive even number.")
    if args.candidate_radius < 1:
        raise ExperimentConfigError("--candidate-radius must be positive.")
    if args.benchmark == "gomocup" and args.puzzle_split not in ("all", "holdout"):
        raise ExperimentConfigError("The frozen Gomocup suite supports all and holdout.")

    benchmark_path = GOMOCUP_BENCHMARK if args.benchmark == "gomocup" else BENCHMARKS[args.benchmark]
    puzzles = select_puzzles(
        args.puzzle_split, puzzle_ids=args.puzzle_id, limit=args.max_puzzles,
        benchmark=args.benchmark, benchmark_path=benchmark_path,
    )
    lib = _load_skill_library(args.skill_dir)
    out_dir = Path(args.output_dir or (ROOT / "outputs" / "ablation")).resolve()
    mem_path = Path(args.memory_path) if args.memory_path else ROOT / "data" / "memory_cases.json"
    mem_store = (
        EpisodicMemoryStore(store_path=str(mem_path))
        if "M5" in configs and not args.no_memory and mem_path.is_file()
        else None
    )
    client = LLMClient(mock_mode=args.mock)

    def opp_factory(pair: int) -> Any:
        return _build_opponent(
            args.opponent, seed=args.seed + pair, mcts_searches=args.mcts_searches,
            llm_client=LLMClient(mock_mode=args.mock),
        )

    report = run_ablation_matrix(
        llm_client_factory=lambda: LLMClient(mock_mode=args.mock),
        skill_library=lib,
        memory_store=mem_store,
        puzzles=puzzles,
        opponent_factory=opp_factory,
        num_games=args.num_games,
        configs=configs,
        candidate_radius=args.candidate_radius,
        output_json_path=str(out_dir / "ablation_report.json"),
        seed=args.seed,
        forcing_proof=args.forcing_proof,
        evaluation_config={
            "benchmark": args.benchmark,
            "puzzle_split": args.puzzle_split,
            "benchmark_file": benchmark_path.name,
            "benchmark_sha256": hashlib.sha256(benchmark_path.read_bytes()).hexdigest(),
            "mock": client.mock_mode,
            "model": client.model,
            "use_json_schema": client.use_json_schema,
            "opponent": args.opponent,
            "mcts_searches": args.mcts_searches,
            "memory_source": str(mem_path.resolve()) if mem_store is not None else None,
            "requested_memory_path": str(mem_path.resolve()) if "M5" in configs and not args.no_memory else None,
        },
    )
    print("\n" + report["markdown_table"])
    print(f"\nSaved ablation JSON: {report.get('output_json_path', out_dir / 'ablation_report.json')}")
    if report.get("status") == "incomplete":
        print("Ablation is incomplete. See the report for failed cases or games.", file=sys.stderr)
        return 1
    return 0


def _run_rsi(args: argparse.Namespace) -> int:
    """Run gated evolution on distinct development and validation splits."""
    if args.rsi_development_evidence is None:
        if args.rsi_proof_policy_file:
            raise ExperimentConfigError("--rsi-proof-policy-file requires --rsi-development-evidence.")
        return _run_configured_rsi(args)

    from src.evolution.policy_runtime import policy_runtime

    try:
        with policy_runtime(args.mock) as (profile, request_raw):
            return _run_configured_rsi(args, profile=profile, request_raw=request_raw)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ExperimentConfigError(f"Policy experiment setup failed: {exc}") from exc


def _run_configured_rsi(args: argparse.Namespace, *, profile=None, request_raw=None) -> int:
    from src.core.llm_client import LLMClient
    from src.memory.store import EpisodicMemoryStore

    if args.puzzle_split != "holdout":
        raise ExperimentConfigError("RSI uses --puzzle-split holdout for promotion and dev for proposal feedback.")
    if args.validation_games < 0 or args.validation_games % 2:
        raise ExperimentConfigError("--validation-games must be zero or a positive even number.")
    if args.generations < 0:
        raise ExperimentConfigError("--generations must be non-negative.")
    if args.rsi_min_exact_gain is not None and args.rsi_min_exact_gain < 1:
        raise ExperimentConfigError("--rsi-min-exact-gain must be positive.")
    composite_gain = None
    if args.rsi_min_composite_gain is not None:
        try:
            threshold = Decimal(args.rsi_min_composite_gain)
        except InvalidOperation as exc:
            raise ExperimentConfigError("--rsi-min-composite-gain must be a decimal in (0, 1].") from exc
        if not threshold.is_finite() or not 0 < threshold <= 1:
            raise ExperimentConfigError("--rsi-min-composite-gain must be a decimal in (0, 1].")
        if args.validation_games != 4:
            raise ExperimentConfigError("--rsi-min-composite-gain requires --validation-games 4.")
        if args.opponent == "baseline":
            raise ExperimentConfigError("Paired composite validation requires a seeded opponent.")
        composite_gain = Fraction(threshold)
    if (args.rsi_veto_regression or composite_gain is not None) and args.benchmark != "v4":
        raise ExperimentConfigError("The regression veto requires the v4 regression split.")

    holdout_sha256 = None
    if args.rsi_holdout_file:
        from src.common.schemas import PuzzleCase

        if args.puzzle_id or args.max_puzzles:
            raise ExperimentConfigError("--rsi-holdout-file supplies the full lock; omit puzzle filters.")
        try:
            raw_holdout = Path(args.rsi_holdout_file).read_bytes()
            payload = json.loads(raw_holdout)
            items = payload["puzzles"] if isinstance(payload, dict) else payload
            puzzles = [PuzzleCase.from_dict(item) for item in items]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ExperimentConfigError(f"Invalid --rsi-holdout-file: {exc}") from exc
        if not puzzles or any(puzzle.split != "holdout" for puzzle in puzzles):
            raise ExperimentConfigError("--rsi-holdout-file must contain nonempty holdout rows.")
        holdout_sha256 = hashlib.sha256(raw_holdout).hexdigest()
    else:
        puzzles = select_puzzles(
            "holdout", puzzle_ids=args.puzzle_id, limit=args.max_puzzles, benchmark=args.benchmark
        )
    regression = select_puzzles("regression", benchmark=args.benchmark) if args.benchmark == "v4" else []
    policy_proposer = initial_policy = None
    if profile is not None:
        from src.evolution.policy_proposer import PolicyProposer, load_development_evidence
        from src.evolution.proof_policy import ProofPolicy

        if (composite_gain != Fraction(1, 100) or not holdout_sha256 or len(puzzles) != 30
                or len(regression) != 6 or args.rsi_general_rule or not args.forcing_proof
                or not args.no_memory or args.opponent != "greedy" or args.seed != 26001
                or args.candidate_radius != 2 or (not args.mock and args.generations != 5)):
            raise ExperimentConfigError(
                "Policy evolution uses frozen 30+6, inclusive 0.01, RuleGreedy seed 26001, radius 2, "
                "enabled core proofs, dynamic B skills, and memory disabled during play. Live runs use five generations."
            )
        evidence = load_development_evidence(Path(args.rsi_development_evidence), ROOT)
        policy_proposer = PolicyProposer(evidence, request_raw=request_raw)
        if args.rsi_proof_policy_file:
            raw_policy = json.loads(Path(args.rsi_proof_policy_file).read_bytes())
            if raw_policy is not None:
                initial_policy = ProofPolicy.from_dict(raw_policy)
        development = []
    else:
        development = select_puzzles("dev", benchmark=args.benchmark)
    out_dir = Path(args.output_dir or (ROOT / "outputs" / "rsi")).resolve()

    target_id = None
    if args.rsi_general_rule:
        if args.skill_dir:
            raise ExperimentConfigError("--rsi-general-rule supplies its own single-card library.")
        seed = _load_skill_library(str(ROOT / "src/evolution/general_rule"))
        target_id = "general_decision"
        if [card.skill_id for card in seed.list_skills()] != [target_id]:
            raise ExperimentConfigError("Expected only the Member D general decision rule.")
        out_dir.mkdir(parents=True, exist_ok=True)
        lib = SkillLibrary(mkdtemp(prefix="general_parent_", dir=out_dir))
        lib.restore(seed.snapshot())
    else:
        lib = _load_skill_library(args.skill_dir)
    skill_mode = "all" if args.rsi_general_rule else "dynamic"

    mem_path = Path(args.memory_path) if args.memory_path else ROOT / "data" / "memory_cases.json"
    mem_store = None if args.no_memory else EpisodicMemoryStore(store_path=str(mem_path))
    client = LLMClient(mock_mode=args.mock)
    evolver = SkillEvolver(llm_client=client, skill_library=lib, target_id=target_id)

    def engine_factory(library: SkillLibrary, memory: Any) -> Any:
        eng, _, _ = _build_engine(
            mock_mode=args.mock,
            skill_library=library,
            skill_mode=skill_mode,
            memory_store=memory,
            candidate_radius=args.candidate_radius,
        )
        eng.enable_forcing_proof = args.forcing_proof
        return eng

    def opp_factory(idx: int) -> Any:
        return _build_opponent(
            args.opponent, seed=args.seed + idx // 2, mcts_searches=args.mcts_searches,
            llm_client=LLMClient(mock_mode=args.mock),
        )

    loop = RSIEvolutionLoop(
        engine_factory=engine_factory,
        skill_library=lib,
        memory_store=mem_store,
        puzzles=puzzles,
        development_puzzles=development,
        regression_puzzles=regression,
        evolver=evolver,
        output_dir=str(out_dir),
        opponent_factory=opp_factory,
        validation_games=args.validation_games,
        candidate_radius=args.candidate_radius,
        min_exact_gain=args.rsi_min_exact_gain,
        min_composite_gain=composite_gain,
        veto_regression=args.rsi_veto_regression,
        policy_proposer=policy_proposer,
        initial_policy=initial_policy,
        evaluation_config={
            "benchmark": args.benchmark,
            "mock": args.mock,
            "model": client.model,
            "skill_mode": skill_mode,
            "fixed_target_id": target_id,
            "holdout_file_sha256": holdout_sha256,
            "policy_request_profile": profile,
            "reflect_model": client.reflect_model,
            "use_json_schema": client.use_json_schema,
            "forcing_proof": args.forcing_proof,
            "puzzle_candidates": "board_candidates",
            "opponent": args.opponent,
            "mcts_searches": args.mcts_searches,
            "pair_seeds": [args.seed + pair for pair in range(args.validation_games // 2)],
        },
    )
    report = loop.run(num_generations=args.generations)
    if report.get("status") == "incomplete":
        print(f"RSI evaluation incomplete. See {report['history_path']}", file=sys.stderr)
        return 1
    baseline_score, final_score = report["baseline_score"], report["final_score"]
    print(
        f"RSI Evolution Complete ({report['num_generations']} generations):\n"
        f"  Baseline Score : {format(baseline_score, '.4f') if baseline_score is not None else 'unmeasured'}\n"
        f"  Final Score    : {format(final_score, '.4f') if final_score is not None else 'unmeasured'}\n"
        f"  Accepted       : {report['accepted_count']} | Rejected: {report['rejected_count']}"
        f" | Skipped: {report.get('skipped_count', 0)}\n"
        f"  History JSON   : {report['history_path']}"
    )
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AGE-Gomoku: Adaptive Gated-Evolution 15x15 Gomoku Agent Harness CLI"
    )
    parser.add_argument(
        "--mode",
        choices=["demo-offline", "live", "human", "puzzle", "skill-compare", "ablation", "rsi"],
        default="demo-offline",
        help="Execution mode (default: demo-offline)",
    )
    parser.add_argument(
        "--compat-option2",
        action="store_true",
        help="Run directly via RL26Fall_final_project/Option2/game.py:play_game to check interface compatibility",
    )
    parser.add_argument(
        "--opponent",
        choices=["random", "greedy", "mcts", "course-mcts", "baseline"],
        default="greedy",
        help="Arena opponent type (default: greedy)",
    )
    parser.add_argument(
        "--side",
        choices=["black", "white"],
        default="black",
        help="Side played by AGE-Gomoku Harness in live/human modes (default: black)",
    )
    parser.add_argument(
        "--skill-mode",
        choices=["dynamic", "all", "none"],
        default="dynamic",
        help="Skill routing strategy (default: dynamic)",
    )
    parser.add_argument("--mock", action="store_true", help="Use offline mock LLMClient (zero API calls)")
    parser.add_argument("--seed", type=int, default=26, help="Random seed for opponents (default: 26)")
    parser.add_argument("--mcts-searches", type=int, default=200, help="MCTS search budget (default: 200)")
    parser.add_argument("--candidate-radius", type=int, default=2, help="Legal candidate radius (default: 2)")
    parser.add_argument("--num-games", type=int, default=2, help="Ablation games per config (0, or an even number; default: 2)")
    parser.add_argument("--configs", type=str, default="M0,M1,M2,M3,M4,M5", help="Ablation configs comma-separated")
    puzzle_modes = "puzzle, skill-compare, ablation, and rsi"
    parser.add_argument(
        "--max-puzzles", type=int, default=0, help=f"Limit selected puzzles in {puzzle_modes} (RSI holdout only, 0 = no limit)"
    )
    parser.add_argument(
        "--puzzle-split", choices=PUZZLE_SPLITS,
        help=f"Puzzle split for {puzzle_modes} (RSI requires holdout, other modes default to all)",
    )
    parser.add_argument(
        "--puzzle-id", action="append", default=[], help=f"Select a puzzle ID in {puzzle_modes} (repeatable)"
    )
    parser.add_argument(
        "--benchmark", choices=(*BENCHMARKS, "gomocup"), default="v1",
        help=f"Puzzle suite for {puzzle_modes} (gomocup is available in ablation)",
    )
    parser.add_argument(
        "--forcing-proof", action="store_true",
        help="Enable the forced-win guard in live, human, puzzle, skill-compare, ablation, and RSI",
    )
    parser.add_argument("--no-memory", action="store_true", help="Disable memory in puzzle, ablation, and RSI modes")
    parser.add_argument("--rsi-general-rule", action="store_true",
                        help="Start RSI with Member D's single editable general decision rule in a fresh sandbox")
    parser.add_argument("--generations", type=int, default=3, help="RSI evolution generations (default: 3)")
    parser.add_argument("--validation-games", type=int, default=0, help="RSI validation games (0 for puzzles only, or a positive even number)")
    rsi_gate = parser.add_mutually_exclusive_group()
    rsi_gate.add_argument(
        "--rsi-min-exact-gain", type=int,
        help="Use net exact holdout hits as the RSI promotion metric with this minimum gain (default: composite score)",
    )
    rsi_gate.add_argument(
        "--rsi-min-composite-gain", metavar="DECIMAL",
        help="Inclusive composite gain for same-generation paired validation (four games per version and v4 regression veto)",
    )
    parser.add_argument(
        "--rsi-holdout-file", metavar="JSON",
        help="Frozen holdout rows; use --benchmark v4 for separate development and regression splits",
    )
    parser.add_argument(
        "--rsi-development-evidence", metavar="D1_JSON",
        help="Evolve executable proof policies using verified loss evidence and the locked paired gate",
    )
    parser.add_argument(
        "--rsi-proof-policy-file", metavar="JSON",
        help="Initial executable proof condition for policy evolution (default: policy disabled)",
    )
    parser.add_argument(
        "--rsi-veto-regression", action="store_true",
        help="Veto RSI promotion if the candidate misses any regression puzzle solved by its parent",
    )
    parser.add_argument(
        "--skill-dir",
        help="Custom Skill library for live, human, puzzle, skill-compare, ablation, and rsi",
    )
    parser.add_argument("--memory-path", type=str, default=None, help="Path to episodic memory JSON store")
    parser.add_argument("--output-dir", type=str, default=None, help="Output directory for logs/HTML/JSON")
    parser.add_argument("--verbose", action="store_true", help="Print step-by-step board states")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.benchmark == "gomocup" and (args.mode != "ablation" or args.compat_option2):
        parser.error("--benchmark gomocup is available only in ablation mode.")
    if args.puzzle_split is None:
        args.puzzle_split = "holdout" if args.mode == "rsi" or args.benchmark == "gomocup" else "all"

    if args.compat_option2:
        return _run_compat_option2(args)
    handlers = {
        "demo-offline": _run_demo_offline,
        "live": _run_live_match,
        "human": _run_human_match,
        "puzzle": _run_puzzle_benchmark,
        "skill-compare": _run_puzzle_benchmark,
        "ablation": _run_ablation,
        "rsi": _run_rsi,
    }
    try:
        return handlers[args.mode](args)
    except ExperimentConfigError as exc:
        print(f"Experiment configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
