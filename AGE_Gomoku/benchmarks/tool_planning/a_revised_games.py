"""Thirty games of revised A only, preserving the old full-game runner."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from benchmarks.tool_planning.compare_a_mcp import ROOT, now, sha, write_new


def prepare(out, source):
    if out.exists():
        raise RuntimeError("New output directory required")
    out.mkdir(parents=True)
    old = json.loads((source / "protocol.json").read_text())
    for name in ["a_snapshot", "tools_snapshot"]:
        shutil.copytree(source / name, out / name, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "src/tools/evidence_policy.py", out / "tools_snapshot/src/tools/evidence_policy.py")
    shutil.copy2(source / "schedule.json", out / "schedule.json")
    runner = out / "runner_snapshot"
    runner.mkdir()
    for name in ["eight_games.py", "hard50_run.py", "compare_a_mcp.py"]:
        shutil.copy2(source / "runner_snapshot" / name, runner / name)
    shutil.copy2(Path(__file__), runner / "a_revised_games.py")
    shutil.copy2(Path(__file__).with_name("a_revised_games_audit.py"), runner / "a_revised_games_audit.py")
    write_new(out / "source_protocol.json", old)
    original = {}
    for s in json.loads((source / "schedule.json").read_text()):
        folder = source / "games" / (s["scenario_id"] + "_a")
        original[s["scenario_id"]] = {
            "game": json.loads((folder / "game.json").read_text()) if (folder / "game.json").exists() else None,
            "errors": [json.loads(p.read_text()) for p in (folder / "errors").glob("*.json")]}
    write_new(out / "old_a_results.json", original)
    manifest = {str(p.relative_to(out)): sha(p) for folder in ["a_snapshot", "tools_snapshot", "runner_snapshot"]
                for p in sorted((out / folder).rglob("*")) if p.is_file()}
    write_new(out / "source_manifest.json", manifest)
    protocol = deepcopy(old)
    protocol.update(created=now(), scope="30 fresh full games, revised A only, old openings/opponent unchanged",
                    arms={"a": {"a": True, "tool": False, "skill": False, "memory": False}},
                    total_games=30, games_per_arm=30, source_game_batch=str(source),
                    evidence_policy="Frozen advisory-v2 layered prompt; local evidence only, no external advisor",
                    max_tokens=2400, model_worker_limit=4, network_connection_slots=4,
                    proposal_sharing="Fresh requests/cache local to this batch only; no old model responses reused",
                    memory_update=False, training=False)
    protocol.pop("execution_amendments", None)
    protocol["input_hashes"] = {name: sha(out / name) for name in
                               ["schedule.json", "source_manifest.json", "old_a_results.json", "source_protocol.json"]}
    write_new(out / "protocol.json", protocol)
    print(json.dumps({"prepared":30,"source":str(source)}),flush=True)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def game(out, scenario):
    from benchmarks.tool_planning import hard50_run
    base = load_module("frozen_full_game_runner", out / "runner_snapshot/eight_games.py")
    policy = load_module("frozen_revised_A_policy", out / "tools_snapshot/src/tools/evidence_policy.py")
    old_review = hard50_run.build_review
    def revised_review(q, a_on, proposal, packet):
        assert a_on and packet is None
        old_user, schema, pool, local = old_review(q, a_on, proposal, packet)
        row = dict(review_user=old_user, review_schema=schema, local_simulation=local,
                   proposal=proposal, tool_packet=None)
        return policy.layered_prompt(row, q), schema, pool, local
    hard50_run.build_review = revised_review
    base.game(out, "a", scenario)


def run(out):
    schedule = json.loads((out / "schedule.json").read_text())
    def launch(s):
        sid=s["scenario_id"]
        folder=out/"games"/(sid+"_a")
        if (folder/"game.json").exists() or list((folder/"errors").glob("*.json")):
            return sid
        log=out/"worker_logs"/(sid+".log")
        log.parent.mkdir(exist_ok=True)
        with log.open("a") as f:
            proc=subprocess.run([sys.executable,"-u",str(out/"runner_snapshot/a_revised_games.py"),
                                 "game","--out",str(out),"--scenario",sid],
                                cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,
                                env={**__import__("os").environ,"PYTHONPATH":str(ROOT)})
        if proc.returncode and not list((folder/"errors").glob("*.json")):
            write_new(folder/"errors"/"worker_failure.json",{"error_type":"WorkerFailure","exit_code":proc.returncode})
        return sid
    with ThreadPoolExecutor(max_workers=4) as pool:
        for n,future in enumerate(as_completed([pool.submit(launch,s) for s in schedule]),1):
            print(json.dumps({"attempted":n,"of":30,"scenario":future.result()}),flush=True)
    write_new(out/"finished.json",{"attempted":30,"finished":now()})


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["prepare","run","game"])
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--source",type=Path,default=ROOT/"reports/gomocup_eight_30games_20261213_v6")
    p.add_argument("--scenario")
    a=p.parse_args()
    if a.mode=="prepare":prepare(a.out.resolve(),a.source.resolve())
    elif a.mode=="run":run(a.out.resolve())
    else:game(a.out.resolve(),a.scenario)
