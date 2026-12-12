"""Expand both sides' local mistakes using the same disjoint training games.

A game winner can still make a local tactical mistake. No evaluation labels or
test trajectories are read. Already-lost endgames are not useful action lessons.
Author: Member C / memory enhancement.
"""
from __future__ import annotations

import json
from collections import Counter

from benchmarks.memory.prepare import EXPERIMENT, write_once
from src.common.schemas import GameRecord, MemoryCase
from src.memory.blunder_critic import BlunderCritic
from src.memory.store import EpisodicMemoryStore


def main():
    old = json.loads((EXPERIMENT / "memory_v0.json").read_text())
    records = json.loads((EXPERIMENT / "training_games.json").read_text())["records"]
    store = EpisodicMemoryStore()
    for raw in old["cases"]:
        case = MemoryCase.from_dict(raw)
        if "forced_loss_endgame" not in case.threat_tags:
            store.add_cases([case])
    critic = BlunderCritic()
    provenance = json.loads((EXPERIMENT / "memory_provenance.json").read_text())
    for raw in records:
        record = GameRecord.from_dict(raw)
        for side in (1, -1):
            for case in critic.reflect_and_extract(record, losing_side=side, top_k=12):
                if "forced_loss_endgame" in case.threat_tags:
                    continue
                store.add_cases([case])
                provenance[case.case_id] = {
                    "source": record.metadata["source"], "split": "train_dev", "turn": case.turn,
                    "analyzed_side": side, "source_game_winner": record.winner,
                    "extraction": "rule critic, both sides, top_k=12, exclude already-lost endgame",
                    "evidence_kind": "observed_local_mistake_with_rule_based_alternative_not_proven_optimal",
                }
    payload = {"version": 1, "patch_size": 9, "total_cases": len(store),
               "cases": [case.to_dict() for case in store.cases]}
    write_once(EXPERIMENT / "memory_v1_balanced.json", payload)
    write_once(EXPERIMENT / "memory_v1_provenance.json", provenance)
    print(json.dumps({"cases": len(store), "source_games": len({c.game_id for c in store.cases}),
                      "tags": dict(Counter(t for c in store.cases for t in c.threat_tags))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
