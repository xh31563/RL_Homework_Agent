"""Run Member B's reproducible, paired Skill experiment."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from benchmarks.puzzles.puzzle_runner import DEFAULT_PUZZLES_PATH, evaluate_puzzles, load_puzzles
from src.config import ALLOWED_ENV_KEYS
from src.memory.store import EpisodicMemoryStore
from src.skills.loader import SkillLibrary

__author__ = "Member B (Skills & Tactical Puzzles)"

SKILL_MODES = ("none", "all", "dynamic")
PUZZLE_SPLITS = ("all", "smoke", "dev", "holdout", "regression")
BENCHMARKS = {
    "v1": DEFAULT_PUZZLES_PATH,
    "v2": DEFAULT_PUZZLES_PATH.with_name("puzzles_v2.json"),
    "v3": DEFAULT_PUZZLES_PATH.with_name("puzzles_v3.json"),
    "v4": DEFAULT_PUZZLES_PATH.with_name("puzzles_v4.json"),
    "gomocup": DEFAULT_PUZZLES_PATH.with_name("puzzles_gomocup_2026.json"),
    "gomocup-calibrated": DEFAULT_PUZZLES_PATH.with_name("puzzles_calibrated_gomocup30.json"),
    "gomocup-hard24": DEFAULT_PUZZLES_PATH.with_name("puzzles_calibrated_hard24.json"),
    "b30": DEFAULT_PUZZLES_PATH.parents[2] / "outputs" / "member_d" / "gated-proof-search" / "b30-holdout.json",
    "member-a-v1": DEFAULT_PUZZLES_PATH.parents[1] / "member_a" / "cases_v1.json",
    "member-a-v2": DEFAULT_PUZZLES_PATH.parents[1] / "member_a" / "cases_v2.json",
}
DIFFICULTIES = ("easy", "medium", "hard")
API_SETTINGS = ("GOMOKU_BASE_URL", "GOMOKU_MODEL", "GOMOKU_API_KEY")


class ExperimentConfigError(ValueError):
    """The experiment cannot start with the supplied inputs."""


def select_puzzles(split, puzzle_ids=(), limit=0, benchmark="v1", *, benchmark_path=None):
    puzzles = load_puzzles(str(benchmark_path if benchmark_path is not None else BENCHMARKS[benchmark]))
    if split == "smoke":
        smoke_map = {
            "v1": "fork_01",
            "v2": "gp_easy_b01",
            "v3": "gp3_def_easy_01",
            "v4": "gp4_urgent_defense_01",
            "gomocup": "gc26_diagonal_pressure_01",
            "gomocup-calibrated": "gc26_ext_diagonal_pressure_01",
            "gomocup-hard24": "gc26_hard_01",
            "b30": "gc26_ext_diagonal_pressure_01",
            "member-a-v1": "A-perception-01",
            "member-a-v2": "A2-defense3-01",
        }
        smoke_id = smoke_map.get(benchmark, puzzles[0].puzzle_id if puzzles else "")
        puzzles = [puzzle for puzzle in puzzles if puzzle.puzzle_id == smoke_id]
    elif split == "regression" or split in ("dev", "holdout") and benchmark != "v1":
        puzzles = [puzzle for puzzle in puzzles if puzzle.split == split]
    elif split in ("dev", "holdout"):
        category_indices = Counter()
        selected = []
        for puzzle in puzzles:
            category_indices[puzzle.category] += 1
            is_dev = category_indices[puzzle.category] <= 4
            if is_dev == (split == "dev"):
                selected.append(puzzle)
        puzzles = selected
    if puzzle_ids:
        unknown = set(puzzle_ids) - {puzzle.puzzle_id for puzzle in puzzles}
        if unknown:
            raise ExperimentConfigError(f"Puzzle IDs outside the selected split: {', '.join(sorted(unknown))}")
        puzzles = [puzzle for puzzle in puzzles if puzzle.puzzle_id in puzzle_ids]
    if not puzzles:
        raise ExperimentConfigError("The selected puzzle set is empty.")
    return puzzles[:limit] if limit > 0 else puzzles


def check_api_config(config_path):
    if config_path.is_file():
        allowed = set(ALLOWED_ENV_KEYS) | set(API_SETTINGS) | {"GOMOKU_JSON_SCHEMA"}
        try:
            lines = config_path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError) as exc:
            raise ExperimentConfigError("Could not read the UTF-8 .env.local file.") from exc
        for number, line in enumerate(lines, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            name, separator, value = line.partition("=")
            if not separator or name.strip() not in allowed:
                raise ExperimentConfigError(f"Unrecognized setting on .env.local line {number}.")
            clean_val = value.strip()
            if len(clean_val) >= 2 and clean_val[0] == clean_val[-1] and clean_val[0] in {"'", '"'}:
                clean_val = clean_val[1:-1]
            os.environ.setdefault(name.strip(), clean_val)
    missing = [name for name in API_SETTINGS if not os.environ.get(name, "").strip()]
    if missing:
        raise ExperimentConfigError(
            f"Missing API configuration: {', '.join(missing)}. "
            "Set the environment variables or fill in .env.local beside run.py. Use --mock for offline runs."
        )
    try:
        url = urlsplit(os.environ["GOMOKU_BASE_URL"].strip())
        valid = url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
    except ValueError:
        valid = False
    if not valid or url.query or url.fragment or url.path.rstrip("/").endswith("/chat/completions"):
        raise ExperimentConfigError("GOMOKU_BASE_URL must be a base HTTP(S) URL, without /chat/completions.")


def summarize_results(results):
    completed = [row for row in results if row["outcome"] != "error"]
    model = [row for row in completed if row["decision_path"] == "model"]
    return {
        "total": len(results),
        "completed": len(completed),
        "exact_hits": sum(row["exact_hit"] for row in completed),
        "acceptable_hits": sum(row["acceptable_hit"] for row in completed),
        "model_puzzles": len(model),
        "model_exact_hits": sum(row["exact_hit"] for row in model),
        "model_wrong": sum(row["outcome"] == "wrong" for row in model),
        "fast_path_puzzles": sum(row["decision_path"] == "fast_path" for row in completed),
        "prompt_tokens": sum(row["prompt_tokens"] for row in completed),
        "estimated_usage_puzzles": sum(row["token_usage_estimated"] for row in model),
        "api_errors": sum(row["decision_path"] == "api_error" for row in results),
        "evaluation_errors": sum(row["decision_path"] == "evaluation_error" for row in results),
        "forcing_guard_interventions": sum(bool(row.get("forcing_guard_move")) for row in completed),
        "urgent_defense_loaded": sum("urgent_defense" in row["active_skills"] for row in model),
    }


def score_completed(rows, counts):
    completed = counts["completed"]
    rows["completed"] = completed
    rows["accuracy"] = round(counts["exact_hits"] / completed, 4) if completed else None
    rows["acceptable_accuracy"] = round(counts["acceptable_hits"] / completed, 4) if completed else None


def compare_results(reports):
    indexed = {
        mode: {row["puzzle_id"]: row for row in report["results"]}
        for mode, report in reports.items()
    }
    first = indexed[SKILL_MODES[0]]
    if any(set(rows) != set(first) or len(rows) != reports[mode]["total"] for mode, rows in indexed.items()):
        raise ValueError("Skill runs must contain the same unique puzzle IDs.")
    rows = []
    for puzzle_id, baseline in first.items():
        decisions = {}
        for mode, results in indexed.items():
            row = results[puzzle_id]
            decisions[mode] = {
                "move": row["final_move"],
                "outcome": row["outcome"],
                "decision_path": row["decision_path"],
                "active_skills": row["active_skills"],
                "forcing_guard_move": row.get("forcing_guard_move"),
                "prompt_tokens": row["prompt_tokens"] if row["outcome"] != "error" else None,
            }
        comparable = all(entry["outcome"] != "error" for entry in decisions.values())
        rows.append({
            "puzzle_id": puzzle_id,
            "category": baseline["category"],
            "difficulty": baseline["difficulty"],
            "regression_group": baseline.get("regression_group"),
            "best_moves": baseline["best_moves"],
            "comparable": comparable,
            "move_changed": len({entry["move"] for entry in decisions.values()}) > 1 if comparable else None,
            "modes": decisions,
        })
    return rows


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def comparison_markdown(reports, comparison):
    lines = [
        "# Skill 三组对照",
        "",
        f"运行类型：{'Mock（离线模拟）' if reports['none']['experiment']['mock'] else '真实 API'}",
        "",
        "| 提示卡模式 | 正解 / 成功评测 | 模型正解 / 模型题 | 快速通道 | 输入 Token | 用量含估算的题 | API 失败 | 其他错误 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, report in reports.items():
        s = report["experiment_summary"]
        lines.append(
            f"| {mode} | {s['exact_hits']}/{s['completed']} | "
            f"{s['model_exact_hits']}/{s['model_puzzles']} | {s['fast_path_puzzles']} | "
            f"{s['prompt_tokens']:,} | {s['estimated_usage_puzzles']} | "
            f"{s['api_errors']} | {s['evaluation_errors']} |"
        )
    total = len(comparison)
    comparable = sum(row["comparable"] for row in comparison)
    changed = sum(row["move_changed"] is True for row in comparison)
    lines.extend([
        "",
        f"三组均完成的题：{comparable}/{total}。其中最终落点有差异的题：{changed}。",
        "输入 Token 为客户端在成功评测题上记录的用量。Mock 或供应商缺少用量字段时会使用估算。",
        "",
    ])
    if any(report["by_difficulty"] for report in reports.values()):
        lines.extend([
            "## 分难度正解",
            "",
            "| 难度 | 无 Skill | 全量 Skill | 动态 Skill |",
            "| --- | ---: | ---: | ---: |",
        ])
        for level in DIFFICULTIES:
            if level not in reports["none"]["by_difficulty"]:
                continue
            scores = [reports[mode]["by_difficulty"][level] for mode in SKILL_MODES]
            cells = " | ".join(f"{score['exact_hits']}/{score['completed']}" for score in scores)
            lines.append(f"| {level} | {cells} |")
        lines.append("")
    if reports["none"]["experiment"].get("benchmark") == "v3":
        lines.extend([
            "## 进攻证明与紧急防守",
            "",
            "| 模式 | 连续四威胁正解 | 紧急防守正解 | 紧急防守题加载该卡 | 本地证明改判 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ])
        for mode, report in reports.items():
            attack = summarize_results([row for row in report["results"] if row["category"] == "forcing_four"])
            defense = summarize_results([row for row in report["results"] if row["category"] == "urgent_defense"])
            lines.append(
                f"| {mode} | {attack['exact_hits']}/{attack['completed']} | "
                f"{defense['exact_hits']}/{defense['completed']} | {defense['urgent_defense_loaded']} | "
                f"{report['experiment_summary']['forcing_guard_interventions']} |"
            )
        lines.extend(["", "连续四威胁成绩包含本地证明改判；紧急防守题单列用于观察 Skill。", ""])
    if reports["none"]["experiment"].get("benchmark") == "v4":
        lines.extend([
            "## 主评测与回归", "",
            "| 模式 | 主评测模型原选正解 | 主评测最终正解 | 回归最终正解 |",
            "| --- | ---: | ---: | ---: |",
        ])
        for mode, report in reports.items():
            primary = [row for row in report["results"] if not row["regression_group"]]
            a = summarize_results(primary)
            b = summarize_results([row for row in report["results"] if row["regression_group"]])
            raw_hits = sum(row["model_selected_move"] in row["best_moves"] for row in primary)
            lines.append(f"| {mode} | {raw_hits}/{a['model_puzzles']} | {a['exact_hits']}/{a['completed']} | {b['exact_hits']}/{b['completed']} |")
        lines.extend(["", "主评测分数排除本地强制胜回归题。", ""])
    return "\n".join(lines)


def run_skill_experiment(args, project_root, build_engine):
    comparing = args.mode == "skill-compare"
    modes = SKILL_MODES if comparing else (args.skill_mode,)
    puzzles = select_puzzles(args.puzzle_split, args.puzzle_id, args.max_puzzles, args.benchmark)
    if not args.mock:
        check_api_config(project_root / ".env.local")
    if args.skill_dir and not Path(args.skill_dir).is_dir():
        raise ExperimentConfigError("The supplied --skill-dir does not exist.")
    library = SkillLibrary(library_dir=args.skill_dir)
    if set(modes) != {"none"} and not library.list_skills():
        raise ExperimentConfigError("The selected Skill directory does not contain any Markdown cards.")
    skill_files = json.dumps(library.snapshot(), ensure_ascii=False, sort_keys=True).encode("utf-8")
    puzzle_sha256 = hashlib.sha256(BENCHMARKS[args.benchmark].read_bytes()).hexdigest()

    memory = None
    if not comparing and not args.no_memory:
        memory_path = Path(args.memory_path) if args.memory_path else project_root / "data" / "memory_cases.json"
        if memory_path.exists():
            memory = EpisodicMemoryStore(store_path=str(memory_path))

    parent = Path(args.output_dir or project_root / "outputs" / ("skill_comparison" if comparing else "puzzles"))
    parent = parent.resolve()
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix=f"{args.puzzle_split}_{'mock' if args.mock else 'live'}_", dir=str(parent)))
    print(f"Experiment output: {output}", flush=True)
    use_objective = not bool(getattr(args, "no_puzzle_objective", False))
    puzzle_radius = int(getattr(args, "puzzle_radius", None) or 1)
    if puzzle_radius < 1:
        raise ExperimentConfigError("--puzzle-radius must be positive.")

    reports = {}
    for mode in modes:
        engine, client, _ = build_engine(
            mock_mode=args.mock,
            skill_library=library,
            skill_mode=mode,
            memory_store=memory,
            candidate_radius=args.candidate_radius,
        )
        engine.enable_forcing_proof = args.benchmark in ("v3", "v4", "gomocup", "b30") or args.forcing_proof
        if use_objective and puzzle_radius == 1:
            report = evaluate_puzzles(engine, puzzles=puzzles)
        else:
            report = evaluate_puzzles(
                engine,
                puzzles=puzzles,
                use_objective=use_objective,
                candidate_radius=puzzle_radius,
            )
        report["experiment"] = {
            "benchmark": args.benchmark,
            "skill_mode": mode,
            "split": args.puzzle_split,
            "mock": args.mock,
            "model": "mock-model" if args.mock else client.model,
            "candidate_radius": puzzle_radius,
            "puzzle_candidate_radius": puzzle_radius,
            "engine_candidate_radius": args.candidate_radius,
            "use_puzzle_objective": use_objective,
            "memory_enabled": engine.enable_memory,
            "fast_path_enabled": engine.enable_fast_path,
            "tools_enabled": engine.enable_tools,
            "forcing_proof_enabled": engine.enable_forcing_proof,
            "safety_gate_enabled": engine.enable_safety_gate,
            "json_schema_enabled": client.use_json_schema,
            "puzzle_sha256": puzzle_sha256,
            "skill_library_sha256": hashlib.sha256(skill_files).hexdigest(),
        }
        summary = summarize_results(report["results"])
        score_completed(report, summary)
        for category, scores in report["by_category"].items():
            counts = summarize_results([row for row in report["results"] if row["category"] == category])
            score_completed(scores, counts)
        report["failed_puzzles"] = [row for row in report["failed_puzzles"] if row["outcome"] != "error"]
        report["experiment_summary"] = summary
        report["by_difficulty"] = {}
        for difficulty in DIFFICULTIES:
            level_rows = [row for row in report["results"] if row["difficulty"] == difficulty]
            if level_rows:
                report["by_difficulty"][difficulty] = summarize_results(level_rows)
        reports[mode] = report
        write_json(output / f"puzzle_report_{mode}.json", report)
        print(
            f"{mode}: exact {summary['exact_hits']}/{summary['completed']}, "
            f"model exact {summary['model_exact_hits']}/{summary['model_puzzles']}, "
            f"fast path {summary['fast_path_puzzles']}, input tokens {summary['prompt_tokens']}, "
            f"API errors {summary['api_errors']}, other errors {summary['evaluation_errors']}",
            flush=True,
        )

    if comparing:
        rows = compare_results(reports)
        write_json(output / "comparison.json", {
            "summary": {mode: report["experiment_summary"] for mode, report in reports.items()},
            "by_difficulty": {mode: report["by_difficulty"] for mode, report in reports.items()},
            "puzzles": rows,
        })
        (output / "comparison.md").write_text(comparison_markdown(reports, rows), encoding="utf-8")
    return int(any(
        report["experiment_summary"]["completed"] < report["experiment_summary"]["total"]
        for report in reports.values()
    ))
