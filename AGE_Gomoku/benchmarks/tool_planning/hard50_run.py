"""Eight-arm natural Gomocup diagnostic, fixed assets and independent scoring.

Two equal logical model calls per arm. Initial proposals are shared within each
A profile, plugins injected only into final review. No answer-derived schemas.
"""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time

from benchmarks.tool_planning.compare_a_mcp import ROOT, MODEL, SharedTransport, digest, sha, write_new, now

ARMS = ("no_a", "tool_only", "skill_only", "memory_only", "a", "a_tool", "a_skill", "a_memory")
OBJECTIVE = "Choose the strongest legal move for winning this freestyle Gomoku game. Compare attack and defense; no prescribed tactical shape is required."
LOCK = threading.RLock()


def config(arm):
    return {"a": arm == "a" or arm.startswith("a_"),
            "tool": arm in ("tool_only", "a_tool"),
            "skill": arm in ("skill_only", "a_skill"), "memory": arm in ("memory_only", "a_memory")}


def prepare(out):
    if (out / "protocol.json").exists():
        raise RuntimeError("Already frozen")
    questions = json.loads((out / "questions.json").read_text())["questions"]
    assert len(questions) == 50
    shutil.copytree(ROOT / "src", out / "tools_snapshot/src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "reports/a_rapfi_evidence_repair_30_20261212/a_snapshot", out / "a_snapshot", ignore=shutil.ignore_patterns("__pycache__"))
    adapter = out / "tools_snapshot/benchmarks/memory/gomocup_external.py"
    adapter.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "benchmarks/memory/gomocup_external.py", adapter)
    memsrc = ROOT / "reports/memory_calibrated_four_way_20261212"
    for name in ("local_frozen.json", "whole_frozen.json", "empty_cases.json"):
        shutil.copyfile(memsrc / name, out / name)
    shutil.copytree(ROOT / "src/skills/library_tactical_v3", out / "skill_frozen")
    # Retrieval is computed before any online answers, from frozen training-only
    # memories. It does not validate against, or write, this evaluation's answers.
    from src.common.board_utils import FastBoard
    from src.core.perception import build_board_context
    from src.skills.loader import SkillLibrary
    from src.skills.router import SkillRouter
    from src.memory.episodes import CombinedMemoryStore, LocalSummaryStore, WholeGameMemoryStore
    router = SkillRouter(SkillLibrary(str(out / "skill_frozen")), mode="dynamic", max_skills=2)
    memory = CombinedMemoryStore(LocalSummaryStore(out / "empty_cases.json", out / "local_frozen.json"),
                                 WholeGameMemoryStore(out / "whole_frozen.json"))
    hints = {}
    for q in questions:
        board = FastBoard.from_move_labels(q["moves"])
        ctx = build_board_context(board, allowed_options=q["allowed_options"])
        skill = router.route(ctx, objective=OBJECTIVE)
        hint = memory.retrieve_verified(ctx)
        hints[q["puzzle_id"]] = {"skill": skill.to_dict(), "memory": hint.to_dict(),
            "memory_diagnostics": json.loads(json.dumps(memory.last_diagnostics))}
    write_new(out / "hints_frozen.json", hints)
    runner = out / "runner_snapshot"
    runner.mkdir()
    for name in ("hard50_run.py", "hard50_select.py", "compare_a_mcp.py"):
        shutil.copyfile(Path(__file__).with_name(name), runner / name)
    prior = json.loads((ROOT / "reports/a_rapfi_evidence_repair_30_20261212/protocol.json").read_text())
    manifest = {str(p.relative_to(out)): sha(p) for directory in (out / "a_snapshot", out / "tools_snapshot", runner, out / "skill_frozen")
                for p in sorted(directory.rglob("*")) if p.is_file() and p.suffix in (".py", ".md")}
    write_new(out / "source_manifest.json", manifest)
    frozen = ("questions.json", "hints_frozen.json", "source_manifest.json", "selection_policy.json",
              "local_frozen.json", "whole_frozen.json", "empty_cases.json")
    protocol = {"created": now(), "model": MODEL, "arms": {arm: config(arm) for arm in ARMS},
        "unique_questions": 50, "repetitions": 1, "temperature": 0, "thinking": "disabled", "max_tokens": 1600,
        "logical_model_calls_per_decision": 2, "expected_new_requests": 500,
        "proposal_sharing": "50 fresh A-off proposals and 50 fresh A-on proposals; shared within profile across4 plugins; no old proposal replay",
        "plugin_injection": "final review only; skill context only (no skill candidate checker); frozen combined local+whole memory; no new memory writes",
        "memory": {"local_plans": 59, "whole_episodes": 15, "source": "15 original training games only; no test feedback"},
        "A": {"commit": prior["a_commit"], "five_flags": True, "local_sim_depth": 3,
              "candidate_policy": "preserve3 proposals plus5 heuristic alternatives, or5 root tool alternatives; max8",
              "final_choices": "A evidence-bound uses analysed pool; A-off all caller options",
              "early_exits": "off; explicit objective disables adaptive early exit; no fast/proof/safety automatic override",
              "scope": "budget-matched final-review ablation of original A; expanded proposal pool documented, not byte-identical old three-choice protocol"},
        "advisor": {**prior["advisor"], "nodes": 30000, "depth": 6, "multipv": 5},
        "engine_hashes": prior["engine_hashes"],
        "referee": {"reference_nodes": 500000, "reference_depth": 12, "reference_multipv": 5,
                    "continuation_nodes": 300000, "continuation_depth": 12,
                    "primary_regret_threshold": 100, "sensitivity": [50, 200],
                    "pool": "screen top3 + stronger top5 + all8 final decisions; same action same score for all arms",
                    "bias": "same Rapfi family as advisor at larger budget, not independent engine; finite surrogate not global truth or winrate"},
        "input_hashes": {name: sha(out / name) for name in frozen},
        "freeze_before_model_calls": True, "no_task_predicate_filter_or_answer_schema": True,
        "schedule": "rotate8arms by question,4 position workers,2 network slots; preserve all errors without replacement"}
    write_new(out / "protocol.json", protocol)
    print(json.dumps({"prepared": 50, "arms": 8, "expected_requests": 500}), flush=True)


