"""Opt-in, frozen same-50 review experiment; existing harness is untouched."""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys

from benchmarks.tool_planning.compare_a_mcp import MODEL, ROOT, SharedTransport, digest, now, sha, write_new

ARMS = {
    "a_old": ("a", "old"), "a_sentence": ("a", "sentence"), "a_new": ("a", "new"),
    "tool_old": ("tool_only", "old"), "tool_new": ("tool_only", "new"),
    "a_tool_old": ("a_tool", "old"), "a_tool_sentence": ("a_tool", "sentence"),
    "a_tool_new": ("a_tool", "new"),
}
EMPHASIS = ("Task (Step 2 - Final Decision): Weigh the objective simulation evidence above "
    "(paying close attention to opp_immediate_wins, opp_reply_wins, opp_reply_creates_unstoppable, "
    "creates_unstoppable_open_four, creates_fork, and score_delta). ")
NO_SCORE_EMPHASIS = EMPHASIS.replace("creates_fork, and score_delta", "and creates_fork")


def sentence_only(user):
    if user.count(EMPHASIS) != 1:
        raise ValueError("Expected exactly one frozen emphasis sentence")
    return user.replace(EMPHASIS, NO_SCORE_EMPHASIS)


def preferred(packet):
    return max(packet["candidates"], key=lambda m: packet["candidates"][m]["score_for_current_player"])


def layered_prompt(row, q):
    """Separate direct rule facts from sampled results and heuristic labels."""
    from src.common.board_utils import FastBoard, board_text, xy
    board = FastBoard.from_move_labels(q["moves"])
    direct, samples, heuristics = {}, {}, {}
    for move, evidence in row["local_simulation"].items():
        child = board.clone()
        child.play_stone(xy(move))
        own, opp = [], []
        if not child.is_ended():
            for candidate in q["allowed_options"]:
                if not child.is_legal(xy(candidate)):
                    continue
                for side, bucket in [(board.now_playing, own), (-board.now_playing, opp)]:
                    probe = child.clone()
                    probe.now_playing = side
                    probe.play_stone(xy(candidate))
                    if probe.is_ended() and probe.winner == side:
                        bucket.append(candidate)
        direct[move] = {"legal": True, "immediate_win": child.is_ended() and child.winner == board.now_playing,
                       "next_one_move_wins_for_you": own, "next_one_move_wins_for_opponent": opp,
                       "scope": "Rule-checked within supplied options; not a forced multi-turn result."}
        look = evidence.get("a_lookahead", {})
        samples[move] = {"depth_plies": look.get("depth", 3), "opponent_reply": evidence.get("opp_best_reply"),
                        "followup": evidence.get("my_best_followup"),
                        "checked_opponent_replies": look.get("reply_nodes"),
                        "scope": "Selective sample, not exhaustive. No sampled danger does not prove safety."}
        heuristics[move] = {k: evidence.get(k) for k in ("creates_rush_four", "creates_open_three",
            "creates_fork", "score_before", "score_after_my_move", "score_delta", "score_after_followup")}
    encoding = "\nBoard:\n" + board_text(board)
    heuristic_summary = ""
    if row["local_simulation"]:
        encoding = "\n" + row["review_user"].split("Shared decision context:\n", 1)[1].split("\n\nObjective Threat Summary:", 1)[0]
        encoding += "\nRay anchor tags are heuristic attention cues, not proof of mandatory defense."
        heuristic_summary = row["review_user"].split("Objective Threat Summary:\n", 1)[1].split("\n\nPrioritized Focus Candidates:", 1)[0]
    user = ("15x15 freestyle Gomoku; five or more wins. Side to move: "
        + ("Black X" if board.now_playing == 1 else "White O")
        + encoding + "\nChronological moves: " + json.dumps(q["moves"])
        + "\nAllowed final choices: " + json.dumps(row["review_schema"]["properties"]["final_move"]["enum"])
        + "\nGoal: choose the strongest legal move for winning, with no prescribed tactical shape."
        + "\nInitial proposal (fallible prior, not proof): " + json.dumps(row["proposal"], ensure_ascii=False)
        + "\nEvidence level 1 - directly checked rule facts:\n" + json.dumps(direct, ensure_ascii=False)
        + "\nEvidence level 2 - bounded local search observations:\n" + json.dumps(samples, ensure_ascii=False)
        + "\nEvidence level 3 - local heuristic features and scores:\n" + json.dumps(heuristics, ensure_ascii=False)
        + "\nHeuristic position summary (labels are not mandatory-defense proofs):\n" + heuristic_summary
        + "\nHeuristic numbers are not probabilities or proof, and have no shared scale with Rapfi. "
        "A fork label, urgent-defense description, or no sampled danger cannot establish that defense is mandatory. "
        "Check whether a forcing counterattack is stronger. Do not claim a maximum unless it matches the table.")
    packet = row["tool_packet"]
    if packet:
        best = preferred(packet)
        user += ("\nExternal finite search, same original-player perspective (higher is better):\n"
            + json.dumps(packet, ensure_ascii=False)
            + f"\nHighest supplied Rapfi estimate: {best}. This is a finite-search recommendation, not a proof. "
            "When no direct rule fact contradicts it, treat the deeper engine estimate as the default over local heuristic impressions. "
            "To choose another move, supply a concrete counterline starting with this recommendation followed by an opponent reply "
            "(2..6 alternating legal plies). It will be checked and searched again before final acceptance. "
            "A cooperative continuation alone does not refute a move. If following the recommendation, counterline must be [].")
    user += "\nReturn JSON with final_move and concise rationale" + (", plus counterline." if packet else ".")
    return user


