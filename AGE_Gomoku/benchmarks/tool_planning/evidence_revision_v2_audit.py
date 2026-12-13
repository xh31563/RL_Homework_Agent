"""Independent response, frozen-input, MCP and shared-score audit for V2."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

from benchmarks.tool_planning.evidence_revision_v2 import ARMS, check_frozen
from src.tools.evidence_policy import layered_prompt, preferred, review_schema
from benchmarks.tool_planning.compare_a_mcp import MODEL, digest, sha, write_new
from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.memory.gomocup_external import Rapfi
from benchmarks.memory.audit_questions import gaps, pos, label
from src.common.board_utils import FastBoard, xy
from src.tools.conflict_server import support_decision, validate_counterline


def score_and_audit(out):
    protocol = check_frozen(out)
    qs = json.loads((out / "source_questions.json").read_text())["questions"]
    judge = Rapfi(protocol["advisor"]["binary"], protocol["advisor"]["config"])
    calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    assert len(qs) == 50 and len({q["puzzle_id"] for q in qs}) == 50
    for c in calls.values():
        if c.get("failed"):
            continue
        assert c["reported_model"] == c["request"]["model"] == MODEL
        assert c["request_sha256"] == digest(c["request"])
        assert c["request"]["max_tokens"] == 1600 and c["request"]["temperature"] == 0
        assert c["request"]["thinking"] == {"type": "disabled"}
    results = []
    allrows = []
    usedcalls = set()
    for q in qs:
        rows = {a: json.loads((out / "results" / a / (q["puzzle_id"] + ".json")).read_text()) for a in ARMS}
        source = json.loads((out / "source_scores" / (q["puzzle_id"] + ".json")).read_text())
        values = dict(source["values"])
        for arm, row in rows.items():
            assert row["arm"] == arm and row["puzzle_id"] == q["puzzle_id"]
            inp_path = out / "inputs" / ARMS[arm][0] / (q["puzzle_id"] + ".json")
            inp = json.loads(inp_path.read_text())
            assert row["source_input_sha256"] == sha(inp_path)
            if "review_user" not in inp:
                assert row["status"] == "failed" and row["error_type"] == "InheritedProposalFailure"
                continue
            first = calls[row["review_call_id"]]
            assert row["review_call_id"] not in usedcalls
            usedcalls.add(row["review_call_id"])
            if not first.get("failed"):
                assert row["review_user"] == first["user"] and row["review_schema"] == first["schema"]
                assert first["system"] == inp["system"]
            if ARMS[arm][1] == "old":
                assert row["review_user"] == inp["review_user"] and row["review_schema"] == inp["review_schema"]
            else:
                assert row["review_user"] == layered_prompt(inp, q)
                assert row["review_schema"] == review_schema(inp["review_schema"], bool(inp["tool_packet"]))
                assert first["schema"]["properties"]["final_move"]["enum"] == inp["review_schema"]["properties"]["final_move"]["enum"]
                if "final_schema" in row:
                    assert row["final_schema"] == inp["review_schema"]
            if "final_call_id" in row:
                last = calls[row["final_call_id"]]
                assert row["final_call_id"] not in usedcalls
                usedcalls.add(row["final_call_id"])
                if not last.get("failed"):
                    assert last["user"] == row["final_user"] and last["schema"] == row["final_schema"]
            if row["status"] != "complete":
                continue
            replay(q["moves"] + [row["final_move"]])
            cid = row.get("final_call_id", row["review_call_id"])
            response = json.loads(calls[cid]["response_content"])
            assert response["final_move"] == row["final_move"]
            assert row["final_move"] in calls[cid]["schema"]["properties"]["final_move"]["enum"]
            if ARMS[arm][1] == "new" and inp["tool_packet"]:
                baseline = preferred(inp["tool_packet"])
                provisional = json.loads(first["response_content"])
                if provisional["final_move"] != baseline:
                    assert "verification" in row
                else:
                    assert "verification" not in row
            move = row["final_move"]
            if move in values:
                continue
            path = out / "judge_calls" / q["puzzle_id"] / (move + ".json")
            if not path.exists():
                board = FastBoard.from_move_labels(q["moves"])
                board.play_stone(xy(move))
                if board.is_ended():
                    record = {"move": move, "value": 30000 if board.winner else 0, "verification": "local_terminal"}
                else:
                    history = q["moves"] + [move]
                    black = frozenset(map(pos, history[::2])); white = frozenset(map(pos, history[1::2]))
                    own, opp = (black, white) if len(history) % 2 == 0 else (white, black)
                    wins = gaps(own, opp, 1)
                    if wins:
                        record = {"move": move, "value": -29999, "verification": "opponent_immediate_win_verified_locally",
                                  "winning_replies": sorted(label(p) for p in wins)}
                    else:
                        raw = judge.analyze(history, nodes=protocol["referee"]["continuation_nodes"], multipv=1,
                                            max_depth=protocol["referee"]["continuation_depth"], start_depth=1)
                        line = raw["lines"][0]
                        assert line.get("totalnodes", 0) > 0 and line.get("depth", 0) > 0
                        replay(history + line["bestline"])
                        record = {"move": move, "value": -line["eval"], "verification": "searched", "engine": raw}
                write_new(path, record)
            values[move] = json.loads(path.read_text())["value"]
        best = max(values.values())
        answers = {}
        for arm, row in rows.items():
            answer = {"status": row["status"], "near_optimal": False, "within_50": False, "within_200": False}
            if row["status"] == "complete":
                regret = best - values[row["final_move"]]
                answer.update(move=row["final_move"], regret=regret, near_optimal=regret <= 100,
                              within_50=regret <= 50, within_200=regret <= 200)
            else:
                answer["error_type"] = row.get("error_type")
            answers[arm] = answer
        historic = {a: {**v, "new_pool_regret": best - values[v["move"]] if v["status"] == "complete" else None}
                    for a, v in source["answers"].items() if a in ["a", "tool_only", "a_tool"]}
        results.append({"puzzle_id": q["puzzle_id"], "values": values, "answers": answers,
                        "historical": historic, "best_value": best})
        allrows.extend(rows.values())
        print(json.dumps({"scored": q["puzzle_id"]}), flush=True)
    assert set(calls) == usedcalls, (set(calls) - usedcalls)
    verification_count, preflight_count = 0, 0
    for path in (out / "verification_calls").glob("*/response.json"):
        item = json.loads(path.read_text())
        audits = list((path.parent / "server_audit").glob("comparison-*.json"))
        assert len(audits) == 1
        server = json.loads(audits[0].read_text())
        assert item["arguments"] == server["arguments"] and item["result"] == server["result"]
        args, result = item["arguments"], item["result"]
        scores = {m: x["score_for_current_player"] for m, x in result["deeper_comparison"]["candidates"].items()}
        check = validate_counterline(args["moves"], args["recommended"], args["counterline"])
        assert check == result["line_check"]
        assert "override_supported" not in result
        assert result["decision_policy"] == "advisory_only_original_legal_choices_unchanged"
        delta = scores[args["alternative"]] - scores[args["recommended"]]
        assert result["alternative_minus_recommended"] == delta
        assert result["comparison"] == ("alternative_higher" if delta > 0 else "recommendation_higher" if delta < 0 else "tie")
        for move, record in server["engine_records"].items():
            search = server["full_result"]["candidates"][move]["external_search"]
            if search["status"] == "searched":
                assert search["root_score"] == -record["lines"][0]["eval"]
                assert record["lines"][0]["totalnodes"] > 0
                replay(args["moves"] + search["principal_variation"])
        if server["conditional_search"]:
            raw = server["conditional_search"]["lines"][0]
            assert result["score_after_recommended_and_opponent_reply"] == raw["eval"]
            replay(args["moves"] + args["counterline"][:2] + raw["bestline"])
        if path.parent.name.startswith("preflight_"):
            preflight_count += 1
        else:
            verification_count += 1
    groups = {}
    for arm in ARMS:
        answers = [r["answers"][arm] for r in results]
        ownrows = [r for r in allrows if r["arm"] == arm]
        call_ids = [r[k] for r in ownrows for k in ("review_call_id", "final_call_id") if k in r]
        owncalls = [calls[k] for k in call_ids]
        regrets = [a["regret"] for a in answers if a["status"] == "complete"]
        groups[arm] = {"score": sum(x["near_optimal"] for x in answers),
                     "within_50": sum(x["within_50"] for x in answers), "within_200": sum(x["within_200"] for x in answers),
                     "completed": sum(x["status"] == "complete" for x in answers),
                     "failures": dict(Counter(x.get("error_type") for x in answers if x["status"] != "complete")),
                     "median_regret": median(regrets) if regrets else None,
                     "model_calls": len(owncalls),
                     "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in owncalls),
                     "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in owncalls),
                     "override_attempts": sum("provisional_move" in r for r in ownrows),
                     "alternative_higher_after_search": sum(r.get("verification", {}).get("comparison") == "alternative_higher" for r in ownrows),
                     "alternative_finally_selected": sum("verification" in r and r.get("final_move") == r.get("provisional_move") for r in ownrows),
                     "counterline_ignored": sum(r.get("counterline_ignored", False) for r in ownrows)}
    pairs = {}
    for a, b in [("a_old", "a_new"), ("tool_old", "tool_new"), ("a_tool_old", "a_tool_new")]:
        pairs[a + "→" + b] = {"gains": [r["puzzle_id"] for r in results if not r["answers"][a]["near_optimal"] and r["answers"][b]["near_optimal"]],
                              "losses": [r["puzzle_id"] for r in results if r["answers"][a]["near_optimal"] and not r["answers"][b]["near_optimal"]]}
    history = {a: {"original_score": sum(r["historical"][a]["near_optimal"] for r in results),
                   "same_new_pool_score": sum(v is not None and v <= 100 for v in [r["historical"][a]["new_pool_regret"] for r in results])}
               for a in ["a", "tool_only", "a_tool"]}
    report = {"model": MODEL, "groups": groups, "pairs": pairs, "results": results, "history": history,
        "requests": {"files": len(calls), "successful": sum(not c.get("failed") for c in calls.values()),
                     "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls.values()),
                     "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls.values()),
                     "http_attempts": len(list((out / "events").glob("*.json"))), "new_mcp_verifications": verification_count,
                     "preflight_mcp_verifications": preflight_count},
        "audit": {"frozen_assets": True, "old_prompt_exact": True, "soft_policy_exact": True,
                  "fresh_model_responses": True, "same_move_same_judge_value": True, "mcp_equals_server": True},
        "protocol_sha256": sha(out / "protocol.json"), "auditor_sha256": sha(Path(__file__))}
    if (out / "audited_results.json").exists():
        assert json.loads((out / "audited_results.json").read_text()) == report
    else:
        write_new(out / "audited_results.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False), flush=True)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    score_and_audit(args.out.resolve())