def setup(out):
    p = json.loads((out / "protocol.json").read_text())
    for name, expected in p["input_hashes"].items():
        assert sha(out / name) == expected, name
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected, name
    for name, expected in p["engine_hashes"].items():
        assert sha(Path(p["advisor"]["binary"]).parent / name) == expected
    if "src.core.engine" in sys.modules:
        raise RuntimeError("Run in a fresh process")
    sys.path.insert(0, str(out / "a_snapshot"))
    return p


class Advisor:
    def __init__(self, out, protocol):
        self.out, self.protocol = out, protocol
        self.lock = threading.Lock()

    async def request(self, arguments, folder):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        a = self.protocol["advisor"]
        params = StdioServerParameters(command=sys.executable, cwd=str(self.out / "tools_snapshot"),
            args=["-m", "src.tools.gomocup_server", "--backend", "rapfi", "--engine-binary", a["binary"],
                  "--engine-config", a["config"], "--depth", str(a["depth"]), "--nodes", str(a["nodes"]),
                  "--audit-dir", str(folder / "server_audit")], env={"PYTHONPATH": str(self.out / "tools_snapshot")})
        with (folder / "stderr.log").open("w") as err:
            async with stdio_client(params, errlog=err) as streams:
                async with ClientSession(*streams) as session:
                    init = await session.initialize()
                    listed = await session.list_tools()
                    assert "advise_position" in [t.name for t in listed.tools]
                    result = await asyncio.wait_for(session.call_tool("advise_position", arguments), timeout=180)
                    if result.isError:
                        raise RuntimeError("MCP advisor failed; no Python fallback")
                    packet = json.loads(result.content[0].text)
        return {"arguments": arguments, "result": packet, "protocol_version": init.protocolVersion}

    def analyze(self, moves, candidates, options):
        arguments = {"moves": moves, "candidates": candidates, "options": options}
        key = digest(arguments)
        folder = self.out / "mcp_calls" / key
        with self.lock:
            path = folder / "response.json"
            if path.exists():
                response = json.loads(path.read_text())
                assert response["arguments"] == arguments
                return response["result"], {"mcp_id": key, "shared": True}
            folder.mkdir(parents=True, exist_ok=False)
            response = asyncio.run(self.request(arguments, folder))
            write_new(path, response)
            return response["result"], {"mcp_id": key, "shared": False}