def prepare(out, source):
    if out.exists():
        raise RuntimeError("Use a new batch directory; never overwrite an experiment")
    out.mkdir(parents=True)
    for name in ["questions.json", "protocol.json"]:
        shutil.copy2(source / name, out / ("source_" + name))
    shutil.copytree(source / "a_snapshot", out / "a_snapshot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(source / "tools_snapshot", out / "tools_snapshot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "src/tools/conflict_server.py", out / "tools_snapshot/src/tools/conflict_server.py")
    shutil.copytree(source / "scores", out / "source_scores")
    shutil.copytree(source / "judge_calls", out / "judge_calls")
    qs = json.loads((source / "questions.json").read_text())["questions"]
    for q in qs:
        for config in ["a", "tool_only", "a_tool"]:
            path = source / "results" / config / (q["puzzle_id"] + ".json")
            row = json.loads(path.read_text())
            row["source_sha256"] = sha(path)
            if "review_user" in row:
                rec = json.loads((source / "calls" / (row["proposal_call_id"] + ".json")).read_text())
                row["system"] = rec["system"]
                row["proposal"] = json.loads(rec["response_content"])
            write_new(out / "inputs" / config / path.name, row)
    script = out / "runner_snapshot/evidence_revision.py"
    script.parent.mkdir()
    shutil.copy2(Path(__file__), script)
    old = json.loads((source / "protocol.json").read_text())
    manifest = {str(p.relative_to(out)): sha(p) for folder in ["inputs", "a_snapshot", "tools_snapshot", "runner_snapshot", "source_scores", "judge_calls"]
                for p in sorted((out / folder).rglob("*")) if p.is_file()}
    manifest.update({name: sha(out / name) for name in ["source_questions.json", "source_protocol.json"]})
    write_new(out / "source_manifest.json", manifest)
    protocol = {"created": now(), "model": MODEL, "arms": ARMS, "questions": 50,
        "temperature": 0, "thinking": "disabled", "max_tokens": 1600, "network_slots": 2,
        "source": str(source), "source_manifest_sha256": sha(out / "source_manifest.json"),
        "initial_evidence": "Exact original proposals and MCP packets reused; fresh final responses; inherited initial failures remain failures.",
        "sentence_control": "Remove score_delta from explicit attention list only, retaining all scores and other input bytes.",
        "new_policy": "Separate rule facts, samples, heuristics. Engine default; overrides require real MCP verification then one model review.",
        "unsupported_override": "Model must choose original recommendation if override unsupported, else record failure. Never replace model move.",
        "verification": {"nodes": 60000, "depth": 8, "opponent_reply_tolerance": 50, "max_extra_model_calls": 1,
                         "support": "Legal counterline AND better deeper-search alternative AND competitive opponent reply; finite support, not proof."},
        "advisor": old["advisor"], "engine_hashes": old["engine_hashes"], "referee": old["referee"],
        "scoring": "Reuse old per-action referee values; search new moves with same budget. Shared union pool; historical score preserved separately.",
        "generalization_limit": "Same development questions used to diagnose defects; no held-out generalization claim.",
        "freeze_before_requests": True}
    write_new(out / "protocol.json", protocol)
    print(json.dumps({"prepared": str(out), "scheduled": 400}), flush=True)


def check_frozen(out):
    p = json.loads((out / "protocol.json").read_text())
    assert sha(out / "source_manifest.json") == p["source_manifest_sha256"]
    for name, value in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == value, name
    for name, value in p["engine_hashes"].items():
        assert sha(Path(p["advisor"]["binary"]).parent / name) == value
    return p


async def verify_mcp(out, protocol, arguments, call_id):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    folder = out / "verification_calls" / call_id
    folder.mkdir(parents=True, exist_ok=False)
    cfg, a = protocol["verification"], protocol["advisor"]
    params = StdioServerParameters(command=sys.executable, cwd=str(out / "tools_snapshot"),
        args=["-m", "src.tools.conflict_server", "--backend", "rapfi", "--engine-binary", a["binary"],
              "--engine-config", a["config"], "--nodes", str(cfg["nodes"]), "--depth", str(cfg["depth"]),
              "--audit-dir", str(folder / "server_audit")], env={"PYTHONPATH": str(out / "tools_snapshot")})
    with (folder / "stderr.log").open("w") as err:
        async with stdio_client(params, errlog=err) as streams:
            async with ClientSession(*streams) as session:
                init = await session.initialize()
                result = await asyncio.wait_for(session.call_tool("verify_override", arguments), timeout=180)
                if result.isError:
                    raise RuntimeError("MCP verification failed; no local fallback")
                value = {"arguments": arguments, "result": json.loads(result.content[0].text),
                         "protocol_version": init.protocolVersion}
    write_new(folder / "response.json", value)
    return value["result"]


