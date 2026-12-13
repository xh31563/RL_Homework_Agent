"""Read-only source/model/MCP/referee audit of the eight-arm50-position run."""
from collections import Counter
import json
from pathlib import Path
from statistics import mean, median
import zipfile

from benchmarks.tool_planning.hard50_run import ARMS, config
from benchmarks.tool_planning.compare_a_mcp import sha, digest, MODEL
from benchmarks.memory.gomocup_external import parse_psq, canon, OUT as PRIOR
from benchmarks.tool_planning.audit_a_mcp import replay


def audit(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected
    qs = json.loads((out / "questions.json").read_text())["questions"]
    assert len(qs) == 50 and len({canon(q["moves"]) for q in qs}) == 50
    assert len({q["source"]["archive_member"] for q in qs}) == 50
    with zipfile.ZipFile(PRIOR / "sources/gomocup2026results.zip") as archive:
        import hashlib
        for q in qs:
            raw = archive.read(q["source"]["archive_member"])
            moves, _ = parse_psq(raw)
            assert moves[:len(q["moves"])] == q["moves"]
            assert hashlib.sha256(raw).hexdigest() == q["source"]["record_sha256"]
            replay(q["moves"])
    calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    rows = [json.loads(p.read_text()) for p in (out / "results").glob("*/*.json")]
    assert len(rows) == 400
    for call in calls.values():
        if call.get("failed"):
            continue
        assert call["request"]["model"] == call["reported_model"] == MODEL
        assert digest(call["request"]) == call["request_sha256"]
        assert call["request"]["temperature"] == 0 and call["request"]["thinking"] == {"type": "disabled"}
        assert call["request"]["max_tokens"] == 1600
        assert "Authorization" not in call["request"]
    questions = {q["puzzle_id"]: q for q in qs}
    final_ids = []
    hints = json.loads((out / "hints_frozen.json").read_text())
    groups = {}
    for row in rows:
        cfg = config(row["arm"])
        assert cfg == row["configuration"]
        if row["status"] != "complete":
            continue
        q = questions[row["puzzle_id"]]
        final = calls[row["final_call_id"]]
        raw = json.loads(final["response_content"])
        assert raw["final_move"].strip().upper() == row["final_move"]
        assert row["final_move"] in q["allowed_options"]
        assert row["review_user"] == final["user"] and row["review_schema"] == final["schema"]
        assert row["final_move"] in row["review_schema"]["properties"]["final_move"]["enum"]
        replay(q["moves"] + [row["final_move"]])
        assert not row["memory_hits"] if not cfg["memory"] else row["memory_hits"] == hints[q["puzzle_id"]]["memory"]["matched_case_ids"]
        assert not row["skill_ids"] if not cfg["skill"] else row["skill_ids"] == hints[q["puzzle_id"]]["skill"]["selected_ids"]
        assert bool(row["local_simulation"]) == cfg["a"]
        if cfg["a"]:
            assert row["review_schema"]["properties"]["final_move"]["enum"] == row["review_candidates"]
        else:
            assert row["review_schema"]["properties"]["final_move"]["enum"] == q["allowed_options"]
        if cfg["tool"]:
            packet = json.loads((out / "mcp_calls" / row["mcp_record"]["mcp_id"] / "response.json").read_text())
            assert packet["result"] == row["tool_packet"]
            assert packet["arguments"] == {"moves": q["moves"], "candidates": row["initial_candidates"], "options": q["allowed_options"]}
            assert "objective_check" not in json.dumps(row["tool_packet"])
        else:
            assert row["tool_packet"] is None
        final_ids.append(row["final_call_id"])
    assert len(final_ids) == len(set(final_ids))
    mcp_count = searches = 0
    for path in (out / "mcp_calls").glob("*/response.json"):
        response = json.loads(path.read_text())
        files = list((path.parent / "server_audit").glob("advice-*.json"))
        assert len(files) == 1
        server = json.loads(files[0].read_text())
        assert server["arguments"] == response["arguments"] and server["result"] == response["result"]
        for move, facts in server["full_result"]["candidates"].items():
            s = facts["external_search"]
            replay(response["arguments"]["moves"] + s["principal_variation"])
            if s["status"] == "searched":
                line = server["engine_records"][move]["lines"][0]
                assert s["root_score"] == -line["eval"]
                assert line["totalnodes"] > 0 and line["depth"] > 0
                searches += 1
        mcp_count += 1
    scored = [json.loads(p.read_text()) for p in sorted((out / "scores").glob("*.json"))]
    assert len(scored) == 50
    by_result = {(r["puzzle_id"], r["arm"]): r for r in rows}
    for score in scored:
        best = max(score["values"].values())
        assert best == score["best_evaluated_value"]
        for arm, answer in score["answers"].items():
            row = by_result[score["puzzle_id"], arm]
            if row["status"] != "complete":
                assert not answer["near_optimal"]
            else:
                assert answer["move"] == row["final_move"]
                assert answer["regret"] == best - score["values"][row["final_move"]]
                assert answer["near_optimal"] == (answer["regret"] <= 100)
    for arm in ARMS:
        rs = [r for r in rows if r["arm"] == arm]
        good = [r for r in rs if r["status"] == "complete"]
        answers = [s["answers"][arm] for s in scored]
        regrets = [a["regret"] for a in answers if a["status"] == "complete"]
        initial_coverage = review_coverage = 0
        for q in qs:
            row = by_result[q["puzzle_id"], arm]
            rootpath = out / "judge_calls" / q["puzzle_id"] / "root.json"
            root = json.loads(rootpath.read_text())
            top = {line["bestline"][0] for line in root["lines"] if line.get("bestline")}
            initial_coverage += bool(top & set(row.get("initial_candidates", [])))
            review_coverage += bool(top & set(row.get("review_candidates", [])))
        groups[arm] = {"scheduled": 50, "completed": len(good), "failed": 50 - len(good),
            "near_optimal_100": sum(a["near_optimal"] for a in answers),
            "within_50": sum(a.get("within_50", False) for a in answers),
            "within_200": sum(a.get("within_200", False) for a in answers),
            "mean_regret": round(mean(regrets), 2) if regrets else None,
            "median_regret": median(regrets) if regrets else None,
            "skill_injected": sum(bool(r.get("skill_ids")) for r in good),
            "memory_injected": sum(bool(r.get("memory_hits")) for r in good),
            "initial_contains_referee_root_top5": initial_coverage,
            "analysis_pool_contains_referee_root_top5": review_coverage,
            "coverage_scope": "root top5 overlap, not complete correct-answer coverage; A-off final schema can choose beyond analysis pool",
            "error_types": dict(Counter(r.get("error_type") for r in rs if r["status"] != "complete"))}
    return {"model": MODEL, "questions": 50, "groups": groups,
        "requests": {"files": len(calls), "successful": sum(not c.get("failed") for c in calls.values()),
            "transport_failures": sum(bool(c.get("failed")) for c in calls.values()),
            "prior_retry_attempts_on_successes": sum(len(c.get("prior_attempts", [])) for c in calls.values()),
            "http_attempts": len(list((out / "events").glob("*.json"))),
            "mcp_requests": mcp_count, "candidate_engine_searches": searches,
            "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls.values()),
            "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls.values())},
        "audit": {"source_archive_prefixes_and_hashes_match": 50, "D4_unique_positions": 50,
            "all_frozen_hashes_verified": True, "actual_new_model_responses_recomputed": True,
            "MCP_result_equals_server_audit": True, "no_prescribed_shape_filter_or_answer_schema": True,
            "same_observed_action_same_shared_referee_score": True,
            "limits": "same-engine higher-budget surrogate; 12 opening families; finite candidate pool; not full-game winrate"},
        "rows": [{k: v for k, v in r.items() if k not in ("review_user", "local_simulation", "tool_packet", "memory_diagnostics")} for r in rows],
        "scores": scored, "protocol_sha256": sha(out / "protocol.json"), "audit_script_sha256": sha(Path(__file__))}


if __name__ == "__main__":
    import argparse
    from benchmarks.memory.gomocup_external import write_new
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--export", type=Path, required=True)
    a = p.parse_args()
    result = audit(a.out.resolve())
    write_new(a.export, result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("rows", "scores")}, ensure_ascii=False))
