"""Three fixed no-Skill arms: final core without memory, original memory, final memory.

No skills means no router, no skill text, no objective-specific skill candidate
checks and no skill shortlist insertion. General perception/tools/safety/forcing
stay on. The final-memory versus no-memory comparison isolates final memory on
the SAME final core. The original-memory arm uses the original core snapshot.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
PREVIOUS = PROJECT / "reports/memory_initial_final_30_20261210"
OUTPUT = PROJECT / "reports/memory_no_skill_30_20261210"
ARMS = {"no_memory": ("final", None), "initial_memory": ("initial", "initial"),
        "final_memory": ("final", "final")}


def dump(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def sha(path):
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare():
    OUTPUT.mkdir(exist_ok=False)
    for directory in ("snapshots", "memories"):
        shutil.copytree(PREVIOUS / directory, OUTPUT / directory)
    for filename in ("shared_transport.py", "questions.json", "runtime_support.json"):
        shutil.copyfile(PREVIOUS / filename, OUTPUT / filename)
    previous = json.loads((PREVIOUS / "protocol.json").read_text())
    protocol = {**previous, "created_at": datetime.now(timezone.utc).isoformat(),
                "objective": "Does memory help when both skill prompts AND skill-specific candidate checks are disabled?",
                "previous_skill_enabled_comparison": str(PREVIOUS),
                "skill_mode": "none", "enable_skills": False, "skill_router": None,
                "skill_candidate_checks": False, "skill_shortlist_insertion": False,
                "arms": {name: {"snapshot_arm": snapshot, "memory_arm": memory,
                                "memory_cases": 0 if memory is None else previous["arms"][memory]["memory_cases"],
                                "engine_sha256": previous["arms"][snapshot]["engine_sha256"],
                                "memory_sha256": None if memory is None else previous["arms"][memory]["memory_sha256"]}
                         for name, (snapshot, memory) in ARMS.items()},
                "primary_comparison": "final_memory vs no_memory: identical final core, memory toggle only",
                "secondary_comparison": "initial_memory vs no_memory/final_memory also differs in core integration; not isolated old-memory effect",
                "schedule": "fixed question order, cyclic arm ordering, at most 3 live workers",
                "failure_policy": "retain errors and partial calls, no question-level rerun or replacement",
                "evaluation_status": "same 30 diagnostic questions already examined in skill-enabled comparison; no new untouched-holdout claim"}
    dump(OUTPUT / "protocol.json", protocol)
    for arm in ARMS:
        (OUTPUT / "results" / arm).mkdir(parents=True)
    print(json.dumps({"prepared": True, "questions": 30, "arms": list(ARMS),
                      "disabled": ["skill prompts", "skill checks", "skill shortlist"],
                      "model": protocol["model"]}, ensure_ascii=False))


def worker(arm, pid):
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    config = protocol["arms"][arm]
    snapshot = OUTPUT / "snapshots" / config["snapshot_arm"]
    sys.path.insert(0, str(snapshot))
    spec = importlib.util.spec_from_file_location("common_no_skill_transport", OUTPUT / "shared_transport.py")
    transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transport)
    from benchmarks.puzzles.puzzle_runner import replay_board, board_candidates
    from src.core.engine import GomokuHarnessEngine
    from src.core.llm_client import LLMRequestError, LLMResponseError
    from src.memory.store import EpisodicMemoryStore
    engine_file = Path(sys.modules[GomokuHarnessEngine.__module__].__file__)
    assert engine_file.resolve().is_relative_to(snapshot.resolve())
    assert sha(engine_file) == config["engine_sha256"]
    assert sha(OUTPUT / "questions.json") == protocol["questions_sha256"]
    assert sha(OUTPUT / "shared_transport.py") == protocol["transport_sha256"]
    store = None
    memory_path = None
    if config["memory_arm"]:
        memory_path = OUTPUT / "memories" / (config["memory_arm"] + ".json")
        assert sha(memory_path) == config["memory_sha256"]
        store = EpisodicMemoryStore(str(memory_path))
    client = transport.LiveClient(transport.credential("claude-config"))
    engine = GomokuHarnessEngine(client, skill_router=None, memory_store=store,
                                 enable_skills=False, enable_memory=store is not None,
                                 candidate_radius=2, sim_depth=2, enable_forcing_proof=True)
    q = next(q for q in json.loads((OUTPUT / "questions.json").read_text())["puzzles"] if q["puzzle_id"] == pid)
    board = replay_board(q["moves"])
    options = board_candidates(board)
    row = {"arm": arm, "puzzle_id": pid, "category": q["category"], "split": q["split"],
           "best_moves": q["best_moves"], "source_game_id": q["source"]["game_id"],
           "memory_cases": len(store) if store is not None else 0, "engine_sha256": config["engine_sha256"],
           "memory_sha256": config["memory_sha256"], "enable_skills": False,
           "started_at": datetime.now(timezone.utc).isoformat()}
    started = time.perf_counter()
    try:
        move, trace = engine.choose_move(board, options, objective=q.get("objective") or "")
        assert not trace.active_skills and not trace.skill_candidate_checks and not trace.skill_checked_candidates
        # The generic engine may fill a short model proposal to three moves;
        # this is separate from Skill shortlist insertion and remains enabled.
        row.update({"final_move": move, "exact_hit": move in q["best_moves"],
                    "model_raw_hit": trace.model_selected_move in q["best_moves"], "legal": move in options,
                    "trace": trace.to_dict(), "memory_diagnostics": getattr(store, "last_diagnostics", {}), "error": None})
    except (LLMRequestError, LLMResponseError) as exc:
        row.update({"error": str(exc), "error_kind": "api_error", "exact_hit": None, "model_raw_hit": None})
    except Exception as exc:
        row.update({"error": type(exc).__name__, "error_kind": "evaluation_error", "exact_hit": None, "model_raw_hit": None})
    row.update({"elapsed_ms": int((time.perf_counter() - started) * 1000), "wire_attempts": client.wire_attempts,
                "client_usage": client.get_usage_stats(), "calls": client.calls,
                "finished_at": datetime.now(timezone.utc).isoformat()})
    if memory_path:
        assert sha(memory_path) == config["memory_sha256"]
    dump(OUTPUT / "results" / arm / (pid + ".json"), row)
    print(json.dumps({k: row.get(k) for k in ("arm", "puzzle_id", "final_move", "exact_hit", "error")}, ensure_ascii=False))


def launch(arm, pid):
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "worker", "--arm", arm,
                             "--puzzle-id", pid], capture_output=True, text=True,
                            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if result.returncode:
        return {"arm": arm, "puzzle_id": pid, "worker_exit": result.returncode}
    return json.loads(result.stdout.strip().splitlines()[-1])


def run():
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    names = list(ARMS)
    tasks = []
    for i, pid in enumerate(protocol["puzzle_ids"]):
        ordered = names[i % 3:] + names[:i % 3]
        for arm in ordered:
            if not (OUTPUT / "results" / arm / (pid + ".json")).exists():
                tasks.append((arm, pid))
    failures = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(launch, arm, pid) for arm, pid in tasks]
        for future in as_completed(futures):
            row = future.result()
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if row.get("worker_exit"):
                failures.append(row)
    print(json.dumps({"scheduled": len(tasks), "worker_failures": failures}, ensure_ascii=False))
    return 2 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "worker", "run"))
    parser.add_argument("--arm", choices=list(ARMS))
    parser.add_argument("--puzzle-id")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare()
    elif args.mode == "worker":
        worker(args.arm, args.puzzle_id)
    else:
        return run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
