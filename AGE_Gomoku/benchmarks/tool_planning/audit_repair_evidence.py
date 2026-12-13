"""Read-only independent provenance and scoring audit of the three-arm repair run."""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
import subprocess

from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.tool_planning.compare_a_mcp import MODEL, sha, write_new
from benchmarks.tool_planning.repair_evidence import ARMS, citation_check, summarize


def audit(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected, name
    for name, expected in protocol["prior_proposal_hashes"].items():
        assert sha(out / "prior_proposals" / name) == expected, name
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected, name
    repository = Path(__file__).resolve().parents[3]
    prior = out.parent / "a_vs_a_rapfi_mcp_30_20261212"
    assert sha(prior / "protocol.json") == protocol["prior_protocol_sha256"]
    assert (out / "questions.json").read_bytes() == (prior / "questions.json").read_bytes()
    original_files = 0
    for path in sorted((out / "a_snapshot/src").rglob("*.py")):
        relative = "AGE_Gomoku/" + str(path.relative_to(out / "a_snapshot"))
        assert path.read_bytes() == subprocess.check_output(
            ["git", "show", protocol["a_commit"] + ":" + relative], cwd=repository)
        original_files += 1
    spec = importlib.util.spec_from_file_location("frozen_a_parser", out / "a_snapshot/src/core/llm_client.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    parse = module.extract_json_object
    questions = {q["puzzle_id"]: q for q in json.loads((out / "questions.json").read_text())["puzzles"]}
    rows = [json.loads(p.read_text()) for p in sorted((out / "results").glob("*/*.json"))]
    assert len(rows) == 180 and len({(r["puzzle_id"], r["arm"], r["repetition"]) for r in rows}) == 180
    calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    references = {p.stem: json.loads(p.read_text()) for p in (out / "reference_calls").glob("*.json")}
    assert not (calls.keys() & references.keys())
    all_calls = references | calls
    for call in all_calls.values():
        if call.get("failed"):
            continue
        assert call["reported_model"] == MODEL == call["request"]["model"]
        assert call["request"]["thinking"] == {"type": "disabled"}
        assert call["request"]["temperature"] == 0
        assert "Authorization" not in call["request"]
        assert call["request"]["messages"] == [
            {"role": "system", "content": call["system"]},
            {"role": "user", "content": call["user"] + "\nJSON contract: " + json.dumps(call["schema"], ensure_ascii=False)}]
    used_final_calls = []
    for row in rows:
        if row["status"] != "complete":
            continue
        q, trace = questions[row["puzzle_id"]], row["trace"]
        assert row["best_moves"] == q["best_moves"]
        assert row["exact_hit"] == (row["final_move"] in q["best_moves"])
        assert row["model_raw_hit"] == (trace["model_selected_move"] in q["best_moves"])
        assert row["final_move"] == trace["final_move"]
        assert not trace["active_skills"] and not trace["memory_hits"] and not trace["forcing_proofs"]
        assert "Recent moves" in trace["board_ascii"] and "Compact rays" in trace["ray_views"]
        for facts in trace["simulation_table"].values():
            if not facts.get("immediate_win"):
                assert facts["a_lookahead"]["depth"] == 3
        replay(q["moves"] + [row["final_move"]])
        assert len(row["model_calls"]) == trace["api_calls"]
        for record in row["model_calls"]:
            actual = all_calls[record["call_id"]]
            assert record["response"] == parse(actual["response_content"])
            assert all(record[k] == actual[k] for k in ("system", "user", "schema"))
            if record["is_proposal"]:
                assert record["call_id"] in references and record["shared"]
            else:
                assert record["call_id"] in calls and not record["shared"]
                used_final_calls.append(record["call_id"])
        review = next(c for c in row["model_calls"] if not c["is_proposal"])
        assert review["schema"]["properties"]["final_move"]["enum"] == trace["proposed_moves"]
        if row["arm"] == "a_only":
            assert not row["mcp_records"]
        for record in row["mcp_records"]:
            response = json.loads((out / "mcp_calls" / record["mcp_id"] / "response.json").read_text())
            arguments = {"moves": q["moves"], "candidates": record["candidates"]}
            if row["arm"] == "a_decision_mcp":
                arguments["view"] = "decision"
                assert row["score_citation"] == citation_check(review["response"], response["result"])
            assert response["arguments"] == arguments
    assert len(used_final_calls) == len(set(used_final_calls))
    assert set(used_final_calls) == {k for k, c in calls.items() if not c.get("failed")}
    pairs = repeated = 0
    for pid in questions:
        for rep in (1, 2):
            group = {r["arm"]: r for r in rows if r["puzzle_id"] == pid and r["repetition"] == rep}
            assert set(group) == set(ARMS)
            if any(r["status"] != "complete" for r in group.values()):
                continue
            a = group["a_only"]
            ac = next(c for c in a["model_calls"] if not c["is_proposal"])
            for arm in ARMS[1:]:
                b = group[arm]
                for field in ("proposed_moves", "simulation_table", "board_ascii", "ray_views", "threats_summary"):
                    assert a["trace"][field] == b["trace"][field], (pid, field)
                assert a["model_calls"][0] == b["model_calls"][0]
                bc = next(c for c in b["model_calls"] if not c["is_proposal"])
                assert ac["system"] == bc["system"] and ac["schema"] == bc["schema"]
                prefix = "\n\nMCP Rapfi decision table:" if arm == "a_decision_mcp" else "\n\nAdditional candidate analysis returned by the MCP"
                assert bc["user"].startswith(ac["user"] + prefix)
                pairs += 1
        for arm in ARMS:
            group = [r for r in rows if r["puzzle_id"] == pid and r["arm"] == arm and r["status"] == "complete"]
            if len(group) == 2:
                reviews = [next(c for c in r["model_calls"] if not c["is_proposal"]) for r in group]
                assert all(reviews[0][k] == reviews[1][k] for k in ("system", "user", "schema"))
                assert reviews[0]["call_id"] != reviews[1]["call_id"]
                repeated += 1
    evidence, vectors, engine_rows, terminal = {}, {}, [], 0
    for path in sorted((out / "mcp_calls").glob("*/response.json")):
        packet = json.loads(path.read_text())
        logs = list((path.parent / "server_audit").glob("analysis-*.json"))
        assert len(logs) == 1
        server = json.loads(logs[0].read_text())
        assert packet["arguments"] == server["arguments"] and packet["result"] == server["result"]
        assert "analyze_candidates" in packet["listed_tools"] and packet["protocol_version"]
        full, args = server["full_result"], packet["arguments"]
        view = args.get("view", "full")
        assert list(full["candidates"]) == list(packet["result"]["candidates"]) == args["candidates"]
        if view == "full":
            assert full == packet["result"]
        else:
            assert packet["result"]["side"] == full["side"] == (1 if len(args["moves"]) % 2 == 0 else -1)
            hidden = ("engine_side_score", "principal_variation", "nodes_used", "elapsed_ms", "score_delta")
            assert not any(k in json.dumps(packet["result"]) for k in hidden)
        scores = {}
        for move, facts in full["candidates"].items():
            entry = facts["external_search"]
            scores[move] = entry["root_score"]
            if view == "decision":
                assert packet["result"]["candidates"][move]["score_for_current_player"] == entry["root_score"]
            _, winner = replay(args["moves"] + entry["principal_variation"])
            if entry["status"] == "searched":
                raw = server["engine_records"][move]
                line = raw["lines"][0]
                assert entry["root_score"] == -line["eval"] == -entry["engine_side_score"]
                assert entry["principal_variation"] == [move] + line["bestline"]
                assert entry["completed_depth_after_candidate"] == line["depth"] >= 1
                assert entry["nodes_used"] == line["totalnodes"] >= 1
                trial = args["moves"] + [move]
                expected = [f'{ord(m[0])-65},{int(m[1:])-1},{1 if i%2==len(trial)%2 else 2}' for i, m in enumerate(trial)]
                assert "INFO RULE 0\n" in raw["request"]
                assert raw["request"].split("YXBOARD\n", 1)[1].split("DONE\n", 1)[0].splitlines() == expected
                engine_rows.append(entry)
            else:
                assert winner == entry["terminal_winner"] and winner != 0 and entry["nodes_used"] == 0
                terminal += 1
        key = json.dumps([args["moves"], args["candidates"]])
        vectors.setdefault(key, {})[view] = scores
        evidence[path.parent.name] = {"arguments": args, "protocol_version": packet["protocol_version"], "scores_for_original_player": scores}
    differences = [v for v in vectors.values() if v.get("full") != v.get("decision")]
    assert all(set(v) == {"full", "decision"} for v in vectors.values())
    report = summarize(out)
    report["audit"] = {
        "original_a_source_files_identical_to_git": original_files,
        "all_frozen_input_and_source_hashes_verified": True,
        "same_30_questions_as_prior": True,
        "same_a_candidates_and_local_evidence_comparisons": pairs,
        "review_prompt_append_only_comparisons": pairs,
        "repeated_prompts_identical_actual_calls_distinct": repeated,
        "all_final_responses_are_new_network_records": True,
        "a_five_enhancements_depth3_no_memory_skill_b_proof": True,
        "client_packets_equal_server_records": True,
        "real_engine_searches": len(engine_rows), "local_terminal_checks": terminal,
        "actual_depth_histogram": dict(Counter(e["completed_depth_after_candidate"] for e in engine_rows)),
        "score_sign_protocol_side_mapping_and_pv_legality_verified": True,
        "paired_full_decision_score_vectors": len(vectors), "different_score_vectors": differences,
        "decision_metadata_hidden_and_citations_recomputed": True,
    }
    report["rows"] = [{k: r[k] for k in r if k not in ("model_calls", "trace")} | {
        "a_review_candidates": r.get("trace", {}).get("proposed_moves", []),
        "model_selected_move": r.get("trace", {}).get("model_selected_move"),
        "rationale": r.get("trace", {}).get("rationale"),
    } for r in rows]
    # Post-hoc diagnostic only. Never called by the model runner or MCP server.
    # The frozen answer lists cover the course's adjacent options, not all empties.
    from benchmarks.memory.audit_questions import answer_set, pos, pattern, vcf, label
    diagnostics = {}
    for pid, q in questions.items():
        black = frozenset(map(pos, q["moves"][::2]))
        white = frozenset(map(pos, q["moves"][1::2]))
        own, other = (black, white) if len(q["moves"]) % 2 == 0 else (white, black)
        occupied = own | other
        course_options = frozenset((p // 15 + dy) * 15 + p % 15 + dx
            for p in occupied for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            if 0 <= p % 15 + dx < 15 and 0 <= p // 15 + dy < 15) - occupied
        assert answer_set(q, own, other, course_options) == sorted(q["best_moves"]), pid
        candidates = next(r["trace"]["proposed_moves"] for r in rows if r["puzzle_id"] == pid and r["status"] == "complete")
        qualifying = answer_set(q, own, other, frozenset(map(pos, candidates)))
        diagnostics[pid] = {
            "objective": q.get("objective") or q["description"],
            "frozen_best_moves": q["best_moves"],
            "candidate_facts": {move: {
                "course_option_allowed": pos(move) in course_options,
                "objective_satisfied_independent_audit": move in qualifying,
                "open_three_axes": pattern(own, other, pos(move))[0],
                "opponent_vcf_within_objective_horizon": [[label(p), length] for p, length in vcf(
                    other, own | {pos(move)}, (q["proof_plies"] - 1) // 2 if q["category"] == "urgent_defense" else 2)],
            } for move in candidates}}
    report["audit"]["independent_answer_sets_match_frozen_course_option_domain"] = len(diagnostics)
    report["audit"]["runner_did_not_pass_course_options"] = True
    for arm in ARMS:
        good = [r for r in rows if r["arm"] == arm and r["status"] == "complete"]
        report["groups"][arm]["course_option_violations"] = sum(
            not diagnostics[r["puzzle_id"]]["candidate_facts"][r["final_move"]]["course_option_allowed"] for r in good)
        report["groups"][arm]["objective_met_but_outside_course_options"] = sum(
            not diagnostics[r["puzzle_id"]]["candidate_facts"][r["final_move"]]["course_option_allowed"]
            and diagnostics[r["puzzle_id"]]["candidate_facts"][r["final_move"]]["objective_satisfied_independent_audit"] for r in good)
    report["posthoc_objective_diagnostics"] = diagnostics
    report["mcp_evidence"] = evidence
    report["provenance"] = {"protocol_sha256": sha(out / "protocol.json"), "a_commit": protocol["a_commit"],
        "analysis_script_sha256": sha(Path(__file__)), "raw_directory": "AGE_Gomoku/reports/" + out.name,
        "scope": "known diagnostic development set; repeats are not independent puzzles; citation never changes scoring"}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    report = audit(args.out.resolve())
    if args.export:
        write_new(args.export, report)
    print(json.dumps({k: report[k] for k in ("groups", "calls", "audit")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
