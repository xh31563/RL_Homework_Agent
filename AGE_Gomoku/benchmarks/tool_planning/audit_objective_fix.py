"""Independent read-only audit of objective-aware MCP correctness verification."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from benchmarks.memory.audit_questions import answer_set, pos
from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.tool_planning.compare_a_mcp import sha, write_new


def audit(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected
    repository = Path(__file__).resolve().parents[3]
    original_count = 0
    original_a = out.parent / "a_rapfi_evidence_repair_30_20261212/a_snapshot/src"
    for old in original_a.rglob("*.py"):
        relative = old.relative_to(original_a)
        current = out / "a_snapshot/src" / relative
        expected = subprocess.check_output(["git", "show", protocol["a_commit"] + ":AGE_Gomoku/src/" + str(relative)], cwd=repository)
        assert old.read_bytes() == expected
        if str(relative) != "core/engine.py":
            assert current.read_bytes() == expected
            original_count += 1
    questions = json.loads((out / "questions.json").read_text())["puzzles"]
    summary = json.loads((out / "verification/summary.json").read_text())
    assert summary["model_calls"] == 0 and not list((out / "calls").glob("*.json"))
    packets = {}
    searches, terminal, depths, rejected, cases = 0, 0, Counter(), 0, []
    for path in (out / "verification/mcp_calls").glob("*/response.json"):
        response = json.loads(path.read_text())
        args, packet = response["arguments"], response["result"]
        assert "plan_candidates" in response["listed_tools"] and response["protocol_version"]
        logs = list((path.parent / "server_audit").glob("planning-*.json"))
        assert len(logs) == 1
        server = json.loads(logs[0].read_text())
        assert server["arguments"] == args and server["result"] == packet
        full = server["full_result"]
        assert list(full["candidates"]) == list(packet["candidates"])
        assert set(packet["candidates"]) <= set(args["options"])
        assert not any(k in json.dumps(packet) for k in ("engine_side_score", "nodes_used", "elapsed_ms"))
        for move, facts in full["candidates"].items():
            e = facts["external_search"]
            assert packet["candidates"][move]["score_for_current_player"] == e["root_score"]
            assert packet["candidates"][move]["objective_check"] == facts["objective_check"]
            _, winner = replay(args["moves"] + e["principal_variation"])
            if e["status"] == "searched":
                raw = server["engine_records"][move]
                line = raw["lines"][0]
                assert e["root_score"] == -line["eval"] == -e["engine_side_score"]
                assert e["principal_variation"] == [move] + line["bestline"]
                assert e["nodes_used"] == line["totalnodes"] > 0
                assert e["completed_depth_after_candidate"] == line["depth"] > 0
                trial = args["moves"] + [move]
                expected = [f'{ord(m[0])-65},{int(m[1:])-1},{1 if i%2==len(trial)%2 else 2}' for i, m in enumerate(trial)]
                assert raw["request"].split("YXBOARD\n")[1].split("DONE\n")[0].splitlines() == expected
                depths[line["depth"]] += 1
                searches += 1
            else:
                assert e["terminal_winner"] == winner
                terminal += 1
        key = tuple(args["moves"])
        assert key not in packets
        packets[key] = packet
    for q in questions:
        packet = packets[tuple(q["moves"])]
        options = packet["planning"]["allowed_options"]
        black, white = frozenset(map(pos, q["moves"][::2])), frozenset(map(pos, q["moves"][1::2]))
        own, other = (black, white) if len(q["moves"]) % 2 == 0 else (white, black)
        accepted = set(answer_set(q, own, other, frozenset(map(pos, options))))
        assert accepted == set(q["best_moves"]) == set(packet["planning"]["qualifying_moves_in_allowed_options"])
        for move, facts in packet["candidates"].items():
            assert facts["objective_check"]["satisfies"] == (move in accepted)
        choices = [move for move, facts in packet["candidates"].items() if facts["objective_check"]["satisfies"]]
        assert choices
        rejected += len(packet["planning"]["rejected_outside_options"])
        cases.append({"puzzle_id": q["puzzle_id"], "analyzed": list(packet["candidates"]),
            "objective_qualified": choices, "added": packet["planning"]["added_candidates"],
            "removed_outside_options": packet["planning"]["rejected_outside_options"]})
    assert searches == summary["real_engine_searches"] and len(packets) == summary["real_mcp_calls"] == 30
    assert all(r["frozen_a_mock_schema_and_no_move_override_verified"] for r in summary["cases"])
    return {"scope": "real tool correctness and mock boundary verification; NOT real model accuracy",
        "real_model_calls": 0, "actual_mcp_calls": len(packets), "actual_engine_searches": searches,
        "local_terminal_checks": terminal, "depth_histogram": dict(depths),
        "objective_sets_equal_independent_checker_and_frozen_answers": 30,
        "legal_objective_candidate_coverage": 30, "removed_outside_options_count": rejected,
        "original_a_files_byte_identical_except_engine": original_count,
        "engine_integration": "two hook sites only; a-integration.patch",
        "original_a_mock_schema_and_no_move_override_checks": 30,
        "protocol_sha256": sha(out / "protocol.json"), "audit_script_sha256": sha(Path(__file__)),
        "batch": "AGE_Gomoku/reports/" + out.name, "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--export", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.out.resolve())
    write_new(args.export, result)
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
