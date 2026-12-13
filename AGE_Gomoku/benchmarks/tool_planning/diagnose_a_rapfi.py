"""Offline diagnosis of the completed A/Rapfi run; never calls a model or engine.

Preserves original scores. Alternative domain checks and ranking rules below are
post-hoc diagnostics, never measured agent performance or proposed move overrides.
"""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import comb
from pathlib import Path
from statistics import mean, median

from benchmarks.memory.audit_questions import answer_set, pos, pattern
from benchmarks.tool_planning.audit_a_mcp import replay

ARMS = ("a_only", "a_full_mcp", "a_decision_mcp")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def diagnose(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected
    manifest = json.loads((out / "source_manifest.json").read_text())
    for name, expected in manifest.items():
        assert sha(out / name) == expected
    for name, expected in protocol["engine_hashes"].items():
        assert sha(Path(protocol["advisor"]["binary"]).parent / name) == expected
    questions = json.loads((out / "questions.json").read_text())["puzzles"]
    rows = [json.loads(p.read_text()) for p in sorted((out / "results").glob("*/*.json"))]
    index = {(r["puzzle_id"], r["arm"], r["repetition"]): r for r in rows}
    assert len(rows) == len(index) == 180
    assert all(r["status"] == "complete" for r in rows)
    cases = []
    for q in questions:
        pid = q["puzzle_id"]
        group = [index[pid, arm, rep] for arm in ARMS for rep in (1, 2)]
        candidates = group[0]["trace"]["proposed_moves"]
        assert len(candidates) == 3
        assert all(r["trace"]["proposed_moves"] == candidates for r in group)
        assert all(r["trace"]["simulation_table"] == group[0]["trace"]["simulation_table"] for r in group)
        black, white = frozenset(map(pos, q["moves"][::2])), frozenset(map(pos, q["moves"][1::2]))
        own, other = (black, white) if len(q["moves"]) % 2 == 0 else (white, black)
        occupied = own | other
        options = frozenset((p // 15 + dy) * 15 + p % 15 + dx
            for p in occupied for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            if 0 <= p % 15 + dx < 15 and 0 <= p // 15 + dy < 15) - occupied
        assert answer_set(q, own, other, options) == sorted(q["best_moves"])
        qualifying = answer_set(q, own, other, frozenset(map(pos, candidates)))
        record = index[pid, "a_decision_mcp", 1]["mcp_records"][0]
        packet = json.loads((out / "mcp_calls" / record["mcp_id"] / "response.json").read_text())
        scores = {move: facts["score_for_current_player"] for move, facts in packet["result"]["candidates"].items()}
        # Confirm both views and both repetitions received the same search scores.
        for r in group:
            for mcp in r["mcp_records"]:
                raw = json.loads((out / "mcp_calls" / mcp["mcp_id"] / "response.json").read_text())
                comparison = {move: (facts["score_for_current_player"] if r["arm"] == "a_decision_mcp"
                    else facts["external_search"]["root_score"]) for move, facts in raw["result"]["candidates"].items()}
                assert comparison == scores
        course_candidates = [move for move in candidates if pos(move) in options]
        assert course_candidates
        top = max(candidates, key=scores.get)
        course_top = max(course_candidates, key=scores.get)
        maximum = max(scores.values())
        decisions = {}
        for arm in ARMS:
            decisions[arm] = []
            for rep in (1, 2):
                row = index[pid, arm, rep]
                move, trace = row["final_move"], row["trace"]
                assert move in candidates and trace["model_selected_move"] == move
                assert not trace["safety_retried"] and not trace["fast_path"]
                assert row["exact_hit"] == (move in q["best_moves"])
                replay(q["moves"] + [move])
                review = next(c for c in row["model_calls"] if not c["is_proposal"])
                call_path = out / "calls" / (review["call_id"] + ".json")
                call = json.loads(call_path.read_text())
                assert call["reported_model"] == protocol["model"] and not call.get("prior_attempts")
                assert all(review[k] == call[k] for k in ("user", "system", "schema"))
                assert review["schema"]["properties"]["final_move"]["enum"] == candidates
                assert call["finish_reason"] == "stop"
                decisions[arm].append({"repetition": rep, "move": move, "exact_hit": row["exact_hit"],
                    "objective_met_ignoring_course_domain": move in qualifying,
                    "course_option_allowed": pos(move) in options,
                    "is_maximum_rapfi_score": scores[move] == maximum,
                    "score_for_original_player": scores[move], "rationale": trace["rationale"],
                    "score_citation_valid": row.get("score_citation", {}).get("valid"),
                    "prompt_tokens": call["usage"]["prompt_tokens"],
                    "completion_tokens": call["usage"]["completion_tokens"],
                    "finish_reason": call["finish_reason"], "call_id": review["call_id"],
                    "call_sha256": sha(call_path)})
        base_reviews = [next(c for c in index[pid, "a_only", rep]["model_calls"] if not c["is_proposal"]) for rep in (1, 2)]
        for rep in (1, 2):
            for arm in ARMS[1:]:
                review = next(c for c in index[pid, arm, rep]["model_calls"] if not c["is_proposal"])
                assert review["user"].startswith(base_reviews[rep - 1]["user"])
        cases.append({"puzzle_id": pid, "objective": q.get("objective") or q["description"],
            "best_moves": q["best_moves"], "answer_in_fixed_candidates": bool(set(candidates) & set(q["best_moves"])),
            "candidates": {move: {"score": scores[move], "course_option_allowed": pos(move) in options,
                "objective_met_ignoring_course_domain": move in qualifying,
                "open_three_axes": pattern(own, other, pos(move))[0]} for move in candidates},
            "decisions": decisions,
            "offline_ranking_diagnostics": {"max_score_move": top, "max_score_exact_hit": top in q["best_moves"],
                "max_score_after_course_filter": course_top, "filtered_max_exact_hit": course_top in q["best_moves"]}})
    groups = {}
    for arm in ARMS:
        decisions = [d for c in cases for d in c["decisions"][arm]]
        groups[arm] = {"per_repeat": {str(rep): {
            "exact_hits": sum(d["exact_hit"] for d in decisions if d["repetition"] == rep),
            "objective_met_ignoring_course_domain_diagnostic": sum(d["objective_met_ignoring_course_domain"] for d in decisions if d["repetition"] == rep),
            "outside_course_options": sum(not d["course_option_allowed"] for d in decisions if d["repetition"] == rep),
            "maximum_score_choices": sum(d["is_maximum_rapfi_score"] for d in decisions if d["repetition"] == rep),
        } for rep in (1, 2)}, "maximum_score_choices_total": sum(d["is_maximum_rapfi_score"] for d in decisions),
            "citation_valid_total": sum(bool(d["score_citation_valid"]) for d in decisions),
            "mean_prompt_tokens": round(mean(d["prompt_tokens"] for d in decisions), 2),
            "mean_completion_tokens": round(mean(d["completion_tokens"] for d in decisions), 2),
            "finish_reasons": dict(Counter(d["finish_reason"] for d in decisions))}
    paired = {}
    for arm in ARMS[1:]:
        per_repeat = {}
        for rep in (1, 2):
            gains, losses, changed = [], [], []
            for c in cases:
                a, b = c["decisions"]["a_only"][rep - 1], c["decisions"][arm][rep - 1]
                if a["move"] != b["move"]:
                    changed.append(c["puzzle_id"])
                if not a["exact_hit"] and b["exact_hit"]:
                    gains.append(c["puzzle_id"])
                if a["exact_hit"] and not b["exact_hit"]:
                    losses.append(c["puzzle_id"])
            n = len(gains) + len(losses)
            exact_p = min(1, 2 * sum(comb(n, k) for k in range(min(len(gains), len(losses)) + 1)) / 2 ** n) if n else 1
            per_repeat[str(rep)] = {"gains": gains, "losses": losses, "changed_moves": changed,
                "paired_exact_two_sided_p_descriptive_only": exact_p}
        paired[arm] = per_repeat
    searches = []
    for path in sorted((out / "mcp_calls").glob("*/server_audit/analysis-*.json")):
        server = json.loads(path.read_text())
        for move, facts in server["full_result"]["candidates"].items():
            search = facts["external_search"]
            raw = server["engine_records"][move]
            line = raw["lines"][0]
            assert search["root_score"] == -search["engine_side_score"] == -line["eval"]
            assert search["nodes_used"] == line["totalnodes"] > 0
            assert search["completed_depth_after_candidate"] == line["depth"] > 0
            searches.append(search)
    return {"scope": "Offline re-audit only; zero new model/MCP/engine requests; no regrading of original scores",
        "source_batch": out.name, "protocol_sha256": sha(out / "protocol.json"),
        "script_sha256": sha(Path(__file__)),
        "independent_rubric_implementation_sha256": sha(Path(__file__).parents[1] / "memory/audit_questions.py"),
        "questions": len(cases), "fixed_candidate_answer_coverage": sum(c["answer_in_fixed_candidates"] for c in cases),
        "maximum_exact_score_given_fixed_candidates": sum(c["answer_in_fixed_candidates"] for c in cases),
        "groups": groups, "paired_against_a": paired,
        "search_budget_audit": {"searches": len(searches),
            "completed_depth_histogram": dict(Counter(s["completed_depth_after_candidate"] for s in searches)),
            "node_cap_per_search": protocol["advisor"]["nodes"],
            "actual_nodes_min": min(s["nodes_used"] for s in searches),
            "actual_nodes_median": median(s["nodes_used"] for s in searches),
            "actual_nodes_mean": round(mean(s["nodes_used"] for s in searches), 2),
            "actual_nodes_max": max(s["nodes_used"] for s in searches),
            "searches_reaching_node_cap": sum(s["nodes_used"] >= protocol["advisor"]["nodes"] for s in searches)},
        "offline_ranking_diagnostics_not_agent_results": {
            "argmax_same_three_candidates_exact_hits": sum(c["offline_ranking_diagnostics"]["max_score_exact_hit"] for c in cases),
            "argmax_after_course_filter_exact_hits": sum(c["offline_ranking_diagnostics"]["filtered_max_exact_hit"] for c in cases),
            "tie_policy": "first candidate in original order; no standard answer used to select",
            "warning": "not a rerun; filtering candidates does not emulate a fresh constrained model decision"},
        "statistical_limit": "30 previously used development questions; two repetitions are dependent; p-values exploratory only",
        "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = diagnose(args.source.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("cases", "paired_against_a")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
