"""Frozen feature/a-core vs the same A plus real MCP/Rapfi evidence.

The original A engine and tools are loaded unchanged from a frozen branch copy.
An external subclass ONLY appends MCP evidence to review/correction prompts.
No B forcing proof, Skill, Memory or answer-derived candidate is enabled.
Author: AI-assisted A/MCP integration experiment, 2026-12-12.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
MODEL = "deepseek-v4.1-flash-mb"
ARMS = ("a_only", "a_rapfi_mcp")
FLAGS = ("CONTEXT_REPLAY", "EVIDENCE_BOUND", "PERCEPTION", "LOOKAHEAD", "ADAPTIVE")


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def checkpoint(out, **record):
    temp = out / f".status-{time.time_ns()}.tmp"
    temp.write_text(json.dumps({"updated": now(), **record}) + "\n")
    temp.replace(out / "status.json")


def attach_evidence(prompt, packet):
    if packet.get("view") == "decision":
        side = "Black X" if packet["side"] == 1 else "White O"
        lines = [prompt, "", "MCP Rapfi decision table:",
                 f"Every score below is for YOU: {side}, before your candidate is played.",
                 "LARGER IS BETTER. A plus sign favors you; a minus sign favors your opponent.",
                 f"| Candidate | Rapfi score for {side} | Verified immediate outcome | Opponent reply |",
                 "| --- | ---: | --- | --- |"]
        for move, entry in packet["candidates"].items():
            score = entry["score_for_current_player"]
            signed = "null" if score is None else f"{score:+}"
            lines.append(f"| {move} | {signed} | {entry['verified_immediate_outcome'] or 'none verified'} | {entry['opponent_reply'] or '-'} |")
        lines.extend(["", "First check which candidates satisfy the exact puzzle objective using the A board and tactical facts.",
                      "Among qualifying moves use the above same-perspective scores; do not mix their magnitudes with A heuristic scores.",
                      "Node counts and principal-variation lengths do not measure how good a move is. A finite score is not a win proof.",
                      "Keep the SAME allowed candidates and JSON keys. Begin your rationale with selected_score=<the EXACT Rapfi table score of your selected move, including its sign, or null>; then explain objective compliance briefly."])
        return "\n".join(lines)
    return (prompt + "\n\nAdditional candidate analysis returned by the MCP Rapfi tool:\n"
            + json.dumps(packet, ensure_ascii=False, sort_keys=True)
            + "\nCompare this with the A local tactical evidence. root_score is from the "
            "ORIGINAL side to move; larger favors that side. It is not a probability, "
            "and its magnitude is not comparable to A heuristic scores. A finite PV is "
            "not a global win proof. Check the exact puzzle objective before following "
            "a generic engine score. Keep the SAME allowed final choices and JSON contract.")


class SharedTransport:
    """Actual request logging; only candidate proposals may be shared/replayed."""

    def __init__(self, out, max_tokens=1600):
        self.out = out
        self.max_tokens = max_tokens
        self.cache_lock = threading.Lock()
        self.slots = threading.Semaphore(2)

    def request(self, system, user, schema, request_id):
        from benchmarks.memory.online_sol import key
        from src.core.llm_client import extract_json_object
        payload = {"model": MODEL, "temperature": 0, "thinking": {"type": "disabled"},
                   "max_tokens": self.max_tokens, "stream": False,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user + "\nJSON contract: "
                                 + json.dumps(schema, ensure_ascii=False)}]}
        path = self.out / "calls" / (request_id + ".json")
        if path.exists():
            raise RuntimeError("Final requests are never silently replayed")
        attempts = []
        started = time.perf_counter()
        for attempt in range(1, 5):
            try:
                with self.slots:
                    write_new(self.out / "events" / f"{request_id}_{attempt}.json",
                              {"started": now(), "request_id": request_id, "attempt": attempt})
                    req = Request("https://llm-center.modelbest.co/v1/chat/completions",
                                  data=json.dumps(payload).encode(),
                                  headers={"Authorization": "Bearer " + key(), "Content-Type": "application/json"})
                    with urlopen(req, timeout=120) as stream:
                        raw = json.load(stream)
                record = {"request_id": request_id, "system": system, "user": user,
                          "schema": schema, "request": payload,
                          "request_sha256": digest(payload), "reported_model": raw.get("model"),
                          "response_content": raw["choices"][0]["message"].get("content") or "",
                          "usage": raw.get("usage", {}), "prior_attempts": attempts,
                          "finish_reason": raw["choices"][0].get("finish_reason"),
                          "elapsed_ms": round((time.perf_counter() - started) * 1000)}
                write_new(path, record)
                if record["reported_model"] != MODEL:
                    raise RuntimeError("Provider returned an unexpected model")
                record["parsed"] = extract_json_object(record["response_content"])
                return record
            except HTTPError as exc:
                attempts.append({"attempt": attempt, "http_status": exc.code})
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (URLError, TimeoutError, OSError) as exc:
                attempts.append({"attempt": attempt, "error_type": type(exc).__name__})
            if attempt < 4:
                time.sleep(min(10, 2 ** attempt))
        write_new(path, {"request_id": request_id, "failed": True, "attempts": attempts})
        raise RuntimeError("Transport failure; no decision was fabricated")

    def call(self, system, user, schema, request_id):
        from src.core.llm_client import extract_json_object
        proposal = "candidates" in (schema or {}).get("properties", {})
        if not proposal:
            return self.request(system, user, schema, request_id), False
        cache_id = digest([system, user, schema])
        path = self.out / "shared_proposals" / (cache_id + ".json")
        with self.cache_lock:
            if path.exists():
                record = json.loads(path.read_text())
                assert [record["system"], record["user"], record["schema"]] == [system, user, schema]
                record["parsed"] = extract_json_object(record["response_content"])
                return record, True
            record = self.request(system, user, schema, request_id)
            write_new(path, record)
            return record, False


def make_client(transport, decision_id):
    from src.core.llm_client import LLMClient

    class Client(LLMClient):
        def __init__(self):
            super().__init__(model=MODEL, api_key="transport-managed", use_json_schema=False)
            self.calls = []

        def chat_json(self, system_prompt, user_prompt, schema=None, **kwargs):
            record, shared = transport.call(system_prompt, user_prompt, schema,
                                            f"{decision_id}_c{len(self.calls) + 1}")
            self.calls.append({"call_id": record["request_id"], "shared": shared,
                               "is_proposal": "candidates" in (schema or {}).get("properties", {}),
                               "system": system_prompt, "user": user_prompt, "schema": schema,
                               "response": record["parsed"]})
            usage = record.get("usage", {})
            meta = self._record_usage(MODEL, 0 if shared else usage.get("prompt_tokens", 0),
                                      0 if shared else usage.get("completion_tokens", 0),
                                      0 if shared else len(record.get("prior_attempts", [])))
            meta["token_usage_estimated"] = False
            return record["parsed"], meta

    return Client()


class MCPBridge:
    def __init__(self, out, protocol, view="full"):
        self.out, self.protocol = out, protocol
        if view not in ("full", "decision"):
            raise ValueError("Unknown MCP evidence view")
        self.view = view
        self.lock = threading.Lock()

    async def _request(self, arguments, folder):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        advisor = self.protocol["advisor"]
        params = StdioServerParameters(command=sys.executable, cwd=str(self.out / "tools_snapshot"),
            args=["-m", "src.tools.mcp_server", "--backend", "rapfi",
                  "--engine-binary", advisor["binary"], "--engine-config", advisor["config"],
                  "--depth", str(advisor["depth"]), "--nodes", str(advisor["nodes"]),
                  "--audit-dir", str(folder / "server_audit")],
            env={"PYTHONPATH": str(self.out / "tools_snapshot")})
        started = time.perf_counter()
        with (folder / "server-stderr.log").open("a") as errlog:
            async with stdio_client(params, errlog=errlog) as streams:
                async with ClientSession(*streams) as session:
                    initialized = await session.initialize()
                    listed = await session.list_tools()
                    names = [tool.name for tool in listed.tools]
                    if "analyze_candidates" not in names:
                        raise RuntimeError("MCP server did not expose analyze_candidates")
                    raw = await asyncio.wait_for(session.call_tool("analyze_candidates", arguments), timeout=90)
                    if raw.isError:
                        raise RuntimeError("MCP analysis returned an error; no direct-call fallback")
                    packet = json.loads(raw.content[0].text)
        return {"arguments": arguments, "result": packet, "protocol_version": initialized.protocolVersion,
                "server_info": initialized.serverInfo.model_dump(), "listed_tools": names,
                "elapsed_ms": round((time.perf_counter() - started) * 1000)}

    def analyze(self, moves, candidates):
        arguments = {"moves": moves, "candidates": candidates}
        if self.view != "full":
            arguments["view"] = self.view
        cache_id = digest(arguments)
        folder = self.out / "mcp_calls" / cache_id
        path = folder / "response.json"
        # One actual tool call per identical position/candidate set. Repeats read
        # that same evidence to avoid introducing fresh search timing into prompts.
        with self.lock:
            if path.exists():
                record = json.loads(path.read_text())
                assert record["arguments"] == arguments
                return record["result"], {"mcp_id": cache_id, "reused": True}
            folder.mkdir(parents=True, exist_ok=False)
            record = asyncio.run(self._request(arguments, folder))
            write_new(path, record)
            return record["result"], {"mcp_id": cache_id, "reused": False}


def engine_for(client, bridge=None):
    from src.common.board_utils import FastBoard, label
    from src.core.engine import GomokuHarnessEngine

    class WithMCP(GomokuHarnessEngine):
        def choose_move(self, board, options=None, *, objective=""):
            self.mcp_records = []
            self.mcp_history = [label(p) for p in
                                (board if isinstance(board, FastBoard) else FastBoard.from_chessboard(board)).moves]
            return super().choose_move(board, options, objective=objective)

        def _append(self, prompt, candidates, phase):
            packet, metadata = bridge.analyze(self.mcp_history, candidates)
            self.mcp_records.append({**metadata, "phase": phase, "candidates": list(candidates)})
            return attach_evidence(prompt, packet)

        def _build_call2_prompt(self, *args, **kwargs):
            prompt = super()._build_call2_prompt(*args, **kwargs)
            return self._append(prompt, kwargs["proposed_moves"], "review")

        def _build_safety_retry_prompt(self, *args, **kwargs):
            prompt = super()._build_safety_retry_prompt(*args, **kwargs)
            probes = list(kwargs.get("fallback_sim") or {})
            return self._append(prompt, probes, "safety_correction") if probes else prompt

    cls = WithMCP if bridge is not None else GomokuHarnessEngine
    return cls(client, enable_tools=True, enable_safety_gate=True, enable_fast_path=True,
               enable_memory=False, enable_skills=False, enable_forcing_proof=False,
               sim_depth=3, enable_context_replay=True, enable_evidence_bound=True,
               enable_adaptive_budget=True)


def prepare(out):
    if (out / "protocol.json").exists():
        raise RuntimeError("Already prepared")
    prior = ROOT / "reports/feature_a_core_review_20261212_3f089cc"
    branch = prior / "checkout/AGE_Gomoku/src"
    shutil.copytree(branch, out / "a_snapshot/src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "src", out / "tools_snapshot/src", ignore=shutil.ignore_patterns("__pycache__"))
    target = out / "tools_snapshot/benchmarks/memory/gomocup_external.py"
    target.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "benchmarks/memory/gomocup_external.py", target)
    runner_dir = out / "runner_snapshot"
    runner_dir.mkdir()
    shutil.copyfile(Path(__file__), runner_dir / Path(__file__).name)
    shutil.copyfile(ROOT / "reports/tool_ab_deepseek_mb_20261212/questions.json", out / "questions.json")
    manifest = {str(p.relative_to(out)): sha(p) for directory in (out / "a_snapshot", out / "tools_snapshot", runner_dir)
                for p in sorted(directory.rglob("*.py"))}
    write_new(out / "source_manifest.json", manifest)
    judge = ROOT / "reports/gomocup_memory_30_20261210/judge"
    protocol = {"created": now(), "model": MODEL, "thinking": "disabled", "temperature": 0,
                "max_tokens": 1600, "network_concurrency": 2,
                "a_commit": json.loads((prior / "review_metadata.json").read_text())["remote_commit"],
                "arms": list(ARMS), "questions": 30, "repetitions_per_arm": 2,
                "schedule": "all A-only first, then A+Rapfi/MCP; same initial proposals cached by exact prompt/schema",
                "a_flags": {"GOMOKU_A_" + flag: "1" for flag in FLAGS},
                "a_config": {"sim_depth": 3, "tools": True, "safety_gate": True,
                             "fast_path": True, "memory": False, "skills": False, "b_forcing_proof": False},
                "objective_policy": "original objective, else original description for two regression questions",
                "adaptive_scope": "A suppresses adaptive early exit for explicit objectives; preserve original behavior",
                "additional_candidates": False,
                "mcp": {"transport": "real official-SDK stdio client/server", "tool": "analyze_candidates",
                        "cache": "same actual evidence reused for identical history/candidate requests",
                        "fallback": "none; MCP failures reported as failures"},
                "advisor": {"binary": str(judge / "pbrain-rapfi"), "config": str(judge / "config.toml"),
                            "nodes": 10000, "depth": 4},
                "engine_hashes": {p.name: sha(p) for p in judge.iterdir()
                                  if p.name in ("pbrain-rapfi", "config.toml", "model260809.bin")},
                "input_hashes": {p.name: sha(p) for p in (out / "questions.json", out / "source_manifest.json")},
                "scope": "known same 30 diagnostic cases, not a new holdout; previous 8/30 and15/30 use a different harness"}
    write_new(out / "protocol.json", protocol)
    checkpoint(out, stage="prepared", unique_positions=30, total_decisions=120)
    print(json.dumps({"prepared": str(out), "a_commit": protocol["a_commit"], "decisions": 120}), flush=True)


def load_runtime(out):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        assert sha(out / name) == expected, name
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected, name
    for name, expected in protocol["engine_hashes"].items():
        assert sha(Path(protocol["advisor"]["binary"]).parent / name) == expected, name
    for key, value in protocol["a_flags"].items():
        os.environ[key] = value
    # Must happen before any src import: parent uses only the original A core,
    # while the independent MCP child imports only the frozen tool implementation.
    if "src.core.engine" in sys.modules:
        raise RuntimeError("A runtime must start in a fresh process")
    sys.path.insert(0, str(out / "a_snapshot"))
    return protocol


def evaluate_case(out, q, arm, transport, bridge):
    from src.common.board_utils import FastBoard
    rows = []
    for repetition in (1, 2):
        path = out / "results" / arm / f"{q['puzzle_id']}_r{repetition}.json"
        if path.exists():
            rows.append(json.loads(path.read_text()))
            continue
        client = make_client(transport, f"{q['puzzle_id']}_{arm}_r{repetition}")
        engine = engine_for(client, bridge if arm == "a_rapfi_mcp" else None)
        started = time.perf_counter()
        row = {"puzzle_id": q["puzzle_id"], "category": q["category"], "arm": arm,
               "repetition": repetition, "best_moves": q["best_moves"]}
        try:
            board = FastBoard.from_move_labels(q["moves"])
            assert board.now_playing == q["side_to_move"]
            state = (board.get_state(), list(board.moves), board.now_playing, board.winner)
            move, trace = engine.choose_move(board, objective=q.get("objective") or q["description"])
            assert state == (board.get_state(), list(board.moves), board.now_playing, board.winner)
            assert not trace.active_skills and not trace.memory_hits and not trace.forcing_proofs
            row.update(status="complete", final_move=move, exact_hit=move in q["best_moves"],
                       model_raw_hit=trace.model_selected_move in q["best_moves"],
                       trace=trace.to_dict(),
                       correct_answer_in_review_candidates=bool(set(trace.proposed_moves) & set(q["best_moves"])))
        except Exception as exc:
            row.update(status="failed", error_type=type(exc).__name__, error=str(exc)[:180])
        row.update(model_calls=client.calls, mcp_records=getattr(engine, "mcp_records", []),
                   elapsed_ms=round((time.perf_counter() - started) * 1000))
        write_new(path, row)
        rows.append(row)
    return rows


def summarize(out):
    rows = [json.loads(p.read_text()) for p in sorted((out / "results").glob("*/*.json"))]
    calls = [json.loads(p.read_text()) for p in (out / "calls").glob("*.json")]
    report = {"model": MODEL, "groups": {}, "calls": {
        "actual_successful": sum(not c.get("failed") for c in calls),
        "failed_requests": sum(bool(c.get("failed")) for c in calls),
        "http_attempts": len(list((out / "events").glob("*.json"))),
        "retry_attempts": sum(len(c.get("prior_attempts", [])) for c in calls),
        "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls),
        "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls),
        "reported_models": sorted({c["reported_model"] for c in calls if "reported_model" in c})},
        "actual_mcp_requests": len(list((out / "mcp_calls").glob("*/response.json")))}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        good = [r for r in group if r["status"] == "complete"]
        report["groups"][arm] = {"completed": len(good), "failed": len(group) - len(good),
            "correct": sum(r["exact_hit"] for r in good), "model_raw_correct": sum(r["model_raw_hit"] for r in good),
            "per_repeat": {str(rep): {"completed": sum(r["repetition"] == rep for r in good),
                                     "correct": sum(r["exact_hit"] for r in good if r["repetition"] == rep)}
                           for rep in (1, 2)},
            "candidate_answer_coverage": sum(r["correct_answer_in_review_candidates"] for r in good),
            "safety_retries": sum(r["trace"]["safety_retried"] for r in good),
            "program_changed_model_choice": sum(r["final_move"] != r["trace"]["model_selected_move"] for r in good),
            "logical_model_calls": sum(r["trace"]["api_calls"] for r in good),
            "fast_paths": dict(Counter(r["trace"]["fast_path"] for r in good)),
            "by_category": {cat: {"correct": sum(r["exact_hit"] for r in good if r["category"] == cat),
                                  "completed": sum(r["category"] == cat for r in good)}
                            for cat in sorted({r["category"] for r in good})}}
    pairs = []
    for r in rows:
        if r["arm"] != "a_only" or r["status"] != "complete":
            continue
        partner = next((s for s in rows if s["arm"] == "a_rapfi_mcp" and s["status"] == "complete"
                        and s["puzzle_id"] == r["puzzle_id"] and s["repetition"] == r["repetition"]), None)
        if partner:
            pairs.append({"puzzle_id": r["puzzle_id"], "repetition": r["repetition"],
                          "a_move": r["final_move"], "combined_move": partner["final_move"],
                          "a_correct": r["exact_hit"], "combined_correct": partner["exact_hit"],
                          "same_proposed": r["trace"]["proposed_moves"] == partner["trace"]["proposed_moves"]})
    report["paired"] = {"pairs": pairs, "gains": sum(not p["a_correct"] and p["combined_correct"] for p in pairs),
                         "losses": sum(p["a_correct"] and not p["combined_correct"] for p in pairs)}
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def selftest(out, protocol):
    from src.common.board_utils import FastBoard
    from src.core.llm_client import LLMClient
    bridge = MCPBridge(out / "selftest", protocol)
    # The bridge's child path is relative to its out; point to the exact frozen code.
    (out / "selftest").mkdir(exist_ok=True)
    os.symlink(out / "tools_snapshot", out / "selftest/tools_snapshot", target_is_directory=True)
    prompts = []
    def mock(system, user, schema, reflect):
        prompts.append(user)
        if "candidates" in schema["properties"]:
            return {"candidates": ["H10", "G8", "J8"], "analysis": "offline wiring test"}
        return {"final_move": "G8", "rationale": "offline wiring test"}
    board = FastBoard.from_move_labels(["H8", "I8", "H9", "I9"])
    a = engine_for(LLMClient(mock_mode=True, mock_handler=mock))
    am, at = a.choose_move(board, objective="Choose a strong move")
    a_prompts = list(prompts)
    prompts.clear()
    b = engine_for(LLMClient(mock_mode=True, mock_handler=mock), bridge)
    bm, bt = b.choose_move(board, objective="Choose a strong move")
    assert am == bm == "G8" and at.simulation_table == bt.simulation_table
    assert a_prompts[0] == prompts[0]
    assert prompts[1].startswith(a_prompts[1]) and "returned by the MCP" in prompts[1]
    assert len(b.mcp_records) == 1
    write_new(out / "selftest/result.json", {"passed": True, "real_model_calls": 0,
              "actual_mcp_calls": 1, "initial_prompts_identical": True,
              "a_local_evidence_unchanged": True, "extra_evidence_only_in_combined_review": True})
    print(json.dumps({"selftest": "passed", "model_calls": 0, "actual_mcp_calls": 1}), flush=True)


def run(out, protocol):
    questions = json.loads((out / "questions.json").read_text())["puzzles"]
    transport = SharedTransport(out)
    bridge = MCPBridge(out, protocol)
    for arm in ARMS:
        checkpoint(out, stage="running", arm=arm, completed_positions=0, total_positions=30)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(evaluate_case, out, q, arm, transport, bridge) for q in questions]
            for count, future in enumerate(as_completed(futures), 1):
                rows = future.result()
                checkpoint(out, stage="running", arm=arm, completed_positions=count, total_positions=30)
                print(json.dumps({"arm": arm, "puzzle_id": rows[0]["puzzle_id"], "completed_positions": count,
                                  "outcomes": [r.get("exact_hit", r.get("error_type")) for r in rows]}), flush=True)
        summarize(out)
    report = summarize(out)
    checkpoint(out, stage="complete", groups=report["groups"], model_requests=report["calls"]["actual_successful"],
               actual_mcp_requests=report["actual_mcp_requests"])
    print(json.dumps({k: report[k] for k in ("model", "groups", "calls", "actual_mcp_requests")}), flush=True)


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
        if args.mode == "selftest":
            selftest(out, protocol)
        else:
            run(out, protocol)


if __name__ == "__main__":
    main()
