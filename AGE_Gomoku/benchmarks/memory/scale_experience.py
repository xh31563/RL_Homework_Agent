"""Cumulative experience scaling with a frozen policy and isolated source games.

Keep all 45 prior cases, sample extra complete games by a deterministic hash,
and analyze both sides with the unchanged rule critic. New games exclude every
v2/v3/v4 benchmark source, and every prefix is checked against protected v4
positions under D4. The original eleven games are inherited explicitly: their
two overlaps with older-version holdouts are disclosed, never called new data.
Author: Member C / memory enhancement.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from benchmarks.memory.prepare import EXPERIMENT, ROOT, write_once
from benchmarks.puzzles.build_match_benchmark import archives, canonical_position
from benchmarks.puzzles.puzzle_runner import replay_board
from src.common.schemas import GameRecord, MemoryCase
from src.memory.blunder_critic import BlunderCritic
from src.memory.store import EpisodicMemoryStore

POLICY = {
    "base_memory": "memory_v1_balanced.json",
    "source_game_milestones": [25, 50, 100],
    "selection": "sha256(memory-scale-20261210:<source_game_id>), ascending",
    "extraction": "existing critic, both sides, top_k=12 per side, exclude forced_loss_endgame",
    "new_source_exclusion": "all source game IDs appearing in puzzles_v2, v3 or v4",
    "evaluation_boundary": "v4 holdout/regression and the five calibration source games are protected",
    "policy_change": "none: engine, thresholds, routing, verifier and skill cards stay fixed",
    "regression_policy": "retain variants and report regressions; user authorized continuing data accumulation",
}


def encoded_moves(labels):
    return [("BW"[i % 2], move[0].lower(), chr(96 + int(move[1:])))
            for i, move in enumerate(labels)]


def source_rank(game_id):
    return hashlib.sha256(("memory-scale-20261210:" + game_id).encode()).hexdigest()


def add_observed_cases(store, record, critic, provenance):
    if not record.moves or not record.winner:
        raise ValueError("Only complete decisive source games can be used")
    accepted = 0
    for side in (1, -1):
        for case in critic.reflect_and_extract(record, losing_side=side, top_k=12):
            if "forced_loss_endgame" in case.threat_tags:
                continue
            added = store.add_cases([case])
            accepted += added
            if added:
                provenance[case.case_id] = {
                    "source": record.metadata["source"], "split": "train_archive",
                    "turn": case.turn, "analyzed_side": side, "source_game_winner": record.winner,
                    "evidence_kind": "observed_local_mistake_with_rule_based_alternative_not_proven_optimal",
                }
    return accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-games", type=int, choices=POLICY["source_game_milestones"], required=True)
    args = parser.parse_args()
    output = EXPERIMENT / "experience_scaling"
    output.mkdir(parents=True, exist_ok=True)
    write_once(output / "plan.json", POLICY)
    target = output / ("games_" + str(args.source_games))
    if (target / "complete.json").exists():
        print("Existing complete scale milestone:", target)
        print((target / "complete.json").read_text())
        return
    target.mkdir(exist_ok=False)
    cache = output / "source_cache"
    cache.mkdir(exist_ok=True)
    protocol = json.loads((EXPERIMENT / "protocol.json").read_text())
    training = json.loads((EXPERIMENT / "training_games.json").read_text())["records"]
    base = json.loads((EXPERIMENT / "memory_v1_balanced.json").read_text())
    store = EpisodicMemoryStore()
    store.add_cases([MemoryCase.from_dict(raw) for raw in base["cases"]])
    provenance = json.loads((EXPERIMENT / "memory_v1_provenance.json").read_text())
    inherited = {raw["game_id"] for raw in training}
    assert len(inherited) == 11
    benchmark_ids, older_holdout_ids = set(), set()
    suites = {}
    for version in (2, 3, 4):
        path = ROOT / ("benchmarks/puzzles/puzzles_v" + str(version) + ".json")
        suite = json.loads(path.read_text())["puzzles"]
        benchmark_ids.update(raw["source"]["game_id"] for raw in suite)
        suites[str(version)] = hashlib.sha256(path.read_bytes()).hexdigest()
        if version != 4:
            older_holdout_ids.update(raw["source"]["game_id"] for raw in suite
                                     if raw.get("split") in ("holdout", "regression"))
    v4 = json.loads((ROOT / "benchmarks/puzzles/puzzles_v4.json").read_text())["puzzles"]
    calibration_ids = set(protocol["evaluation_source_game_ids"])
    protected = [raw for raw in v4 if raw["split"] != "dev" or raw["source"]["game_id"] in calibration_ids]
    protected_games = {raw["source"]["game_id"] for raw in protected}
    if inherited & protected_games:
        raise RuntimeError("Inherited training games overlap the current v4 evaluation boundary")
    protected_positions = {canonical_position(encoded_moves(raw["moves"])) for raw in protected}
    skipped, used = [], set(inherited)
    # Verify inherited trajectories too. This checks full boards, not only IDs.
    for raw in training:
        sgf = encoded_moves(raw["moves"])
        if any(canonical_position(sgf[:i]) in protected_positions for i in range(8, len(sgf))):
            raise RuntimeError("Inherited trajectory overlaps a protected evaluation position")
    candidates = sorted(((moves, source) for moves, source in archives()
                         if source["game_id"] not in benchmark_ids),
                        key=lambda row: source_rank(row[1]["game_id"]))
    critic = BlunderCritic()
    for sgf, source in candidates:
        if len(used) >= args.source_games:
            break
        gid = source["game_id"]
        if gid in used:
            continue
        if any(canonical_position(sgf[:i]) in protected_positions for i in range(8, len(sgf))):
            skipped.append({"game_id": gid, "reason": "protected_v4_position_under_D4"})
            continue
        labels = [x.upper() + str(ord(y) - 96) for _, x, y in sgf]
        try:
            board = replay_board(labels[:-1])
            board.play_stone((ord(labels[-1][0]) - 65, int(labels[-1][1:]) - 1))
            if not board.is_ended() or not board.winner:
                raise ValueError("not_decisive_under_current_rules")
        except ValueError:
            skipped.append({"game_id": gid, "reason": "not_legal_complete_freestyle_game"})
            continue
        record = GameRecord(gid, "source_black", "source_white", board.winner, len(labels),
                            moves=labels, metadata={"source": source, "split": "train_archive"})
        cached = cache / (gid + ".json")
        if cached.exists():
            payload = json.loads(cached.read_text())
            assert payload["record"] == record.to_dict()
            for raw in payload["cases"]:
                case = MemoryCase.from_dict(raw)
                if store.add_cases([case]):
                    provenance[case.case_id] = payload["provenance"][case.case_id]
        else:
            temp_store = EpisodicMemoryStore()
            temporary = {}
            add_observed_cases(temp_store, record, critic, temporary)
            payload = {"record": record.to_dict(), "cases": [case.to_dict() for case in temp_store.cases],
                       "provenance": temporary}
            write_once(cached, payload)
            for case in temp_store.cases:
                if store.add_cases([case]):
                    provenance[case.case_id] = temporary[case.case_id]
        used.add(gid)
        training.append(record.to_dict())
        if len(used) % 5 == 0:
            print("Source games", len(used), "cases", len(store), flush=True)
    if len(used) != args.source_games:
        raise RuntimeError("Insufficient isolated legal source games")
    memory = {"version": 1, "patch_size": 9, "total_cases": len(store),
              "cases": [case.to_dict() for case in store.cases]}
    provenance = {case.case_id: provenance[case.case_id] for case in store.cases}
    if any(case.game_id not in used for case in store.cases):
        raise RuntimeError("Case source not included in manifest")
    write_once(target / "memory.json", memory)
    write_once(target / "provenance.json", provenance)
    write_once(target / "training_games.json", {"records": training})
    summary = {
        "source_games": len(used), "games_contributing_cases": len({case.game_id for case in store.cases}),
        "cases": len(store), "base_cases_retained": len(base["cases"]),
        "training_game_ids": sorted(used), "new_game_ids": sorted(used - inherited),
        "new_games_overlap_any_benchmark": sorted((used - inherited) & benchmark_ids),
        "inherited_overlap_older_v2_v3_holdout": sorted(inherited & older_holdout_ids),
        "older_suite_caveat": "Inherited base was isolated for v4 only; do not report v2/v3 holdout as independent tests",
        "v4_protected_game_overlap": sorted(used & protected_games),
        "protected_v4_positions": len(protected_positions), "skipped": skipped,
        "benchmark_sha256": suites, "tags": dict(Counter(tag for case in store.cases for tag in case.threat_tags)),
        "memory_sha256": hashlib.sha256((target / "memory.json").read_bytes()).hexdigest(),
    }
    write_once(target / "complete.json", summary)
    print(json.dumps({key: summary[key] for key in ("source_games", "games_contributing_cases", "cases", "tags")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
