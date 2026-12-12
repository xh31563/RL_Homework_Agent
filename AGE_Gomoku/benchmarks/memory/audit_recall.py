"""Audit recall without evaluating answers or changing retrieval thresholds."""
from __future__ import annotations

import json
from collections import Counter

from benchmarks.memory.prepare import EXPERIMENT
from benchmarks.puzzles.puzzle_runner import replay_board, board_candidates
from src.core.perception import build_board_context
from src.memory.store import EpisodicMemoryStore, _collect_focus_points, _infer_query_threat_tags, _tag_jaccard
from src.memory.symmetry_d4 import extract_patch, apply_transform_patch, flatten_patch, patch_similarity


def main():
    store = EpisodicMemoryStore(str(EXPERIMENT / "memory_v0.json"))
    audit = {"cases": len(store), "source_tag_counts": dict(Counter(t for c in store.cases for t in c.threat_tags)),
             "source_games": len({c.game_id for c in store.cases}),
             "hybrid_threshold": 0.65, "geometry_floor": 0.50, "questions": []}
    questions = json.loads((EXPERIMENT / "five_dev_puzzles.json").read_text())["puzzles"]
    for question in questions:
        board = replay_board(question["moves"])
        ctx = build_board_context(board, board_candidates(board))
        tags = _infer_query_threat_tags(ctx.threats)
        focuses = _collect_focus_points(ctx)
        scored = []
        for case in store.cases:
            best, location, transform = 0.0, None, None
            for focus in focuses:
                patch = extract_patch(ctx.board_matrix, focus, ctx.side, 9)
                for t in range(8):
                    value = patch_similarity(flatten_patch(apply_transform_patch(patch, t)), case.canonical_key)
                    if value > best:
                        best, location, transform = value, focus, t
            tag_score = _tag_jaccard(tags, case.threat_tags)
            hybrid = .85 * best + .15 * tag_score
            scored.append({"case_id": case.case_id, "game_id": case.game_id, "geometry": best,
                           "tag_jaccard": tag_score, "hybrid": hybrid,
                           "focus": location, "transform": transform, "tags": case.threat_tags,
                           "geometry_pass": best >= .50, "threshold_pass": hybrid >= .65})
        scored.sort(key=lambda row: (-row["hybrid"], row["case_id"]))
        audit["questions"].append({"puzzle_id": question["puzzle_id"], "query_tags": sorted(tags),
                                    "focuses": focuses, "scores": scored,
                                    "geometric_candidates": sum(row["geometry_pass"] for row in scored),
                                    "threshold_candidates": sum(row["geometry_pass"] and row["threshold_pass"] for row in scored)})
    path = EXPERIMENT / "recall_root_cause.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(audit, stream, ensure_ascii=False, indent=2)
    print(json.dumps({"cases": audit["cases"], "source_tags": audit["source_tag_counts"],
                      "best_scores": [{"id": row["puzzle_id"], "best": row["scores"][0]["hybrid"],
                                       "candidates": row["threshold_candidates"]} for row in audit["questions"]]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
