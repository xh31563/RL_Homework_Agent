"""Audit A/MCP raw prompts, model responses and server-side engine transcripts.

Reads completed experiment records only. Never starts a model or tool server.
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
import re
import subprocess

from benchmarks.tool_planning.compare_a_mcp import ARMS, MODEL, sha, summarize, write_new


def replay(history):
    """Independent simple freestyle replay, including terminal boundary checks."""
    board, winner = {}, 0
    for index, move in enumerate(history):
        assert winner == 0, "History/PV continues after a win"
        assert re.fullmatch(r"[A-O](?:[1-9]|1[0-5])", move), move
        x, y = ord(move[0]) - 65, int(move[1:]) - 1
        assert (x, y) not in board, move
        side = 1 if index % 2 == 0 else -1
        board[x, y] = side
        for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
            count = 1
            for direction in (-1, 1):
                distance = 1
                while board.get((x + direction * distance * dx,
                                 y + direction * distance * dy)) == side:
                    count += 1
                    distance += 1
            if count >= 5:
                winner = side
    return board, winner


def audit(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected, name
    manifest = json.loads((out / "source_manifest.json").read_text())
    for name, expected in manifest.items():
        assert sha(out / name) == expected, name
    original_a_files = 0
    repository = Path(__file__).resolve().parents[3]
    assert (out / "questions.json").read_bytes() == (
        repository / "AGE_Gomoku/reports/tool_ab_deepseek_mb_20261212/questions.json").read_bytes()
    for path in sorted((out / "a_snapshot/src").rglob("*.py")):
        relative = "AGE_Gomoku/" + str(path.relative_to(out / "a_snapshot"))
        raw = subprocess.check_output(["git", "show", protocol["a_commit"] + ":" + relative], cwd=repository)
        assert raw == path.read_bytes(), relative
        original_a_files += 1
    spec = importlib.util.spec_from_file_location("frozen_a_response_parser", out / "a_snapshot/src/core/llm_client.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    parse = module.extract_json_object
    questions = {q["puzzle_id"]: q for q in json.loads((out / "questions.json").read_text())["puzzles"]}
    rows = [json.loads(p.read_text()) for p in sorted((out / "results").glob("*/*.json"))]
    calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    for call in calls.values():
        if call.get("failed"):
            continue
        assert call["reported_model"] == MODEL and call["request"]["model"] == MODEL
        assert call["request"]["thinking"] == {"type": "disabled"}
        assert call["request"]["temperature"] == 0
        assert "Authorization" not in call["request"]
    for row in rows:
        if row["status"] != "complete":
            continue
        question = questions[row["puzzle_id"]]
        assert row["best_moves"] == question["best_moves"]
        trace = row["trace"]
        assert not trace["active_skills"] and not trace["memory_hits"] and not trace["forcing_proofs"]
        assert "Recent moves" in trace["board_ascii"] and "Compact rays" in trace["ray_views"]
        for facts in trace["simulation_table"].values():
            if not facts.get("immediate_win"):
                assert facts["a_lookahead"]["depth"] == 3
        assert row["exact_hit"] == (row["final_move"] in question["best_moves"])
        assert row["model_raw_hit"] == (trace["model_selected_move"] in question["best_moves"])
        assert trace["final_move"] == row["final_move"]
        replay(question["moves"] + [row["final_move"]])
        assert len(row["model_calls"]) == trace["api_calls"]
        for call in row["model_calls"]:
            actual = calls[call["call_id"]]
            assert call["response"] == parse(actual["response_content"])
            assert [call["system"], call["user"], call["schema"]] == [actual["system"], actual["user"], actual["schema"]]
        review = next(call for call in row["model_calls"] if not call["is_proposal"])
        assert "Shared decision context:" in review["user"]
        assert review["schema"]["properties"]["final_move"]["enum"] == trace["proposed_moves"]
        if row["arm"] == "a_only":
            assert not row["mcp_records"]
            assert all("Additional candidate analysis returned by the MCP" not in c["user"]
                       for c in row["model_calls"])
        for record in row["mcp_records"]:
            response = json.loads((out / "mcp_calls" / record["mcp_id"] / "response.json").read_text())
            assert response["arguments"] == {"moves": question["moves"], "candidates": record["candidates"]}
    pairs = repeated = 0
    for puzzle_id in questions:
        matches = [r for r in rows if r["puzzle_id"] == puzzle_id and r["status"] == "complete"]
        for repetition in (1, 2):
            pair = {r["arm"]: r for r in matches if r["repetition"] == repetition}
            if len(pair) != 2:
                continue
            a, b = pair["a_only"], pair["a_rapfi_mcp"]
            for field in ("proposed_moves", "simulation_table", "board_ascii", "ray_views", "threats_summary"):
                assert a["trace"][field] == b["trace"][field], (puzzle_id, field)
            assert a["model_calls"][0] == {**b["model_calls"][0], "shared": a["model_calls"][0]["shared"]}
            ac = next(c for c in a["model_calls"] if not c["is_proposal"])
            bc = next(c for c in b["model_calls"] if not c["is_proposal"])
            assert ac["system"] == bc["system"] and ac["schema"] == bc["schema"]
            assert bc["user"].startswith(ac["user"] + "\n\nAdditional candidate analysis returned by the MCP")
            pairs += 1
        for arm in ARMS:
            group = [r for r in matches if r["arm"] == arm]
            if len(group) == 2:
                main = [next(c for c in r["model_calls"] if not c["is_proposal"]) for r in group]
                assert [main[0][k] for k in ("system", "user", "schema")] == [main[1][k] for k in ("system", "user", "schema")]
                assert main[0]["call_id"] != main[1]["call_id"]
                repeated += 1
    engine_rows, local_checks = [], 0
    compact_mcp = {}
    for path in sorted((out / "mcp_calls").glob("*/response.json")):
        packet = json.loads(path.read_text())
        assert "analyze_candidates" in packet["listed_tools"] and packet["protocol_version"]
        logs = list((path.parent / "server_audit").glob("analysis-*.json"))
        assert len(logs) == 1
        server = json.loads(logs[0].read_text())
        assert server["arguments"] == packet["arguments"] and server["result"] == packet["result"]
        assert list(packet["result"]["candidates"]) == packet["arguments"]["candidates"]
        compact_mcp[path.parent.name] = {
            "arguments": packet["arguments"], "protocol_version": packet["protocol_version"],
            "budget": packet["result"]["budget"],
            "candidates": {move: {key: facts[key] for key in (
                "immediate_win", "creates_open_three", "creates_fork", "external_search") if key in facts}
                for move, facts in packet["result"]["candidates"].items()}}
        for candidate, facts in packet["result"]["candidates"].items():
            entry = facts["external_search"]
            history = packet["arguments"]["moves"]
            _, winner = replay(history + entry["principal_variation"])
            if entry["status"] == "searched":
                raw = server["engine_records"][candidate]
                line = raw["lines"][0]
                assert entry["root_score"] == -line["eval"]
                assert entry["principal_variation"] == [candidate] + line["bestline"]
                assert entry["completed_depth_after_candidate"] == line["depth"] >= 1
                assert entry["nodes_used"] == line["totalnodes"] >= 1
                trial = history + [candidate]
                expected = [f'{ord(m[0])-65},{int(m[1:])-1},{1 if i%2==len(trial)%2 else 2}'
                            for i, m in enumerate(trial)]
                assert "INFO RULE 0\n" in raw["request"]
                actual = raw["request"].split("YXBOARD\n", 1)[1].split("DONE\n", 1)[0].splitlines()
                assert actual == expected
                engine_rows.append(entry)
            else:
                assert winner == entry["terminal_winner"] and winner != 0
                assert entry["nodes_used"] == 0
                local_checks += 1
    report = summarize(out)
    report["audit"] = {"original_a_source_files_identical_to_git": original_a_files,
        "same_30_questions_byte_identical_to_prior_run": True,
        "a_perception_context_evidence_bound_and_depth3_verified": True,
        "paired_a_local_evidence_and_candidates_identical": pairs,
        "paired_review_prompts_differ_only_by_mcp_appendix": pairs,
        "repetition_first_review_requests_identical_but_actual_calls_distinct": repeated,
        "no_skills_memory_or_b_forcing_proof": True,
        "mcp_client_result_equals_server_audit": True,
        "actual_mcp_calls": report["actual_mcp_requests"],
        "real_engine_searches": len(engine_rows), "local_terminal_checks": local_checks,
        "actual_depth_histogram": dict(Counter(e["completed_depth_after_candidate"] for e in engine_rows)),
        "engine_reported_nodes_total": sum(e["nodes_used"] for e in engine_rows),
        "score_perspective_protocol_and_pv_legality_verified": True}
    report["rows"] = [{k: r[k] for k in r if k not in ("model_calls", "trace")} | {
        "a_model_candidates": r.get("trace", {}).get("model_proposed_moves", []),
        "a_review_candidates": r.get("trace", {}).get("proposed_moves", []),
        "model_selected_move": r.get("trace", {}).get("model_selected_move"),
        "safety_retried": r.get("trace", {}).get("safety_retried"),
        "rationale": r.get("trace", {}).get("rationale"),
        "api_calls": r.get("trace", {}).get("api_calls")} for r in rows]
    report["mcp_evidence"] = compact_mcp
    report["provenance"] = {"protocol_sha256": sha(out / "protocol.json"),
        "a_commit": protocol["a_commit"], "analysis_script_sha256": sha(Path(__file__)),
        "raw_directory": "AGE_Gomoku/reports/" + out.name,
        "scope": "known diagnostic cases, repeated decisions are not independent puzzles"}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    result = audit(args.out.resolve())
    if args.export:
        write_new(args.export, result)
    print(json.dumps({k: result[k] for k in ("groups", "calls", "audit")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
