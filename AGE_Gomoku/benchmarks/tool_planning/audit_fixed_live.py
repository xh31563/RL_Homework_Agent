"""Independent offline audit of a completed objective-planning live experiment.

Recomputes scoring from raw model responses and course options. The independent
rubric implementation is used ONLY after the live decisions, never as evidence.
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import hashlib
import json
from pathlib import Path
import subprocess

from benchmarks.memory.audit_questions import answer_set, pos
from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.tool_planning.compare_a_mcp import MODEL, digest, sha, write_new

ARMS = ("a_course", "a_objective_rapfi_mcp")


def course_options(history):
    occupied = {pos(m) for m in history}
    if not occupied:
        return ["H8"]
    cells = {(p // 15 + dy) * 15 + p % 15 + dx
             for p in occupied for dx in (-1, 0, 1) for dy in (-1, 0, 1)
             if 0 <= p % 15 + dx < 15 and 0 <= p // 15 + dy < 15} - occupied
    return sorted(chr(65 + p % 15) + str(p // 15 + 1) for p in cells)


def audit(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected, name
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected, name
    for name, expected in protocol["engine_hashes"].items():
        assert sha(Path(protocol["advisor"]["binary"]).parent / name) == expected, name
    repository = Path(__file__).resolve().parents[3]
    original_files = 0
    for path in (out / "a_snapshot/src").rglob("*.py"):
        relative = str(path.relative_to(out / "a_snapshot/src"))
        if relative.startswith("tools/"):
            continue
        original = subprocess.check_output(["git", "show", protocol["a_commit"] + ":AGE_Gomoku/src/" + relative], cwd=repository)
        if relative == "core/engine.py":
            text = original.decode()
            marker = "            trace.proposed_moves = list(proposed)\n"
            assert text.count(marker) == 1
            expected = text.replace(marker, "            proposed = self._prepare_review_candidates(fb, proposed, ordered_legal, objective)\n" + marker)
            expected = expected.replace("            review_options = proposed if self.enable_evidence_bound else ordered_legal",
                                        "            review_options = self._review_options(proposed, ordered_legal)")
            assert path.read_text() == expected
        else:
            assert path.read_bytes() == original, relative
            original_files += 1
    spec = importlib.util.spec_from_file_location("frozen_live_a_parser", out / "a_snapshot/src/core/llm_client.py")
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    questions = {q["puzzle_id"]: q for q in json.loads((out / "questions.json").read_text())["puzzles"]}
    rows = [json.loads(p.read_text()) for p in sorted((out / "results").glob("*/*.json"))]
    assert len(rows) == 120
    index = {(r["puzzle_id"], r["arm"], r["repetition"]): r for r in rows}
    assert len(index) == 120
    calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    proposals = {p.stem: json.loads(p.read_text()) for p in (out / "shared_proposals").glob("*.json")}
    assert len(proposals) == 30
    for key, call in proposals.items():
        assert key == digest([call["system"], call["user"], call["schema"]])
        assert call["request_id"] in calls
        assert {k: v for k, v in call.items() if k != "parsed"} == calls[call["request_id"]]
    for call in calls.values():
        if call.get("failed"):
            continue
        payload = call["request"]
        assert payload["model"] == call["reported_model"] == MODEL
        assert payload["temperature"] == 0 and payload["thinking"] == {"type": "disabled"}
        assert payload["max_tokens"] == 1600
        assert call["request_sha256"] == digest(payload)
        assert payload["messages"] == [{"role": "system", "content": call["system"]},
            {"role": "user", "content": call["user"] + "\nJSON contract: " + json.dumps(call["schema"], ensure_ascii=False)}]
        assert "Authorization" not in payload
        for attempt in range(1, len(call.get("prior_attempts", [])) + 2):
            event = json.loads((out / "events" / f'{call["request_id"]}_{attempt}.json').read_text())
            assert event["request_id"] == call["request_id"] and event["attempt"] == attempt
    raw_packets = {}
    engine_searches, terminal, depths, nodes = 0, 0, Counter(), []
    for path in sorted((out / "mcp_calls").glob("*/*/response.json")):
        response = json.loads(path.read_text())
        args, packet = response["arguments"], response["result"]
        assert response["protocol_version"] and "plan_candidates" in response["listed_tools"]
        logs = list((path.parent / "server_audit").glob("planning-*.json"))
        assert len(logs) == 1
        server = json.loads(logs[0].read_text())
        assert server["arguments"] == args and server["result"] == packet
        full = server["full_result"]
        assert packet["view"] == "decision" and packet["side"] == full["side"] == (1 if len(args["moves"]) % 2 == 0 else -1)
        assert packet["position_id"] == hashlib.sha256(json.dumps(args["moves"], separators=(",", ":")).encode()).hexdigest()
        assert args["options"] == packet["planning"]["allowed_options"] == course_options(args["moves"])
        assert list(packet["candidates"]) == list(full["candidates"]) == packet["planning"]["candidates"]
        assert set(packet["candidates"]) <= set(args["options"])
        assert not packet["planning"]["rejected_outside_options"]
        assert not any(k in json.dumps(packet) for k in ("engine_side_score", "nodes_used", "elapsed_ms"))
        for move, facts in full["candidates"].items():
            search = facts["external_search"]
            assert packet["candidates"][move]["score_for_current_player"] == search["root_score"]
            assert packet["candidates"][move]["objective_check"] == facts["objective_check"]
            _, winner = replay(args["moves"] + search["principal_variation"])
            if search["status"] == "searched":
                raw = server["engine_records"][move]
                line = raw["lines"][0]
                assert search["root_score"] == -line["eval"] == -search["engine_side_score"]
                assert search["principal_variation"] == [move] + line["bestline"]
                assert search["completed_depth_after_candidate"] == line["depth"] > 0
                assert search["nodes_used"] == line["totalnodes"] > 0
                trial = args["moves"] + [move]
                expected = [f'{ord(m[0])-65},{int(m[1:])-1},{1 if i%2==len(trial)%2 else 2}' for i, m in enumerate(trial)]
                assert raw["request"].split("YXBOARD\n", 1)[1].split("DONE\n", 1)[0].splitlines() == expected
                engine_searches += 1
                depths[line["depth"]] += 1
                nodes.append(line["totalnodes"])
            else:
                assert search["terminal_winner"] == winner and winner != 0
                terminal += 1
        raw_packets[str(path.parent.resolve())] = response
    final_ids, initial_ids, compact_rows = [], set(), []
    for row in rows:
        q = questions[row["puzzle_id"]]
        options = course_options(q["moves"])
        assert row["allowed_options"] == options
        black, white = frozenset(map(pos, q["moves"][::2])), frozenset(map(pos, q["moves"][1::2]))
        own, other = (black, white) if len(q["moves"]) % 2 == 0 else (white, black)
        independent = set(answer_set(q, own, other, frozenset(map(pos, options))))
        assert independent == set(q["best_moves"])
        for c in row["model_calls"]:
            actual = calls[c["call_id"]]
            assert all(c[k] == actual[k] for k in ("system", "user", "schema"))
            assert c["response"] == parser.extract_json_object(actual["response_content"])
            if c["is_proposal"]:
                initial_ids.add(c["call_id"])
            else:
                assert not c["shared"]
                final_ids.append(c["call_id"])
        if row["status"] != "complete":
            compact_rows.append({k: v for k, v in row.items() if k not in ("model_calls", "planning_packet")})
            continue
        trace = row["trace"]
        assert not trace["memory_hits"] and not trace["active_skills"] and not trace["forcing_proofs"] and not trace["fast_path"]
        assert row["final_move"] == trace["final_move"]
        assert row["exact_hit"] == (row["final_move"] in q["best_moves"])
        assert row["final_move"] in options
        replay(q["moves"] + [row["final_move"]])
        proposal = next(c for c in row["model_calls"] if c["is_proposal"])
        assert set(proposal["schema"]["properties"]["candidates"]["items"]["enum"]) == set(options)
        assert set(proposal["response"]["candidates"]) <= set(options)
        reviews = [c for c in row["model_calls"] if not c["is_proposal"]]
        assert len(row["model_calls"]) == trace["api_calls"]
        review_choices = reviews[0]["schema"]["properties"]["final_move"]["enum"]
        if row["arm"] == "a_course":
            assert row["planning_packet"] is None and not row["planning_records"]
            assert review_choices == trace["proposed_moves"]
        else:
            assert len(row["planning_records"]) == 1
            response = raw_packets[row["planning_records"][0]["audit_directory"]]
            packet = row["planning_packet"]
            assert response["result"] == packet
            assert response["arguments"]["moves"] == q["moves"]
            assert response["arguments"]["objective"] == (q.get("objective") or q["description"])
            assert response["arguments"]["candidates"] == trace["model_proposed_moves"]
            assert packet["planning"]["objective_status"] == "checked"
            assert set(packet["planning"]["qualifying_moves_in_allowed_options"]) == independent
            for move, facts in packet["candidates"].items():
                assert facts["objective_check"]["satisfies"] == (move in independent)
            assert list(packet["candidates"]) == trace["proposed_moves"]
            assert review_choices == [m for m in packet["candidates"] if m in independent]
            assert reviews[0]["user"].endswith("No global win or general safety follows from a finite VCF-family check.")
            assert row["final_move"] == trace["model_selected_move"] and row["final_move"] in review_choices
            assert len(reviews) == 1
        compact_rows.append({"puzzle_id": row["puzzle_id"], "arm": row["arm"], "repetition": row["repetition"],
            "status": row["status"], "best_moves": q["best_moves"], "final_move": row["final_move"],
            "exact_hit": row["exact_hit"], "raw_model_move": trace["model_selected_move"],
            "raw_model_hit": trace["model_selected_move"] in independent,
            "proposal_candidates": trace["model_proposed_moves"], "review_candidates": trace["proposed_moves"],
            "allowed_final_choices": review_choices,
            "proposal_answer_coverage": bool(set(trace["model_proposed_moves"]) & independent),
            "review_answer_coverage": bool(set(trace["proposed_moves"]) & independent),
            "safety_retried": trace["safety_retried"], "rationale": trace["rationale"],
            "model_calls": [{"call_id": c["call_id"], "is_proposal": c["is_proposal"], "shared": c["shared"]} for c in row["model_calls"]],
            "added_candidates": row["planning_packet"]["planning"]["added_candidates"] if row["planning_packet"] else [],
            "score_for_current_player": {m: f["score_for_current_player"] for m, f in row["planning_packet"]["candidates"].items()} if row["planning_packet"] else {}})
    assert len(final_ids) == len(set(final_ids))
    assert set(final_ids) | initial_ids == {key for key, call in calls.items() if not call.get("failed")}
    pair_checks = 0
    for pid in questions:
        initial = []
        for arm in ARMS:
            for rep in (1, 2):
                row = index[pid, arm, rep]
                if row["model_calls"]:
                    first = row["model_calls"][0]
                    assert first["is_proposal"]
                    initial.append(first)
        assert len({c["call_id"] for c in initial}) == 1
        assert all(initial[0][k] == c[k] for c in initial for k in ("system", "user", "schema", "response"))
        pair_checks += 1
    groups = {}
    for arm in ARMS:
        complete = [r for r in compact_rows if r["arm"] == arm and r["status"] == "complete"]
        groups[arm] = {"completed": len(complete), "failed": 60 - len(complete),
            "per_repeat": {str(rep): {"correct": sum(r["exact_hit"] for r in complete if r["repetition"] == rep),
                "completed": sum(r["repetition"] == rep for r in complete),
                "initial_candidate_answer_coverage": sum(r["proposal_answer_coverage"] for r in complete if r["repetition"] == rep),
                "review_candidate_answer_coverage": sum(r["review_answer_coverage"] for r in complete if r["repetition"] == rep)} for rep in (1, 2)},
            "correct": sum(r["exact_hit"] for r in complete), "raw_model_correct": sum(r["raw_model_hit"] for r in complete),
            "model_choice_overrides": sum(r["raw_model_move"] != r["final_move"] for r in complete),
            "safety_retries": sum(r["safety_retried"] for r in complete),
            "singleton_final_choice": sum(len(r["allowed_final_choices"]) == 1 for r in complete),
            "final_choice_count_histogram": dict(Counter(len(r["allowed_final_choices"]) for r in complete)),
            "added_candidates": sum(len(r["added_candidates"]) for r in complete),
            "cases_with_added_candidates": len({r["puzzle_id"] for r in complete if r["added_candidates"]}),
            "by_category": {cat: {"completed": sum(questions[r["puzzle_id"]]["category"] == cat for r in complete),
                "correct": sum(r["exact_hit"] for r in complete if questions[r["puzzle_id"]]["category"] == cat)}
                for cat in sorted({q["category"] for q in questions.values()})},
            "initial_pool_without_answer": sorted({r["puzzle_id"] for r in complete if not r["proposal_answer_coverage"]})}
    paired = []
    for pid in questions:
        for rep in (1, 2):
            matches = [r for r in compact_rows if r["puzzle_id"] == pid and r["repetition"] == rep]
            if all(r["status"] == "complete" for r in matches):
                paired.append({"puzzle_id": pid, "repetition": rep,
                    **{r["arm"]: {"move": r["final_move"], "correct": r["exact_hit"]} for r in matches}})
    result = {"scope": "known development set; new options, runtime verifier, candidate expansion and final-schema constraint; not Rapfi-only gain",
        "model": MODEL, "groups": groups, "paired": paired,
        "requests": {"new_successful_model_requests": sum(not c.get("failed") for c in calls.values()),
            "failed_requests": sum(bool(c.get("failed")) for c in calls.values()),
            "http_attempts": len(list((out / "events").glob("*.json"))),
            "retry_attempts": sum(len(c.get("prior_attempts", [])) for c in calls.values()),
            "new_initial_proposals": len(initial_ids), "new_final_decisions": len(final_ids),
            "actual_mcp_requests": len(raw_packets), "actual_engine_searches": engine_searches,
            "local_terminal_checks": terminal, "depth_histogram": dict(depths),
            "reported_models": sorted({c["reported_model"] for c in calls.values() if "reported_model" in c}),
            "finish_reasons": dict(Counter(c["finish_reason"] for c in calls.values() if "finish_reason" in c)),
            "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls.values()),
            "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls.values())},
        "audit": {"all_frozen_hashes_verified": True, "original_a_files_identical_except_two_engine_hook_sites": original_files,
            "course_options_independently_recomputed": 30,
            "same_new_initial_call_across_arms_and_repetitions": pair_checks,
            "all_recorded_responses_match_actual_new_network_calls": True,
            "mcp_client_result_equals_server_audit": True, "engine_perspective_protocol_and_pv_verified": True,
            "independent_rubric_matches_runtime_goal_sets_and_frozen_answers": True,
            "supported_goal_schema_has_only_correct_moves_by_construction": True,
            "no_observed_score_gain_attribution_to_rapfi_alone": True},
        "rows": compact_rows,
        "provenance": {"protocol_sha256": sha(out / "protocol.json"), "audit_script_sha256": sha(Path(__file__)),
            "raw_directory": "AGE_Gomoku/reports/" + out.name}}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--export", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.out.resolve())
    write_new(args.export, result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("rows", "paired")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