def build_initial(q, a_on):
    from src.common.board_utils import FastBoard, board_text
    from src.core.perception import build_board_context
    from src.core.engine import GomokuHarnessEngine, _SYSTEM_PROMPT, _build_call1_schema
    from src.core.llm_client import LLMClient
    with LOCK:
        for flag in ("CONTEXT_REPLAY", "EVIDENCE_BOUND", "PERCEPTION", "LOOKAHEAD", "ADAPTIVE"):
            os.environ["GOMOKU_A_" + flag] = "1" if a_on else "0"
        board = FastBoard.from_move_labels(q["moves"])
        ctx = build_board_context(board, allowed_options=q["allowed_options"])
        ordered = ctx.focus_candidates + [m for m in ctx.candidates if m not in ctx.focus_candidates]
        engine = GomokuHarnessEngine(LLMClient(mock_mode=True), enable_fast_path=False,
            enable_safety_gate=False, enable_memory=False, enable_skills=False, enable_forcing_proof=False,
            sim_depth=3, enable_context_replay=a_on, enable_evidence_bound=a_on, enable_adaptive_budget=a_on)
        if a_on:
            user = engine._build_call1_prompt(ctx=ctx, turn_num=len(q["moves"]) + 1,
                skill_inj=None, memory_hint=None, propose_multiple=True, objective=OBJECTIVE)
        else:
            user = ("15x15 freestyle Gomoku. Side to move: " + ("Black X" if board.now_playing == 1 else "White O")
                + "\nBoard:\n" + board_text(board) + "\nChronological moves: " + json.dumps(q["moves"])
                + "\nAllowed options: " + ", ".join(q["allowed_options"])
                + "\n" + OBJECTIVE + '\nPropose 2 or 3 distinct allowed candidates. Return {"candidates":["H8",...],"analysis":"brief plan"}.')
        return _SYSTEM_PROMPT, user, _build_call1_schema(ordered if a_on else q["allowed_options"], True)


def build_review(q, a_on, proposal, packet):
    from src.common.board_utils import FastBoard
    from src.core.perception import build_board_context
    from src.core.engine import GomokuHarnessEngine
    from src.core.llm_client import LLMClient
    from src.core.tools import simulate_candidates
    with LOCK:
        for flag in ("CONTEXT_REPLAY", "EVIDENCE_BOUND", "PERCEPTION", "LOOKAHEAD", "ADAPTIVE"):
            os.environ["GOMOKU_A_" + flag] = "1" if a_on else "0"
        board = FastBoard.from_move_labels(q["moves"])
        ctx = build_board_context(board, allowed_options=q["allowed_options"])
        initial = proposal["candidates"]
        pool = packet["analyzed_candidates"] if packet else list(dict.fromkeys(initial + ctx.focus_candidates))[:8]
        if a_on:
            engine = GomokuHarnessEngine(LLMClient(mock_mode=True), enable_fast_path=False, enable_safety_gate=False,
                enable_memory=False, enable_skills=False, enable_forcing_proof=False, sim_depth=3,
                enable_context_replay=True, enable_evidence_bound=True, enable_adaptive_budget=True)
            local = simulate_candidates(board, pool, depth=3)
            context = engine._build_call1_prompt(ctx=ctx, turn_num=len(q["moves"]) + 1,
                skill_inj=None, memory_hint=None, propose_multiple=True, objective=OBJECTIVE, context_only=True)
            user = "Shared decision context:\n" + context + "\n\n" + engine._build_call2_prompt(
                ctx=ctx, turn_num=len(q["moves"]) + 1, proposed_moves=pool, analysis=proposal.get("analysis", ""),
                sim_table=local, objective=OBJECTIVE, review_only=True, effective_depth=3)
            final_choices = pool
        else:
            _, initial_user, _ = build_initial(q, False)
            local = {}
            user = initial_user.split("\nPropose 2 or 3 distinct allowed candidates.")[0]
            user += "\nYour initial proposal: " + json.dumps(proposal, ensure_ascii=False)
            user += '\nReview your plan and choose any allowed move. Return {"final_move":"H8","rationale":"brief reason"}.'
            final_choices = q["allowed_options"]
        if packet:
            user += "\nMCP general-game evidence:\n" + json.dumps(packet, ensure_ascii=False)
            user += "\nScores use your original side; positive favors you. Search estimates are not proofs. Compare facts before scores; nodes and PV length are not move quality. You may disagree with the estimates."
        schema = {"type": "object", "properties": {"final_move": {"type": "string", "enum": final_choices},
                  "rationale": {"type": "string"}}, "required": ["final_move", "rationale"], "additionalProperties": False}
        return user, schema, pool, local


