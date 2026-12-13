"""Same-50 validation of advisory V2; strict V1 is preserved unmodified."""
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
from benchmarks.tool_planning.evidence_revision import prepare as prepare_v1, check_frozen


ARMS = {
    "a_old": ("a", "old"), "a_new": ("a", "new"),
    "tool_old": ("tool_only", "old"), "tool_new": ("tool_only", "new"),
    "a_tool_old": ("a_tool", "old"), "a_tool_new": ("a_tool", "new"),
}


def prepare(out, source):
    prepare_v1(out, source)
    for name in ["evidence_policy.py", "soft_conflict_server.py"]:
        shutil.copy2(ROOT / "src/tools" / name, out / "tools_snapshot/src/tools" / name)
    shutil.copy2(Path(__file__), out / "runner_snapshot/evidence_revision_v2.py")
    shutil.copy2(Path(__file__).with_name("evidence_revision_v2_audit.py"), out / "runner_snapshot/evidence_revision_v2_audit.py")
    p = json.loads((out / "protocol.json").read_text())
    p.update(arms=ARMS, version="advisory_v2", scheduled=300,
             new_policy="Layered evidence, optional counterline, any disagreement gets real MCP deeper comparison and one unconstrained legal final review.",
             unsupported_override="No evidence-based veto, no automatic move replacement. Original schema enum is preserved.",
             verification={**p["verification"], "support": "advisory comparison; line validity and move quality are separate."})
    manifest = {str(f.relative_to(out)): sha(f) for folder in ["inputs", "a_snapshot", "tools_snapshot", "runner_snapshot", "source_scores", "judge_calls"]
                for f in sorted((out / folder).rglob("*")) if f.is_file()}
    manifest.update({name: sha(out / name) for name in ["source_questions.json", "source_protocol.json"]})
    (out / "source_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n")
    p["source_manifest_sha256"] = sha(out / "source_manifest.json")
    (out / "protocol.json").write_text(json.dumps(p, ensure_ascii=False, indent=2)+"\n")
    print(json.dumps({"prepared_advisory_v2": str(out), "scheduled": 300}), flush=True)


async def verify_mcp(out, protocol, arguments, call_id):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    folder = out / "verification_calls" / call_id
    folder.mkdir(parents=True, exist_ok=False)
    cfg, a = protocol["verification"], protocol["advisor"]
    params = StdioServerParameters(command=sys.executable, cwd=str(out / "tools_snapshot"),
        args=["-m", "src.tools.soft_conflict_server", "--backend", "rapfi", "--engine-binary", a["binary"],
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
    # Load runtime policy from the frozen tools copy without changing frozen A.
    import importlib.util
    spec = importlib.util.spec_from_file_location("frozen_evidence_policy", out / "tools_snapshot/src/tools/evidence_policy.py")
    policy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(policy)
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
                if variant == "new":
                    user = policy.layered_prompt(original, q)
                    schema = policy.review_schema(schema, bool(original["tool_packet"]))
                cid = q["puzzle_id"] + "_" + arm + "_review"
                row.update(review_user=user, review_schema=schema, review_call_id=cid)
                rec = transport.request(original["system"], user, schema, cid)
                parsed = rec["parsed"]
                move = parsed.get("final_move")
                if move not in schema["properties"]["final_move"]["enum"]:
                    raise ValueError("Final move outside original permitted choices")
                if variant == "new" and original["tool_packet"]:
                    baseline = policy.preferred(original["tool_packet"])
                    arguments = policy.conflict_arguments(q["moves"], q["allowed_options"], baseline, parsed)
                    if arguments is not None:
                        row.update(provisional_move=move, provisional_response=parsed, verification_call_id=cid)
                        verification = asyncio.run(verify_mcp(out, protocol, arguments, cid))
                        row["verification"] = verification
                        final_schema = deepcopy(original["review_schema"])
                        final_user = policy.followup_prompt(user, parsed, verification)
                        final_id = cid + "_verified"
                        row.update(final_call_id=final_id, final_user=final_user, final_schema=final_schema)
                        rec = transport.request(original["system"], final_user, final_schema, final_id)
                        parsed, move = rec["parsed"], rec["parsed"].get("final_move")
                        if move not in final_schema["properties"]["final_move"]["enum"]:
                            raise ValueError("Model final move outside original legal choices; no automatic replacement")
                    else:
                        row["counterline_ignored"] = bool(parsed.get("counterline"))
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
