"""Remaining three arms of revised-A four-group full-game ablation.

Reuses the audited30 revised-A scenarios as a named external baseline. Runs
90 fresh games; no outcome-dependent repeats or silent model move replacement.
"""
import argparse
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from benchmarks.tool_planning.compare_a_mcp import ROOT, now, sha, write_new

ARMS = ("a_tool", "a_skill", "a_memory")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def prepare(out, source):
    if out.exists():
        raise RuntimeError("Use an independent output directory")
    out.mkdir(parents=True)
    for folder in ("a_snapshot", "tools_snapshot", "skill_frozen"):
        shutil.copytree(source / folder, out / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("local_frozen.json", "whole_frozen.json", "empty_cases.json", "schedule.json"):
        shutil.copy2(source/name, out/name)
    for name in ("game_evidence_policy.py", "soft_conflict_server.py", "conflict_server.py"):
        shutil.copy2(ROOT/"src/tools"/name, out/"tools_snapshot/src/tools"/name)
    for name in ("eight_games.py", "hard50_run.py", "compare_a_mcp.py"):
        dest = out/"runner_snapshot"/name
        dest.parent.mkdir(exist_ok=True)
        shutil.copy2(source/"runner_snapshot"/name, dest)
    for name in ("a_four_revised_games.py", "a_four_revised_games_audit.py", "evidence_revision_v2.py"):
        shutil.copy2(Path(__file__).with_name(name), out/"runner_snapshot"/name)
    baseline_path = ROOT.parent/"docs/a-revised-30games-results-20261213.json"
    shutil.copy2(baseline_path, out/"a_baseline_results.json")
    write_new(out/"source_protocol.json", json.loads((source/"protocol.json").read_text()))
    old = json.loads((source/"protocol.json").read_text())
    manifest={str(p.relative_to(out)):sha(p) for folder in ("a_snapshot","tools_snapshot","skill_frozen","runner_snapshot")
              for p in sorted((out/folder).rglob("*")) if p.is_file()}
    write_new(out/"source_manifest.json",manifest)
    protocol=deepcopy(old)
    protocol.pop("execution_amendments",None)
    protocol.update(created=now(),total_games=90,games_per_arm=30,arms=list(ARMS),
        scope="90 fresh companion games; revised A already completed30 and referenced separately; total120 scenarios",
        source_game_batch=str(source),model_worker_limit=4,network_connection_slots=2,max_tokens=2400,
        A_baseline="a_baseline_results.json",
        revisions="Same layered A presentation; terminal-aware ranking for full-game tool outcomes; optional counterline; deeper MCP comparison on disagreement; original legal schema unchanged",
        skill_memory="Exact frozen old cards and training memories, final-review-only, no candidate checker, no updates",
        retry_policy="No automatic game reruns; record all failures. Existing transport retries unchanged.",
        verification={"nodes":60000,"depth":8,"mode":"advisory","max_extra_model_calls":1},
        host="local Mac; child processes are not a remote service")
    protocol["input_hashes"]={name:sha(out/name) for name in
        ("schedule.json","source_manifest.json","local_frozen.json","whole_frozen.json","empty_cases.json","source_protocol.json","a_baseline_results.json")}
    write_new(out/"protocol.json",protocol)
    print(json.dumps({"prepared":90,"arms":ARMS,"model":protocol["model"]}),flush=True)


def install_modules(out):
    # Same source as previous games, frozen before model requests.
    for name,filename in [
        ("benchmarks.tool_planning.compare_a_mcp","compare_a_mcp.py"),
        ("benchmarks.tool_planning.hard50_run","hard50_run.py")]:
        load(name,out/"runner_snapshot"/filename)
    return load("frozen_four_base",out/"runner_snapshot/eight_games.py")


def hints(out,path):
    sys.path.insert(0,str(out/"tools_snapshot"))
    base=load("frozen_hints_base",out/"runner_snapshot/eight_games.py")
    base.hint_worker(out,path)


def game(out,arm,scenario):
    base=install_modules(out)
    hard=sys.modules["benchmarks.tool_planning.hard50_run"]
    transport_mod=sys.modules["benchmarks.tool_planning.compare_a_mcp"]
    policy=load("four_game_policy",out/"tools_snapshot/src/tools/game_evidence_policy.py")
    verify_mod=load("frozen_verification_client",out/"runner_snapshot/evidence_revision_v2.py")
    protocol=json.loads((out/"protocol.json").read_text())
    ctx={}
    old_review=hard.build_review

    def revised_review(q,a_on,proposal,packet):
        assert a_on
        old,schema,pool,local=old_review(q,a_on,proposal,packet)
        row=dict(review_user=old,review_schema=schema,local_simulation=local,proposal=proposal,tool_packet=packet)
        ctx.clear();ctx.update(q=q,packet=packet,schema=schema)
        return policy.layered_prompt(row,q),schema,pool,local
    hard.build_review=revised_review

    # Plugin retrieval must import the isolated frozen plugin runtime rather
    # than whichever src package the original-A worker has loaded.
    def get_hint(out,history,options):
        request_path=out/"hints_input"/(str(os.getpid())+"_"+str(time.time_ns())+".json")
        write_new(request_path,dict(moves=history,options=options))
        result=subprocess.run([sys.executable,str(out/"runner_snapshot/a_four_revised_games.py"),"hint",
            "--out",str(out),"--input",str(request_path)],cwd=ROOT,capture_output=True,text=True,
            env={**os.environ,"PYTHONPATH":str(ROOT)})
        if result.returncode:
            raise RuntimeError("Frozen plugin retrieval failed")
        value=json.loads(result.stdout)
        write_new(request_path.with_name(request_path.stem+"_result.json"),value)
        return value
    base.get_hint=get_hint
    OriginalTransport=transport_mod.SharedTransport

    class Transport(OriginalTransport):
        def request(self,system,user,schema,request_id):
            # Initial proposals, no-tool decisions, and explicit format repair
            # use the established game path unchanged.
            packet=ctx.get("packet")
            if arm!="a_tool" or not packet or not request_id.endswith("_final"):
                return super().request(system,user,schema,request_id)
            augmented=policy.review_schema(schema,True)
            record=super().request(system,user,augmented,request_id)
            parsed=record["parsed"]
            selected=parsed.get("final_move")
            info={"initial_call_id":request_id,"initial_schema":augmented,"final_schema":schema,
                  "recommendation":policy.preferred(packet),"position":ctx["q"]["moves"]}
            if selected not in schema["properties"]["final_move"]["enum"]:
                info["invalid_initial_final"]=True
                write_new(out/"decisions"/(request_id+".json"),info)
                return record
            args=policy.conflict_arguments(ctx["q"]["moves"],ctx["q"]["allowed_options"],info["recommendation"],parsed)
            if args is None:
                info.update(final_call_id=request_id,counterline_ignored=bool(parsed.get("counterline")))
            else:
                check=asyncio.run(verify_mod.verify_mcp(out,protocol,args,request_id))
                final_user=policy.followup_prompt(user,parsed,check)
                final_id=request_id+"_verified"
                record=super().request(system,final_user,schema,final_id)
                info.update(verification=check,verification_call_id=request_id,final_call_id=final_id,
                            provisional_move=selected)
            write_new(out/"decisions"/(request_id+".json"),info)
            return record

    transport_mod.SharedTransport=Transport
    base.game(out,arm,scenario)


def run(out):
    p=json.loads((out/"protocol.json").read_text())
    schedule=json.loads((out/"schedule.json").read_text())
    tasks=[]
    for i,s in enumerate(schedule):
        for arm in ARMS[i%3:]+ARMS[:i%3]:
            folder=out/"games"/(s["scenario_id"]+"_"+arm)
            if not (folder/"game.json").exists() and not list((folder/"errors").glob("*.json")):
                tasks.append((s["scenario_id"],arm))
    def launch(task):
        sid,arm=task
        logfile=out/"worker_logs"/(sid+"_"+arm+".log");logfile.parent.mkdir(exist_ok=True)
        with logfile.open("a") as f:
            proc=subprocess.run([sys.executable,"-u",str(out/"runner_snapshot/a_four_revised_games.py"),"game",
                                 "--out",str(out),"--arm",arm,"--scenario",sid],
                                 cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,env={**os.environ,"PYTHONPATH":str(ROOT)})
        folder=out/"games"/(sid+"_"+arm)
        if not (folder/"game.json").exists() and not list((folder/"errors").glob("*.json")):
            write_new(folder/"errors"/"worker_failure.json",{"error_type":"WorkerFailure","exit_code":proc.returncode})
        return {"scenario":sid,"arm":arm,"exit_code":proc.returncode}
    with ThreadPoolExecutor(max_workers=p["model_worker_limit"]) as pool:
        for n,f in enumerate(as_completed([pool.submit(launch,t) for t in tasks]),1):
            result=f.result()
            (out/"progress.json").write_text(json.dumps({"attempted":n,"total":len(tasks),"updated":now(),**result}))
            print(json.dumps({"attempted":n,"total":len(tasks),**result}),flush=True)
    write_new(out/"finished.json",{"attempted":len(tasks),"finished":now()})


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["prepare","run","game","hint"])
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--source",type=Path,default=ROOT/"reports/gomocup_eight_30games_20261213_v6")
    p.add_argument("--arm",choices=ARMS);p.add_argument("--scenario");p.add_argument("--input",type=Path)
    a=p.parse_args();out=a.out.resolve()
    if a.mode=="prepare":prepare(out,a.source.resolve())
    elif a.mode=="run":run(out)
    elif a.mode=="hint":hints(out,a.input)
    else:game(out,a.arm,a.scenario)
