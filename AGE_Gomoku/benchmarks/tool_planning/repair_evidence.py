"""Fresh A/full-MCP/compact-MCP comparison after an evidence-presentation repair.

Reuses ONLY the prior actual initial proposals; all final model decisions and
all MCP requests are new. No candidate additions or answer-derived rules.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import shutil
import time

from benchmarks.tool_planning.compare_a_mcp import (
    ROOT, MODEL, MCPBridge, SharedTransport, checkpoint, digest, engine_for,
    load_runtime, make_client, now, sha, write_new,
)

ARMS = ("a_only", "a_full_mcp", "a_decision_mcp")
PRIOR = ROOT / "reports/a_vs_a_rapfi_mcp_30_20261212"


class FixedProposals(SharedTransport):
    def call(self, system, user, schema, request_id):
        if "candidates" not in (schema or {}).get("properties", {}):
            return self.request(system, user, schema, request_id), False
        from src.core.llm_client import extract_json_object
        path = self.out / "prior_proposals" / (digest([system, user, schema]) + ".json")
        if not path.exists():
            raise RuntimeError("Initial prompt differs from frozen prior experiment")
        record = json.loads(path.read_text())
        assert [record["system"], record["user"], record["schema"]] == [system, user, schema]
        record["parsed"] = extract_json_object(record["response_content"])
        return record, True


def citation_check(response, packet):
    move = str(response.get("final_move") or response.get("move") or "").strip().upper()
    candidates = packet["candidates"]
    if move not in candidates:
        return {"move": move, "valid": False, "reason": "not_in_tool_candidates"}
    expected = candidates[move]["score_for_current_player"]
    match = re.search(r"selected_score\s*=\s*(null|[+-]?(?:\d+(?:\.\d*)?|\.\d+))",
                      str(response.get("rationale", "")), re.I)
    reported = None if not match or match.group(1).lower() == "null" else float(match.group(1))
    return {"move": move, "expected": expected, "reported": reported, "present": bool(match),
            "valid": bool(match) and reported == expected}


def prepare(out):
    if (out / "protocol.json").exists():
        raise RuntimeError("Already prepared")
    shutil.copytree(PRIOR / "a_snapshot", out / "a_snapshot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "src", out / "tools_snapshot/src", ignore=shutil.ignore_patterns("__pycache__"))
    adapter = out / "tools_snapshot/benchmarks/memory/gomocup_external.py"
    adapter.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "benchmarks/memory/gomocup_external.py", adapter)
    shutil.copyfile(PRIOR / "questions.json", out / "questions.json")
    shutil.copytree(PRIOR / "shared_proposals", out / "prior_proposals")
    for path in (out / "prior_proposals").glob("*.json"):
        proposal = json.loads(path.read_text())
        dest = out / "reference_calls" / (proposal["request_id"] + ".json")
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(PRIOR / "calls" / dest.name, dest)
    runner = out / "runner_snapshot"
    runner.mkdir()
    for name in ("repair_evidence.py", "compare_a_mcp.py"):
        shutil.copyfile(Path(__file__).with_name(name), runner / name)
    manifest = {str(p.relative_to(out)): sha(p) for directory in (
        out / "a_snapshot", out / "tools_snapshot", runner) for p in sorted(directory.rglob("*.py"))}
    write_new(out / "source_manifest.json", manifest)
    old = json.loads((PRIOR / "protocol.json").read_text())
    protocol = {**old, "created": now(), "arms": list(ARMS), "total_final_decisions": 180,
                "schedule": "rotate three arms by question and repetition; all final requests new",
                "initial_proposals": "frozen actual prior proposals reused for every arm; no new proposal calls",
                "prior_protocol_sha256": sha(PRIOR / "protocol.json"),
                "repair": "single-perspective compact MCP view, no opponent score/node counts/PV lengths; explicit selected-score citation in rationale",
                "citation_policy": "audit only; no move override, auto-retry or exclusion based on citation",
                "additional_candidates": False,
                "input_hashes": {p.name: sha(p) for p in (out / "questions.json", out / "source_manifest.json")},
                "prior_proposal_hashes": {p.name: sha(p) for p in (out / "prior_proposals").glob("*.json")},
                "scope": "known development diagnostic; two previously observed failures motivated generic presentation repair; not fresh holdout"}
    write_new(out / "protocol.json", protocol)
    checkpoint(out, stage="prepared", unique_positions=30, total_final_decisions=180)
    print(json.dumps({"prepared": str(out), "arms": list(ARMS), "new_final_requests": 180}), flush=True)


def evaluate(out, q, arm, repetition, transport, bridge):
    from src.common.board_utils import FastBoard
    path = out / "results" / arm / f"{q['puzzle_id']}_r{repetition}.json"
    if path.exists():
        return json.loads(path.read_text())
    client = make_client(transport, f"{q['puzzle_id']}_{arm}_r{repetition}")
    engine = engine_for(client, bridge)
    started = time.perf_counter()
    row = {"puzzle_id": q["puzzle_id"], "category": q["category"], "arm": arm,
           "repetition": repetition, "best_moves": q["best_moves"]}
    try:
        board = FastBoard.from_move_labels(q["moves"])
        state = (board.get_state(), list(board.moves), board.now_playing, board.winner)
        move, trace = engine.choose_move(board, objective=q.get("objective") or q["description"])
        assert state == (board.get_state(), list(board.moves), board.now_playing, board.winner)
        assert not trace.active_skills and not trace.memory_hits and not trace.forcing_proofs
        row.update(status="complete", final_move=move, exact_hit=move in q["best_moves"],
                   model_raw_hit=trace.model_selected_move in q["best_moves"], trace=trace.to_dict(),
                   correct_answer_in_review_candidates=bool(set(trace.proposed_moves) & set(q["best_moves"])))
        if arm == "a_decision_mcp":
            main = next(r for r in engine.mcp_records if r["phase"] == "review")
            packet = json.loads((out / "mcp_calls" / main["mcp_id"] / "response.json").read_text())["result"]
            response = next(c["response"] for c in client.calls if not c["is_proposal"])
            row["score_citation"] = citation_check(response, packet)
    except Exception as exc:
        row.update(status="failed", error_type=type(exc).__name__, error=str(exc)[:180])
    row.update(model_calls=client.calls, mcp_records=getattr(engine, "mcp_records", []),
               elapsed_ms=round((time.perf_counter() - started) * 1000))
    write_new(path, row)
    return row


def summarize(out):
    rows = [json.loads(p.read_text()) for p in sorted((out / "results").glob("*/*.json"))]
    calls = [json.loads(p.read_text()) for p in (out / "calls").glob("*.json")]
    report = {"model": MODEL, "groups": {}, "calls": {
        "new_successful": sum(not c.get("failed") for c in calls),
        "failed_requests": sum(bool(c.get("failed")) for c in calls),
        "http_attempts": len(list((out / "events").glob("*.json"))),
        "retry_attempts": sum(len(c.get("prior_attempts", [])) for c in calls),
        "prior_initial_proposals_reused": len(list((out / "prior_proposals").glob("*.json"))),
        "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls),
        "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls),
        "reported_models": sorted({c["reported_model"] for c in calls if "reported_model" in c})},
        "actual_mcp_requests": len(list((out / "mcp_calls").glob("*/response.json")))}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        good = [r for r in group if r["status"] == "complete"]
        report["groups"][arm] = {"completed": len(good), "failed": len(group) - len(good),
            "correct": sum(r["exact_hit"] for r in good), "model_raw_correct": sum(r["model_raw_hit"] for r in good),
            "per_repeat": {str(i): {"completed": sum(r["repetition"] == i for r in good),
                                   "correct": sum(r["exact_hit"] for r in good if r["repetition"] == i)} for i in (1, 2)},
            "candidate_answer_coverage": sum(r["correct_answer_in_review_candidates"] for r in good),
            "safety_retries": sum(r["trace"]["safety_retried"] for r in good),
            "program_changed_model_choice": sum(r["final_move"] != r["trace"]["model_selected_move"] for r in good),
            "score_citation_valid": sum(r.get("score_citation", {}).get("valid", False) for r in good),
            "by_category": {cat: {"correct": sum(r["exact_hit"] for r in good if r["category"] == cat),
                                  "completed": sum(r["category"] == cat for r in good)}
                            for cat in sorted({r["category"] for r in good})}}
    pairs = []
    for pid in sorted({r["puzzle_id"] for r in rows}):
        for repetition in (1, 2):
            group = {r["arm"]: r for r in rows if r["puzzle_id"] == pid and r["repetition"] == repetition and r["status"] == "complete"}
            if len(group) == 3:
                pairs.append({"puzzle_id": pid, "repetition": repetition,
                              **{arm: {"move": r["final_move"], "correct": r["exact_hit"]} for arm, r in group.items()}})
    report["paired"] = pairs
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def run(out, protocol):
    for name, expected in protocol["prior_proposal_hashes"].items():
        assert sha(out / "prior_proposals" / name) == expected
    transport = FixedProposals(out)
    full = MCPBridge(out, protocol, "full")
    compact = MCPBridge(out, protocol, "decision")
    questions = json.loads((out / "questions.json").read_text())["puzzles"]
    def case(q, index):
        rows = []
        for repetition in (1, 2):
            rotation = (index + repetition - 1) % 3
            order = ARMS[rotation:] + ARMS[:rotation]
            for arm in order:
                bridge = None if arm == "a_only" else full if arm == "a_full_mcp" else compact
                rows.append(evaluate(out, q, arm, repetition, transport, bridge))
        return rows
    checkpoint(out, stage="running", completed_positions=0, total_positions=30)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(case, q, i) for i, q in enumerate(questions)]
        for count, future in enumerate(as_completed(futures), 1):
            rows = future.result()
            checkpoint(out, stage="running", completed_positions=count, total_positions=30)
            print(json.dumps({"puzzle_id": rows[0]["puzzle_id"], "completed_positions": count,
                              "outcomes": {arm: [r.get("exact_hit", r.get("error_type")) for r in rows if r["arm"] == arm] for arm in ARMS}}), flush=True)
    report = summarize(out)
    checkpoint(out, stage="complete", groups=report["groups"], model_requests=report["calls"]["new_successful"])
    print(json.dumps({k: report[k] for k in ("groups", "calls", "actual_mcp_requests")}), flush=True)


def selftest(out, protocol):
    folder = out / "selftest"
    folder.mkdir(exist_ok=True)
    (folder / "tools_snapshot").symlink_to(out / "tools_snapshot", target_is_directory=True)
    full, _ = MCPBridge(folder, protocol, "full").analyze(["H8", "I8", "H9", "I9"], ["H10", "G8", "J8"])
    compact, _ = MCPBridge(folder, protocol, "decision").analyze(["H8", "I8", "H9", "I9"], ["H10", "G8", "J8"])
    assert compact["view"] == "decision"
    for move, entry in compact["candidates"].items():
        assert entry["score_for_current_player"] == full["candidates"][move]["external_search"]["root_score"]
    forbidden = ("engine_side_score", "principal_variation", "nodes_used", "score_delta")
    assert not any(key in json.dumps(compact) for key in forbidden)
    write_new(folder / "result.json", {"passed": True, "real_model_calls": 0, "actual_mcp_calls": 2,
                                      "views_score_equivalent": True, "audit_retains_full_packet": True})
    print(json.dumps({"selftest": "passed", "model_calls": 0, "actual_mcp_calls": 2}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "selftest", "run", "summarize"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.mode == "prepare":
        prepare(out)
    elif args.mode == "summarize":
        print(json.dumps(summarize(out), ensure_ascii=False))
    else:
        protocol = load_runtime(out)
        selftest(out, protocol) if args.mode == "selftest" else run(out, protocol)


if __name__ == "__main__":
    main()