def run(out):
    protocol = check_frozen(out)
    sys.path.insert(0, str(out / "a_snapshot"))
    if "src.core.engine" in sys.modules:
        raise RuntimeError("Frozen A must load in a fresh process")
    transport = SharedTransport(out, max_tokens=1600)
    qs = json.loads((out / "source_questions.json").read_text())["questions"]
    def case(q, index):
        arms = list(ARMS)
        arms = arms[index % len(arms):] + arms[:index % len(arms)]
        for arm in arms:
            path = out / "results" / arm / (q["puzzle_id"] + ".json")
            if path.exists():
                continue
            config, variant = ARMS[arm]
            original = json.loads((out / "inputs" / config / path.name).read_text())
            row = {"puzzle_id": q["puzzle_id"], "arm": arm, "configuration": config, "variant": variant,
                   "status": "failed", "source_input_sha256": sha(out / "inputs" / config / path.name)}
            try:
                if "review_user" not in original:
                    row.update(error_type="InheritedProposalFailure", error=original.get("error", "No valid original proposal"))
                    write_new(path, row)
                    continue
                user, schema = original["review_user"], deepcopy(original["review_schema"])
                if variant == "sentence":
                    user = sentence_only(user)
                elif variant == "new":
                    user = layered_prompt(original, q)
                    if original["tool_packet"]:
                        schema["properties"]["counterline"] = {"type": "array", "items": {"type": "string"}, "maxItems": 6}
                        schema["required"].append("counterline")
                cid = q["puzzle_id"] + "_" + arm + "_review"
                row.update(review_user=user, review_schema=schema, review_call_id=cid)
                rec = transport.request(original["system"], user, schema, cid)
                parsed = rec["parsed"]
                move = parsed.get("final_move")
                if move not in schema["properties"]["final_move"]["enum"]:
                    raise ValueError("Final move outside original permitted choices")
                if variant == "new" and original["tool_packet"]:
                    baseline = preferred(original["tool_packet"])
                    if not isinstance(parsed.get("counterline"), list):
                        raise ValueError("Missing counterline array")
                    if move != baseline:
                        arguments = dict(moves=q["moves"], recommended=baseline, alternative=move,
                            counterline=parsed["counterline"], options=q["allowed_options"])
                        row.update(provisional_move=move, provisional_response=parsed, verification_call_id=cid)
                        verification = asyncio.run(verify_mcp(out, protocol, arguments, cid))
                        row["verification"] = verification
                        permitted = [baseline, move] if verification["override_supported"] else [baseline]
                        final_schema = deepcopy(original["review_schema"])
                        final_schema["properties"]["final_move"]["enum"] = permitted
                        final_user = user + "\nYour provisional response:\n" + json.dumps(parsed, ensure_ascii=False)
                        final_user += "\nActual MCP verification:\n" + json.dumps(verification, ensure_ascii=False)
                        final_user += ("\nMake the final choice using this check. An unsupported override cannot be accepted. "
                            "The server supplies bounded search support, not proof. Return final_move and rationale only.")
                        final_id = cid + "_verified"
                        row.update(final_call_id=final_id, final_user=final_user, final_schema=final_schema)
                        rec = transport.request(original["system"], final_user, final_schema, final_id)
                        parsed, move = rec["parsed"], rec["parsed"].get("final_move")
                        if move not in permitted:
                            raise ValueError("Model declined permitted verified choices; no automatic replacement")
                    elif parsed["counterline"]:
                        raise ValueError("Counterline must be empty when accepting recommendation")
                row.update(status="complete", final_move=move, rationale=parsed.get("rationale", ""))
            except Exception as exc:
                row.update(error_type=type(exc).__name__, error=str(exc)[:140])
            write_new(path, row)
        print(json.dumps({"position_finished": q["puzzle_id"]}), flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(case, q, i) for i, q in enumerate(qs)]
        for done, future in enumerate(as_completed(futures), 1):
            future.result()
            (out / "progress.json").write_text(json.dumps({"positions": done, "total": 50, "updated": now()}))
    rows = [json.loads(p.read_text()) for p in (out / "results").glob("*/*.json")]
    write_new(out / "run_summary.json", {a: dict(Counter(r["status"] for r in rows if r["arm"] == a)) for a in ARMS})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["prepare", "run"])
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--source", type=Path, default=ROOT / "reports/gomocup_hard50_eight_20261213_v3")
    args = p.parse_args()
    if args.mode == "prepare":
        prepare(args.out.resolve(), args.source.resolve())
    else:
        run(args.out.resolve())
