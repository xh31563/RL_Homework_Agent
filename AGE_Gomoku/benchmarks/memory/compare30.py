"""Frozen initial/final 30-question live comparison in isolated interpreters.

Each arm uses its own complete historical source snapshot. Both use the exact
same wire client, model, questions, skills, tool flags, and API settings. The
28 untouched v4 holdout questions are primary; two regression questions are
reported separately. Failed requests are retained and never silently replaced.
Author: Member C / memory evaluation.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import subprocess
import sys
import time
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

PROJECT = Path(__file__).resolve().parents[2]
HISTORY = PROJECT / "reports/memory_iteration_20261210"
OUTPUT = PROJECT / "reports/memory_initial_final_30_20261210"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def dump_new(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def restore_snapshot(archive_path, destination):
    destination.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive_path) as archive:
        for member in archive.infolist():
            relative = PurePosixPath(member.filename)
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError("Unsafe source snapshot path")
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise RuntimeError("Source snapshot contains a symbolic link")
            if member.is_dir():
                continue
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))


def install_shared_support():
    """Historical source ZIPs contain src/ but omit the common puzzle package."""
    support = {}
    paths = [PROJECT / "benchmarks/__init__.py"]
    paths += sorted((PROJECT / "benchmarks/puzzles").glob("*.py"))
    for source in paths:
        relative = source.relative_to(PROJECT)
        committed = subprocess.check_output(["git", "show", "HEAD:AGE_Gomoku/" + relative.as_posix()], cwd=PROJECT)
        if source.read_bytes() != committed:
            raise RuntimeError("Common evaluator differs from original committed implementation")
        for arm in ("initial", "final"):
            target = OUTPUT / "snapshots" / arm / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.read_bytes() != committed:
                raise RuntimeError("Frozen evaluator support differs")
            if not target.exists():
                target.write_bytes(committed)
        support[relative.as_posix()] = digest(committed)
    # Course board is another shared dependency resolved relative to snapshots.
    for source in sorted((PROJECT.parent / "RL26Fall_final_project/Option2").glob("*.py")):
        relative = source.relative_to(PROJECT.parent)
        committed = subprocess.check_output(["git", "show", "HEAD:" + relative.as_posix()], cwd=PROJECT)
        if source.read_bytes() != committed:
            raise RuntimeError("Course board differs from original committed support")
        target = OUTPUT / "snapshots" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() != committed:
            raise RuntimeError("Frozen course support differs")
        if not target.exists():
            target.write_bytes(committed)
        support[relative.as_posix()] = digest(committed)
    path = OUTPUT / "runtime_support.json"
    payload = {"reason": "original source snapshots omitted common benchmark and course support; no API calls occurred before repair",
               "origin": "byte-identical to initial git commit, shared across both arms", "files": support}
    if path.exists():
        if json.loads(path.read_text()) != payload:
            raise RuntimeError("Frozen runtime support manifest changed")
    else:
        dump_new(path, payload)


def prepare():
    if OUTPUT.exists():
        raise RuntimeError("Comparison already exists; use run to resume immutable tasks")
    OUTPUT.mkdir()
    suite_path = PROJECT / "benchmarks/puzzles/puzzles_v4.json"
    suite = json.loads(suite_path.read_text())["puzzles"]
    old_protocol = json.loads((HISTORY / "protocol.json").read_text())
    train = json.loads((HISTORY / "experience_scaling/games_100/complete.json").read_text())
    train_ids = set(train["training_game_ids"])
    primary = sorted((p for p in suite if p["split"] == "holdout"), key=lambda p: p["puzzle_id"])
    regression_pool = sorted((p for p in suite if p["split"] == "regression"), key=lambda p: p["puzzle_id"])
    regressions = random.Random(20261210).sample(regression_pool, 2)
    selected = primary + sorted(regressions, key=lambda p: p["puzzle_id"])
    random.Random(20261211).shuffle(selected)
    assert len(primary) == 28 and len(selected) == 30
    assert len({p["puzzle_id"] for p in selected}) == 30
    assert not train_ids & {p["source"]["game_id"] for p in selected}
    assert not set(old_protocol["puzzle_ids"]) & {p["puzzle_id"] for p in selected}
    snapshots = {
        "initial": HISTORY / "runs/s00_original_memory/source.zip",
        "final": HISTORY / "runs/s08_scale100/source.zip",
    }
    memories = {
        "initial": HISTORY / "memory_v0.json",
        "final": HISTORY / "experience_scaling/games_100/memory.json",
    }
    arms = {}
    for name, archive in snapshots.items():
        restore_snapshot(archive, OUTPUT / "snapshots" / name)
        memory_raw = memories[name].read_bytes()
        memory_path = OUTPUT / "memories" / (name + ".json")
        memory_path.parent.mkdir(exist_ok=True)
        memory_path.write_bytes(memory_raw)
        memory = json.loads(memory_raw)
        assert not {c["game_id"] for c in memory["cases"]} & {p["source"]["game_id"] for p in selected}
        arms[name] = {"snapshot": "snapshots/" + name, "memory": "memories/" + name + ".json",
                      "memory_cases": len(memory["cases"]), "memory_sha256": digest(memory_raw),
                      "source_snapshot_sha256": digest(archive.read_bytes()),
                      "source_history": str(archive.relative_to(PROJECT)),
                      "engine_sha256": digest((OUTPUT / "snapshots" / name / "src/core/engine.py").read_bytes())}
    # The transport is pinned separately, identical for both arms. Import only
    # after the arm snapshot is first on sys.path, so its engine classes match.
    transport_path = OUTPUT / "shared_transport.py"
    transport_path.write_bytes((PROJECT / "benchmarks/memory/run_step.py").read_bytes())
    questions_path = OUTPUT / "questions.json"
    dump_new(questions_path, {"puzzles": selected})
    # Verify all training prefixes against every selected full-board D4 key.
    sys.path.insert(0, str(PROJECT))
    from benchmarks.memory.scale_experience import encoded_moves
    from benchmarks.puzzles.build_match_benchmark import canonical_position
    records = json.loads((HISTORY / "experience_scaling/games_100/training_games.json").read_text())["records"]
    protected = {canonical_position(encoded_moves(p["moves"])) for p in selected}
    for record in records:
        sgf = encoded_moves(record["moves"])
        if any(canonical_position(sgf[:i]) in protected for i in range(8, len(sgf))):
            raise RuntimeError("Training prefix overlaps selected test board under D4")
    # Skill cards must be byte-identical, with no use of each arm's defaults.
    skills = "src/skills/library_tactical_v3"
    initial_cards = {p.name: digest(p.read_bytes()) for p in (OUTPUT / "snapshots/initial" / skills).glob("*.md")}
    final_cards = {p.name: digest(p.read_bytes()) for p in (OUTPUT / "snapshots/final" / skills).glob("*.md")}
    assert initial_cards == final_cards and len(initial_cards) == 6
    protocol = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "objective": "initial implementation plus 22-case memory versus final implementation plus 519-case memory",
        "selection": "all 28 untouched v4 holdout questions plus 2 of 6 regression questions sampled with seed 20261210; order seed 20261211",
        "primary_holdout": 28, "secondary_regression": 2, "questions_per_arm": 30,
        "puzzle_ids": [p["puzzle_id"] for p in selected],
        "benchmark_sha256": digest(suite_path.read_bytes()), "questions_sha256": digest(questions_path.read_bytes()),
        "arms": arms, "skill_directory": skills, "skill_card_sha256": initial_cards,
        "model": "deepseek-v4.1-flash-mb", "temperature": 0, "max_tokens": 1200,
        "thinking": "disabled", "response_format": "json_object", "transport_timeout": 45,
        "transport_attempts_per_call": 2, "transport_sha256": digest(transport_path.read_bytes()),
        "skill_mode": "dynamic", "candidate_radius": 2, "sim_depth": 2,
        "fast_path": True, "tools": True, "safety_gate": True, "forcing_proof": True,
        "memory_read_only": True, "training_game_overlap": [], "training_prefix_D4_overlap": [],
        "previous_calibration_overlap": [],
        "comparison_limit": "joint effect of code improvements and experience growth; not an isolated retrieval ablation",
        "schedule": "paired question order; alternate which arm is submitted first; at most two live tasks",
        "failure_policy": "record API/infrastructure errors separately; no automatic question-level rerun or replacement",
    }
    dump_new(OUTPUT / "protocol.json", protocol)
    dump_new(OUTPUT / "question_groups.json", {
        "by_split": dict(Counter(p["split"] for p in selected)),
        "by_category": dict(Counter(p["category"] for p in selected)),
        "source_game_ids": sorted({p["source"]["game_id"] for p in selected}),
    })
    for name in arms:
        (OUTPUT / "results" / name).mkdir(parents=True)
    print(json.dumps({"ready": True, "questions_per_arm": len(selected),
                      "splits": dict(Counter(p["split"] for p in selected)),
                      "memory_cases": {name: arm["memory_cases"] for name, arm in arms.items()},
                      "source_and_position_overlap": False}, ensure_ascii=False))


def worker(arm_name, puzzle_id):
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    arm = protocol["arms"][arm_name]
    snapshot = OUTPUT / arm["snapshot"]
    # Fresh interpreter: never import an engine from the other arm.
    sys.path[:0] = [str(snapshot)]
    spec = importlib.util.spec_from_file_location("frozen_compare_transport", OUTPUT / "shared_transport.py")
    transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transport)
    from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
    from src.common.schemas import PuzzleCase
    from src.core.engine import GomokuHarnessEngine
    from src.core.llm_client import LLMRequestError, LLMResponseError
    from src.memory.store import EpisodicMemoryStore
    from src.skills.loader import SkillLibrary
    from src.skills.router import SkillRouter
    engine_module = sys.modules[GomokuHarnessEngine.__module__]
    assert Path(engine_module.__file__).resolve().is_relative_to(snapshot.resolve())
    assert digest(Path(engine_module.__file__).read_bytes()) == arm["engine_sha256"]
    assert digest((OUTPUT / "shared_transport.py").read_bytes()) == protocol["transport_sha256"]
    memory_path = OUTPUT / arm["memory"]
    assert digest(memory_path.read_bytes()) == arm["memory_sha256"]
    raw = next(p for p in json.loads((OUTPUT / "questions.json").read_text())["puzzles"] if p["puzzle_id"] == puzzle_id)
    puzzle = PuzzleCase.from_dict(raw)
    client = transport.LiveClient(transport.credential("claude-config"))
    store = EpisodicMemoryStore(str(memory_path))
    engine = GomokuHarnessEngine(client, SkillRouter(SkillLibrary(str(snapshot / protocol["skill_directory"])), mode="dynamic"),
                                 store, enable_memory=True, candidate_radius=2, sim_depth=2, enable_forcing_proof=True)
    board = replay_board(puzzle.moves)
    options = board_candidates(board)
    row = {"arm": arm_name, "puzzle_id": puzzle_id, "split": raw["split"], "category": puzzle.category,
           "source_game_id": raw["source"]["game_id"], "best_moves": puzzle.best_moves,
           "memory_cases": len(store), "memory_sha256": arm["memory_sha256"],
           "engine_sha256": arm["engine_sha256"], "started_at": datetime.now(timezone.utc).isoformat()}
    started = time.perf_counter()
    try:
        move, trace = engine.choose_move(board, options, objective=puzzle.objective or "")
        row.update({"final_move": move, "exact_hit": move in puzzle.best_moves,
                    "model_raw_hit": trace.model_selected_move in puzzle.best_moves,
                    "legal": move in options, "trace": trace.to_dict(),
                    "memory_diagnostics": getattr(store, "last_diagnostics", {}), "error": None})
    except (LLMRequestError, LLMResponseError) as exc:
        row.update({"error": str(exc), "error_kind": "api_error", "exact_hit": None, "model_raw_hit": None})
    except Exception as exc:
        # Do not dump exception payloads which could contain a request or key.
        row.update({"error": type(exc).__name__, "error_kind": "evaluation_error", "exact_hit": None, "model_raw_hit": None})
    row["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    row["wire_attempts"] = client.wire_attempts
    row["client_usage"] = client.get_usage_stats()
    row["calls"] = client.calls
    row["finished_at"] = datetime.now(timezone.utc).isoformat()
    assert digest(memory_path.read_bytes()) == arm["memory_sha256"], "Evaluation mutated frozen memory"
    dump_new(OUTPUT / "results" / arm_name / (puzzle_id + ".json"), row)
    print(json.dumps({"arm": arm_name, "puzzle_id": puzzle_id, "split": raw["split"],
                      "final_move": row.get("final_move"), "exact_hit": row["exact_hit"],
                      "error": row["error"]}, ensure_ascii=False), flush=True)


def launch(arm, puzzle_id):
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "worker", "--arm", arm,
                             "--puzzle-id", puzzle_id], capture_output=True, text=True,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if result.returncode:
        # stdout contains only controlled summaries; do not expose stderr which
        # could include incidental third-party exception bodies.
        return {"arm": arm, "puzzle_id": puzzle_id, "worker_exit": result.returncode}
    return json.loads(result.stdout.strip().splitlines()[-1])


def run():
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    assert digest((OUTPUT / "questions.json").read_bytes()) == protocol["questions_sha256"]
    install_shared_support()
    work = []
    for i, puzzle_id in enumerate(protocol["puzzle_ids"]):
        order = ("initial", "final") if i % 2 == 0 else ("final", "initial")
        for arm in order:
            if not (OUTPUT / "results" / arm / (puzzle_id + ".json")).exists():
                work.append((arm, puzzle_id))
    failures = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(launch, arm, pid): (arm, pid) for arm, pid in work}
        for future in as_completed(futures):
            result = future.result()
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if result.get("worker_exit"):
                failures.append(result)
    print(json.dumps({"scheduled": len(work), "worker_failures": failures}, ensure_ascii=False), flush=True)
    return 2 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "worker"))
    parser.add_argument("--arm", choices=("initial", "final"))
    parser.add_argument("--puzzle-id")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare()
    elif args.mode == "run":
        return run()
    else:
        if not args.arm or not args.puzzle_id:
            parser.error("worker requires arm and puzzle ID")
        worker(args.arm, args.puzzle_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
