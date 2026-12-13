"""Fresh course-options A control vs objective-constrained real MCP integration.

Preparation freezes a new original-A snapshot with TWO documented hook sites.
No old initial proposals can be replayed. Verification uses actual MCP/Rapfi but
zero model calls; run mode uses fresh shared proposals and final network calls.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import shutil

from benchmarks.tool_planning.compare_a_mcp import (
    ROOT, SharedTransport, checkpoint, load_runtime, make_client, now, sha, write_new,
)

ARMS = ("a_course", "a_objective_rapfi_mcp")
PRIOR = ROOT / "reports/a_rapfi_evidence_repair_30_20261212"


def prepare(out):
    if (out / "protocol.json").exists():
        raise RuntimeError("Output already prepared")
    shutil.copytree(PRIOR / "a_snapshot", out / "a_snapshot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "src", out / "tools_snapshot/src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "src/tools", out / "a_snapshot/src/tools", ignore=shutil.ignore_patterns("__pycache__"))
    target = out / "tools_snapshot/benchmarks/memory/gomocup_external.py"
    target.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "benchmarks/memory/gomocup_external.py", target)
    shutil.copyfile(PRIOR / "questions.json", out / "questions.json")
    # Original A behavior is preserved by default hook methods in the subclass.
    # Both arms run this same patched A. Keep the exact integration diff reviewable.
    engine = out / "a_snapshot/src/core/engine.py"
    old = engine.read_text()
    marker = "            trace.proposed_moves = list(proposed)\n"
    assert old.count(marker) == 1
    new = old.replace(marker, "            proposed = self._prepare_review_candidates(fb, proposed, ordered_legal, objective)\n" + marker)
    marker = "            review_options = proposed if self.enable_evidence_bound else ordered_legal"
    assert new.count(marker) == 1
    new = new.replace(marker, "            review_options = self._review_options(proposed, ordered_legal)")
    engine.write_text(new)
    import difflib
    (out / "a-integration.patch").write_text("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
        fromfile="original-A/core/engine.py", tofile="integration-A/core/engine.py")))
    runner = out / "runner_snapshot"
    runner.mkdir()
    for name in ("fixed_a_mcp.py", "compare_a_mcp.py"):
        shutil.copyfile(Path(__file__).with_name(name), runner / name)
    manifest = {str(p.relative_to(out)): sha(p) for directory in (
        out / "a_snapshot", out / "tools_snapshot", runner) for p in sorted(directory.rglob("*.py"))}
    write_new(out / "source_manifest.json", manifest)
    old_protocol = json.loads((PRIOR / "protocol.json").read_text())
    protocol = {k: old_protocol[k] for k in ("model", "thinking", "temperature", "max_tokens", "a_commit", "a_flags", "advisor", "engine_hashes")}
    protocol.update(created=now(), arms=list(ARMS), repetitions_per_arm=2,
        a_config={"tools": True, "safety_gate": True, "fast_path": False,
                  "memory": False, "skills": False, "b_auto_forcing_override": False, "sim_depth": 3},
        integration="same original A plus two review hooks; see a-integration.patch",
        interventions=["course options in both arms", "fresh shared initial proposals",
            "tool arm: bounded runtime shape/VCF predicates, candidate supplementation, objective-constrained schema, Rapfi MCP evidence"],
        algorithm_attribution="objective checking reuses AGE directional classifier and core.forcing VCF solver; not Rapfi-only or B-free algorithm",
        initial_proposals="new; old proposals forbidden because course domain changes prompt",
        score_policy="frozen best_moves; do not regrade outside-domain moves",
        scope="known development diagnostic; no claimed holdout gain; constrained schema is a new hybrid intervention",
        input_hashes={name: sha(out / name) for name in ("questions.json", "source_manifest.json", "a-integration.patch")})
    write_new(out / "protocol.json", protocol)
    checkpoint(out, stage="prepared", questions=30)


def engine_for(transport, decision_id, planner=None):
    from src.core.engine import GomokuHarnessEngine
    from src.tools.planning import objective_engine_class

    class HookedA(GomokuHarnessEngine):
        def _prepare_review_candidates(self, board, proposed, options, objective):
            return list(proposed)

        def _review_options(self, proposed, ordered_legal):
            return proposed if self.enable_evidence_bound else ordered_legal

    cls = objective_engine_class(HookedA) if planner else HookedA
    return cls(make_client(transport, decision_id), enable_tools=True, enable_fast_path=False,
        enable_safety_gate=True, enable_memory=False, enable_skills=False,
        enable_forcing_proof=False, sim_depth=3, enable_context_replay=True,
        enable_evidence_bound=True, enable_adaptive_budget=True,
        **({"planner": planner} if planner else {}))


def planner_for(out, protocol, audit_dir):
    from src.tools.mcp_client import MCPPlanner
    advisor = protocol["advisor"]
    return MCPPlanner(["--backend", "rapfi", "--engine-binary", advisor["binary"],
        "--engine-config", advisor["config"], "--depth", str(advisor["depth"]),
        "--nodes", str(advisor["nodes"])], audit_dir, out / "tools_snapshot")


def verify(out, protocol):
    """Actual MCP and engine verification, not a model accuracy measurement."""
    from src.common.board_utils import FastBoard
    from src.tools.objectives import allowed_options
    from benchmarks.memory.audit_questions import answer_set, pos
    rows = []
    questions = json.loads((out / "questions.json").read_text())["puzzles"]
    planner = planner_for(out, protocol, out / "verification/mcp_calls")
    for q in questions:
        board = FastBoard.from_move_labels(q["moves"])
        options = allowed_options(board)
        proposal = json.loads((PRIOR / "results/a_only" / (q["puzzle_id"] + "_r1.json")).read_text())["trace"]["proposed_moves"]
        # Old proposals are TEST INPUTS ONLY here: no model calls or accuracy claim.
        packet, record = planner.plan(q["moves"], proposal, options, q.get("objective") or q["description"])
        expected = set(q["best_moves"])
        qualifying = set(packet["planning"]["qualifying_moves_in_allowed_options"])
        assert qualifying == expected, q["puzzle_id"]
        accepted = {m for m, f in packet["candidates"].items() if f["objective_check"]["satisfies"]}
        assert accepted and accepted <= expected
        assert set(packet["candidates"]) <= set(options)
        assert not any(key in json.dumps(packet) for key in ("engine_side_score", "nodes_used", "elapsed_ms"))
        black, white = frozenset(map(pos, q["moves"][::2])), frozenset(map(pos, q["moves"][1::2]))
        own, other = (black, white) if board.now_playing == 1 else (white, black)
        assert set(answer_set(q, own, other, frozenset(map(pos, options)))) == qualifying
        folder = Path(record["audit_directory"])
        audit = json.loads(next((folder / "server_audit").glob("planning-*.json")).read_text())
        assert audit["result"] == packet
        # Exercise the exact frozen-A hooks and final schema with a fake model.
        # The evidence is the real MCP result above; this is not a live score.
        class RecordedPlanner:
            def plan(self, moves, proposed, supplied_options, objective):
                assert moves == q["moves"] and supplied_options == options
                return packet, {"transport": "reuse_actual_mcp_for_mock_wiring_only"}

        class FakeTransport:
            def call(self, system, user, schema, request_id):
                if "candidates" in schema["properties"]:
                    response = {"candidates": [m for m in proposal if m in options][:3] or options[:2],
                                "analysis": "mock wiring test only"}
                else:
                    choices = schema["properties"]["final_move"]["enum"]
                    assert set(choices) == accepted
                    response = {"final_move": choices[-1], "rationale": "mock chooses last qualified alternative, no argmax"}
                return {"request_id": request_id, "parsed": response, "usage": {}}, False

        engine = engine_for(FakeTransport(), "mock_" + q["puzzle_id"], RecordedPlanner())
        move, trace = engine.choose_move(board, options, objective=q.get("objective") or q["description"])
        assert move in accepted and trace.model_selected_move == move and trace.api_calls == 2
        rows.append({"puzzle_id": q["puzzle_id"], "proposed": proposal,
            "analyzed": list(packet["candidates"]), "added": packet["planning"]["added_candidates"],
            "rejected": packet["planning"]["rejected_outside_options"], "qualifying": sorted(accepted),
            "mcp_record": record, "actual_engine_searches": len(audit["engine_records"]),
            "frozen_a_mock_schema_and_no_move_override_verified": True})
    result = {"scope": "tool correctness verification, not model scoring", "model_calls": 0,
        "real_mcp_calls": len(rows), "real_engine_searches": sum(r["actual_engine_searches"] for r in rows),
        "independent_predicates_agree": len(rows), "all_review_pools_contain_qualified_legal_move": True,
        "cases": rows}
    write_new(out / "verification/summary.json", result)
    print(json.dumps({k: v for k, v in result.items() if k != "cases"}), flush=True)


def run(out, protocol):
    from src.common.board_utils import FastBoard
    from src.tools.objectives import allowed_options
    transport = SharedTransport(out)
    questions = json.loads((out / "questions.json").read_text())["puzzles"]
    def case(q, index):
        board = FastBoard.from_move_labels(q["moves"])
        options = allowed_options(board)
        for rep in (1, 2):
            order = ARMS if (index + rep) % 2 else ARMS[::-1]
            for arm in order:
                path = out / "results" / arm / f"{q['puzzle_id']}_r{rep}.json"
                if path.exists():
                    continue
                decision_id = f"{q['puzzle_id']}_{arm}_r{rep}"
                planner = planner_for(out, protocol, out / "mcp_calls" / decision_id) if arm == ARMS[1] else None
                engine = engine_for(transport, decision_id, planner)
                state = (board.get_state(), list(board.moves), board.now_playing, board.winner)
                row = {"puzzle_id": q["puzzle_id"], "arm": arm, "repetition": rep, "allowed_options": options}
                try:
                    move, trace = engine.choose_move(board, options, objective=q.get("objective") or q["description"])
                    assert move in options and not trace.active_skills and not trace.memory_hits and not trace.forcing_proofs
                    row.update(status="complete", final_move=move, exact_hit=move in q["best_moves"], trace=trace.to_dict())
                except Exception as exc:
                    row.update(status="failed", error_type=type(exc).__name__, error=str(exc)[:160])
                assert state == (board.get_state(), list(board.moves), board.now_playing, board.winner)
                row.update(model_calls=engine.llm_client.calls,
                    planning_packet=getattr(engine, "planning_packet", None),
                    planning_records=getattr(engine, "planning_records", []))
                write_new(path, row)
        return q["puzzle_id"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for count, future in enumerate(as_completed([pool.submit(case, q, i) for i, q in enumerate(questions)]), 1):
            pid = future.result()
            checkpoint(out, stage="running", completed_positions=count, total_positions=len(questions))
            print(json.dumps({"completed": count, "puzzle_id": pid}), flush=True)
    rows = [json.loads(p.read_text()) for p in (out / "results").glob("*/*.json")]
    summary = {arm: {"correct": sum(r.get("exact_hit", False) for r in rows if r["arm"] == arm),
        "failed": sum(r["status"] != "complete" for r in rows if r["arm"] == arm),
        "per_repeat": {str(rep): sum(r.get("exact_hit", False) for r in rows if r["arm"] == arm and r["repetition"] == rep) for rep in (1, 2)}} for arm in ARMS}
    write_new(out / "summary.json", summary)
    checkpoint(out, stage="complete", summary=summary)
    print(json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "verify", "run"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.mode == "prepare":
        prepare(out)
    else:
        protocol = load_runtime(out)
        verify(out, protocol) if args.mode == "verify" else run(out, protocol)


if __name__ == "__main__":
    main()
