"""Freeze five development questions and build memory from disjoint source games.

No model calls, evaluation labels, or holdout game trajectories are used to build
the memory. Run once; existing artifacts are verified rather than overwritten.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from benchmarks.puzzles.build_match_benchmark import archives, canonical_position
from benchmarks.puzzles.puzzle_runner import replay_board
from src.common.schemas import GameRecord
from src.memory.blunder_critic import BlunderCritic
from src.memory.store import EpisodicMemoryStore

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENT = ROOT / "reports" / "memory_iteration_20261210"
IDS = (
    "gp4_urgent_defense_01", "gp4_diagonal_pressure_01",
    "gp4_diagonal_pressure_02", "gp4_double_three_01",
    "gp4_tempo_counterplay_01",
)


def write_once(path, payload):
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if path.exists():
        if path.read_text(encoding="utf-8") != text:
            raise RuntimeError("Frozen experiment artifact differs: " + str(path))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def main():
    suite_path = ROOT / "benchmarks/puzzles/puzzles_v4.json"
    suite = json.loads(suite_path.read_text(encoding="utf-8"))["puzzles"]
    selected = [next(p for p in suite if p["puzzle_id"] == pid) for pid in IDS]
    assert all(p["split"] == "dev" for p in selected)
    excluded = {p["source"]["game_id"] for p in selected}
    allowed = {p["source"]["game_id"] for p in suite if p["split"] == "dev"} - excluded
    protected = {p["source"]["game_id"] for p in suite if p["split"] != "dev"} | excluded
    assert not allowed & protected
    manifest = {
        "purpose": "five fixed development calibration questions, not final holdout evaluation",
        "selection": "first ID in each of four primary categories, plus second diagonal ID; frozen before API results",
        "benchmark_sha256": hashlib.sha256(suite_path.read_bytes()).hexdigest(),
        "puzzle_ids": list(IDS), "evaluation_source_game_ids": sorted(excluded),
        "training_source_game_ids": sorted(allowed),
        "model": "deepseek-v4.1-flash-mb", "temperature": 0,
        "max_tokens": 1200, "thinking": "disabled", "response_format": "json_object",
        "skill_directory": "src/skills/library_tactical_v3", "skill_mode": "dynamic",
        "forcing_proof": True, "sim_depth": 2, "candidate_radius": 2,
        "safety_gate": True, "memory_threshold": 0.65, "memory_top_k": 2,
    }
    write_once(EXPERIMENT / "protocol.json", manifest)
    write_once(EXPERIMENT / "five_dev_puzzles.json", {"puzzles": selected})
    if (EXPERIMENT / "memory_v0.json").exists():
        print("Frozen fixtures already exist:", EXPERIMENT)
        return
    store = EpisodicMemoryStore()
    critic = BlunderCritic()
    provenance, training_records, seen = {}, [], set()
    eval_positions = {
        canonical_position([("BW"[i % 2], m[0].lower(), chr(96 + int(m[1:])))
                            for i, m in enumerate(p["moves"])]) for p in selected
    }
    for sgf_moves, source in archives():
        gid = source["game_id"]
        if gid not in allowed:
            continue
        labels = [x.upper() + str(ord(y) - 96) for _, x, y in sgf_moves]
        board = replay_board(labels[:-1])
        last = labels[-1]
        board.play_stone((ord(last[0]) - 65, int(last[1:]) - 1))
        if not board.is_ended() or not board.winner:
            raise RuntimeError("Training source is not a completed legal game")
        if any(canonical_position(sgf_moves[:i]) in eval_positions for i in range(8, len(sgf_moves))):
            raise RuntimeError("Training trajectory overlaps an evaluation board under D4")
        record = GameRecord(gid, "source_black", "source_white", board.winner,
                            len(labels), moves=labels, metadata={"source": source, "split": "train_dev"})
        training_records.append(record.to_dict())
        cases = critic.reflect_and_extract(record, top_k=2)
        for case in cases:
            provenance[case.case_id] = {"source": source, "split": "train_dev", "turn": case.turn,
                                        "extraction": "rule critic, losing side, top_k=2"}
        store.add_cases(cases)
        seen.add(gid)
        print("Source", len(seen), "cases", len(store), flush=True)
    assert seen == allowed
    write_once(EXPERIMENT / "memory_v0.json", {"version": 1, "patch_size": 9,
                                              "total_cases": len(store), "cases": [c.to_dict() for c in store.cases]})
    write_once(EXPERIMENT / "memory_provenance.json", provenance)
    write_once(EXPERIMENT / "training_games.json", {"records": training_records})
    print("Prepared", len(selected), "questions;", len(seen), "disjoint source games;", len(store), "cases")


if __name__ == "__main__":
    main()