def run(out, protocol):
    from src.core.llm_client import extract_json_object
    questions = json.loads((out / "questions.json").read_text())["questions"]
    hints = json.loads((out / "hints_frozen.json").read_text())
    transport, advisor = SharedTransport(out), Advisor(out, protocol)
    def case(q, i):
        arms = ARMS[i % 8:] + ARMS[:i % 8]
        proposals = {}
        for arm in arms:
            path = out / "results" / arm / (q["puzzle_id"] + ".json")
            if path.exists():
                continue
            cfg = config(arm)
            started = time.perf_counter()
            row = {"puzzle_id": q["puzzle_id"], "arm": arm, "configuration": cfg, "status": "failed"}
            try:
                a_on = cfg["a"]
                if a_on not in proposals:
                    system, user, schema = build_initial(q, a_on)
                    rec, shared = transport.call(system, user, schema, q["puzzle_id"] + ("_a" if a_on else "_plain") + "_proposal")
                    parsed = rec["parsed"]
                    candidates = parsed.get("candidates")
                    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 3 or len(set(candidates)) != len(candidates) or not set(candidates) <= set(q["allowed_options"]):
                        raise RuntimeError("Invalid model proposal; no silent candidate replacement")
                    proposals[a_on] = rec
                rec = proposals[a_on]
                proposal = rec["parsed"]
                row.update(proposal_call_id=rec["request_id"], initial_candidates=proposal["candidates"])
                packet, mcp_record = advisor.analyze(q["moves"], proposal["candidates"], q["allowed_options"]) if cfg["tool"] else (None, None)
                user, schema, pool, local = build_review(q, a_on, proposal, packet)
                evidence = hints[q["puzzle_id"]]
                if cfg["skill"]:
                    user += "\nRetrieved tactical Skill cards (guidance, not a forced move):\n" + evidence["skill"]["prompt_text"]
                if cfg["memory"]:
                    user += "\nFrozen cross-game Memory (historical evidence, not a current proof):\n" + evidence["memory"]["prompt_text"]
                row.update(review_user=user, review_schema=schema, review_candidates=pool,
                    local_simulation=local, tool_packet=packet, mcp_record=mcp_record,
                    skill_ids=evidence["skill"]["selected_ids"] if cfg["skill"] else [],
                    memory_hits=evidence["memory"]["matched_case_ids"] if cfg["memory"] else [],
                    memory_diagnostics=evidence["memory_diagnostics"] if cfg["memory"] else {})
                final = transport.request(rec["system"], user, schema, q["puzzle_id"] + "_" + arm + "_final")
                parsed = final["parsed"]
                move = str(parsed.get("final_move", "")).strip().upper()
                if move not in schema["properties"]["final_move"]["enum"]:
                    raise RuntimeError("Final move violates allowed schema; no override")
                row.update(status="complete", final_move=move, rationale=parsed.get("rationale", ""), final_call_id=final["request_id"])
            except Exception as exc:
                row.update(error_type=type(exc).__name__, error=str(exc)[:120])
            row["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            write_new(path, row)
        return q["puzzle_id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for n, future in enumerate(as_completed([pool.submit(case, q, i) for i, q in enumerate(questions)]), 1):
            pid = future.result()
            state = {"stage": "running", "completed_positions": n, "total": 50, "time": now()}
            temp = out / ".status.tmp"
            temp.write_text(json.dumps(state))
            temp.replace(out / "status.json")
            print(json.dumps({"completed_positions": n, "puzzle_id": pid}), flush=True)
    rows = [json.loads(p.read_text()) for p in (out / "results").glob("*/*.json")]
    result = {arm: dict(Counter(r["status"] for r in rows if r["arm"] == arm)) for arm in ARMS}
    write_new(out / "run_summary.json", result)
    (out / "status.json").write_text(json.dumps({"stage": "model_complete", "groups": result, "time": now()}))
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    if args.mode == "prepare":
        prepare(out)
    else:
        run(out, setup(out))
