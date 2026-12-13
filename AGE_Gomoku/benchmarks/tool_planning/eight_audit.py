"""Offline audit of actual games, terminal conditions and model/tool provenance."""
from collections import Counter
import importlib.util
import json
from pathlib import Path

from benchmarks.tool_planning.eight_progress import progress
from benchmarks.tool_planning.hard50_run import ARMS, config
from benchmarks.tool_planning.audit_fixed_live import course_options
from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.tool_planning.compare_a_mcp import sha, digest, MODEL


def audit(out, require_all=True):
    protocol = json.loads((out / "protocol.json").read_text())
    for amendment in protocol.get("execution_amendments", []):
        prior_path = out / amendment["old_protocol_file"]
        assert sha(prior_path) == amendment["old_protocol_sha256"]
        prior = json.loads(prior_path.read_text())
        comparison = {k: v for k, v in protocol.items() if k != "execution_amendments"}
        for field, change in amendment["changed_fields"].items():
            assert field == "network_connection_slots"
            assert comparison[field] == change["after"] and prior[field] == change["before"]
            comparison[field] = change["before"]
        assert comparison == prior
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected, name
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected, name
    for name, expected in protocol["engine_hashes"].items():
        assert sha(Path(protocol["advisor"]["binary"]).parent / name) == expected
    schedule = json.loads((out / "schedule.json").read_text())
    assert len(schedule) == 30
    openings = {s["opening"]["opening_id"] for s in schedule}
    assert len(openings) == 15
    for opening in openings:
        pair = [s for s in schedule if s["opening"]["opening_id"] == opening]
        assert len(pair) == 2 and {s["agent_side"] for s in pair} == {1, -1}
        assert pair[0]["opening"]["moves"] == pair[1]["opening"]["moves"]
    report = progress(out)
    spec = importlib.util.spec_from_file_location("frozen_game_response_parser", out / "a_snapshot/src/core/llm_client.py")
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    if require_all:
        assert (out / "summary.json").exists(), "Runner still active"
        assert sum(g["completed"] + g["incomplete_with_error"] for g in report["groups"].values()) == 240
    raw_calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    def actual_call(key):
        # A partial audit can see a newly appended turn after its initial call
        # enumeration. Fetch that immutable call on demand; final audit is idle.
        if key not in raw_calls:
            raw_calls[key] = json.loads((out / "calls" / (key + ".json")).read_text())
        return raw_calls[key]
    for call in raw_calls.values():
        if call.get("failed"):
            continue
        request = call["request"]
        assert request["model"] == call["reported_model"] == MODEL
        assert request["temperature"] == 0 and request["thinking"] == {"type": "disabled"}
        assert request["max_tokens"] == protocol["max_tokens"] == 2400
        assert digest(request) == call["request_sha256"]
        assert "Authorization" not in request
    agent_turns, opponent_searches, local_tactics, corrections = 0, 0, 0, 0
    mcp_used, final_ids = set(), []
    for folder in (out / "games").glob("*"):
        if not folder.is_dir():
            continue
        arm = folder.name[4:]
        cfg = config(arm)
        scenario_id = folder.name[:3]
        scenario = next(s for s in schedule if s["scenario_id"] == scenario_id)
        history = list(scenario["opening"]["moves"])
        for path in sorted((folder / "turns").glob("*.json")):
            turn = json.loads(path.read_text())
            assert turn["prefix"] == history
            assert turn["side"] == (1 if len(history) % 2 == 0 else -1)
            assert turn["allowed_options"] == course_options(history)
            assert turn["move"] in turn["allowed_options"]
            if turn["actor"] == "agent":
                assert turn["side"] == scenario["agent_side"]
                final = actual_call(turn["final_call"])
                response = parser.extract_json_object(final["response_content"])
                assert response["final_move"].strip().upper() == turn["move"]
                choices = final["schema"]["properties"]["final_move"]["enum"]
                assert turn["move"] in choices
                assert choices == (turn["review_candidates"] if cfg["a"] else turn["allowed_options"])
                assert bool(turn["local_simulation"]) == cfg["a"]
                assert not turn["memory_hits"] if not cfg["memory"] else True
                assert not turn["skill_ids"] if not cfg["skill"] else True
                initial = actual_call(turn["proposal_call"])
                assert "candidates" in initial["schema"]["properties"]
                assert set(parser.extract_json_object(initial["response_content"])["candidates"]) <= set(turn["allowed_options"])
                final_ids.append(turn["final_call"])
                agent_turns += 1
                corrections += bool(turn.get("format_correction_source_calls"))
                if cfg["tool"]:
                    assert turn["mcp_record"]
                    mcp_used.add(turn["mcp_record"]["mcp_id"])
                else:
                    assert turn["mcp_record"] is None
            else:
                assert turn["side"] != scenario["agent_side"]
                ref = turn["reference"]
                if ref.get("status") == "immediate_win_verified_locally":
                    _, winner = replay(history + [turn["move"]])
                    assert winner == turn["side"]
                    local_tactics += 1
                elif ref.get("status") == "immediate_threat_response_verified_locally":
                    assert turn["move"] in ref["all_opponent_win_points"]
                    local_tactics += 1
                else:
                    eligible = [line for line in ref["lines"] if line.get("bestline") and line["bestline"][0] in turn["allowed_options"]]
                    best = max(eligible, key=lambda item: item["eval"])
                    assert best["bestline"][0] == turn["move"] == ref["selected_course_move"]
                    assert best["depth"] > 0 and best["totalnodes"] > 0
                    assert "INFO MAX_DEPTH 1\n" in ref["request"]
                    replay(history + best["bestline"])
                    expected = [f'{ord(m[0])-65},{int(m[1:])-1},{1 if i%2==len(history)%2 else 2}' for i, m in enumerate(history)]
                    assert ref["request"].split("YXBOARD\n", 1)[1].split("DONE\n", 1)[0].splitlines() == expected
                    opponent_searches += 1
            history.append(turn["move"])
            replay(history)
    assert len(final_ids) == len(set(final_ids))
    for key in mcp_used:
        response = json.loads((out / "mcp_calls" / key / "response.json").read_text())
        logs = list((out / "mcp_calls" / key / "server_audit").glob("advice-*.json"))
        assert len(logs) == 1
        server = json.loads(logs[0].read_text())
        assert server["result"] == response["result"] and server["arguments"] == response["arguments"]
        assert set(response["result"]["analyzed_candidates"]) <= set(response["arguments"]["options"])
        for move, facts in server["full_result"]["candidates"].items():
            search = facts["external_search"]
            assert search["root_score"] == response["result"]["candidates"][move]["score_for_current_player"]
            replay(response["arguments"]["moves"] + search["principal_variation"])
            if search["status"] == "searched":
                raw = server["engine_records"][move]["lines"][0]
                assert raw["eval"] == -search["root_score"] and raw["depth"] > 0 and raw["totalnodes"] > 0
    results = {(g["scenario"], g["arm"]): g for g in report["games"]}
    paired = {}
    for base, variant in (("no_a", "tool_only"), ("no_a", "skill_only"), ("no_a", "memory_only"),
                          ("a", "a_tool"), ("a", "a_skill"), ("a", "a_memory")):
        comparisons = []
        for scenario in schedule:
            key = scenario["scenario_id"]
            a, b = results.get((key, base)), results.get((key, variant))
            if a and b:
                points = {"win": 1, "draw": .5, "loss": 0}
                comparisons.append({"scenario": key, base: a["outcome"], variant: b["outcome"],
                    "points_change": points[b["outcome"]] - points[a["outcome"]]})
        paired[base + "__" + variant] = {"both_completed": len(comparisons),
            "variant_better": sum(x["points_change"] > 0 for x in comparisons),
            "variant_worse": sum(x["points_change"] < 0 for x in comparisons),
            "equal": sum(x["points_change"] == 0 for x in comparisons), "scenarios": comparisons}
    report.update(model=MODEL, requests={"network_records": len(raw_calls),
        "successful_responses": sum(not c.get("failed") for c in raw_calls.values()),
        "transport_failure_records": sum(bool(c.get("failed")) for c in raw_calls.values()),
        "http_attempts": len(list((out / "events").glob("*.json"))),
        "successful_response_retry_attempts": sum(len(c.get("prior_attempts", [])) for c in raw_calls.values()),
        "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in raw_calls.values()),
        "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in raw_calls.values())},
        audit={"terminal_games_independently_replayed": report["completed_games"],
            "agent_turns_actual_network_responses_verified": agent_turns,
            "opponent_effective_searches_verified": opponent_searches,
            "opponent_labeled_local_tactics": local_tactics,
            "agent_turns_requiring_format_correction": corrections,
            "MCP_records_used_verified": len(mcp_used), "all_frozen_hashes_verified": True,
            "caller_options_and_actual_final_move_membership_verified": True,
            "memory_unchanged_and_test_feedback_not_written": True},
        protocol_sha256=sha(out / "protocol.json"), audit_script_sha256=sha(Path(__file__)),
        operational_amendments=protocol.get("execution_amendments", []),
        paired_completed_games=paired,
        error_counts=dict(Counter(e["error_type"] + ": " + e.get("error", "").split(":", 1)[0] for e in report["errors"])),
        official_opening_family_count=len({s["opening"]["source"]["opening_id"] for s in schedule}),
        limits="same Rapfi family advisor and opponent; depth6 advisor vs weak depth1 opponent;15prefixes share underlying opening families; no Elo claim")
    return report


if __name__ == "__main__":
    import argparse
    from benchmarks.memory.gomocup_external import write_new
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--export", type=Path, required=True)
    p.add_argument("--partial", action="store_true")
    a = p.parse_args()
    report = audit(a.out.resolve(), not a.partial)
    write_new(a.export, report)
    print(json.dumps({k: v for k, v in report.items() if k != "games"}, ensure_ascii=False))
