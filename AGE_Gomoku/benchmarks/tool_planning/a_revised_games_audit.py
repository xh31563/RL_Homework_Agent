"""Independent exact-policy, move, opponent and result checks for revised A games."""
import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
from benchmarks.tool_planning.compare_a_mcp import sha, digest, MODEL, write_new
from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.tool_planning.audit_fixed_live import course_options


def audit(out):
    protocol=json.loads((out/"protocol.json").read_text())
    assert (out/"finished.json").exists()
    for amendment in protocol.get("execution_amendments", []):
        before=out/amendment["old_protocol_file"]
        assert sha(before)==amendment["old_protocol_sha256"]
        original=json.loads(before.read_text())
        restored={k:v for k,v in protocol.items() if k!="execution_amendments"}
        assert set(amendment["changed_fields"])=={"model_worker_limit","network_connection_slots"}
        for field, change in amendment["changed_fields"].items():
            assert restored[field]==change["after"]==8 and original[field]==change["before"]==4
            restored[field]=change["before"]
        assert restored==original
    for name,value in protocol["input_hashes"].items():assert sha(out/name)==value,name
    for name,value in json.loads((out/"source_manifest.json").read_text()).items():assert sha(out/name)==value,name
    prior=json.loads((out/"source_protocol.json").read_text())
    assert protocol["opponent"]==prior["opponent"] and protocol["advisor"]==prior["advisor"]
    assert protocol["max_tokens"]==prior["max_tokens"]==2400
    for name,value in protocol["engine_hashes"].items():
        assert sha(Path(protocol["advisor"]["binary"]).parent/name)==value
    schedule=json.loads((out/"schedule.json").read_text())
    assert len(schedule)==protocol["total_games"]
    calls={p.stem:json.loads(p.read_text()) for p in (out/"calls").glob("*.json")}
    for c in calls.values():
        if c.get("failed"):continue
        assert c["request"]["model"]==c["reported_model"]==MODEL
        assert c["request_sha256"]==digest(c["request"])
        assert c["request"]["max_tokens"]==2400
        assert c["request"]["temperature"]==0 and c["request"]["thinking"]=={"type":"disabled"}
    # Runtime reconstruction uses the frozen A dependency path.
    import sys
    sys.path.insert(0,str(out/"a_snapshot"))
    from benchmarks.tool_planning.hard50_run import build_review
    spec=importlib.util.spec_from_file_location("audited_policy",out/"tools_snapshot/src/tools/evidence_policy.py")
    policy=importlib.util.module_from_spec(spec);spec.loader.exec_module(policy)
    groups=Counter();games=[];opponent_search=local_fact=agent_turns=0
    for scenario in schedule:
        sid=scenario["scenario_id"];folder=out/"games"/(sid+"_a");history=list(scenario["opening"]["moves"])
        for path in sorted((folder/"turns").glob("*.json")):
            t=json.loads(path.read_text())
            assert t["prefix"]==history and t["allowed_options"]==course_options(history)
            assert t["move"] in t["allowed_options"]
            assert t["side"]==(1 if len(history)%2==0 else -1)
            if t["actor"]=="agent":
                agent_turns+=1;assert t["side"]==scenario["agent_side"]
                assert not t["skill_ids"] and not t["memory_hits"] and t["mcp_record"] is None
                initial=calls[t["proposal_call"]];proposal=json.loads(initial["response_content"])
                old,schema,pool,local=build_review({"moves":history,"allowed_options":t["allowed_options"]},True,proposal,None)
                expected=policy.layered_prompt(dict(review_user=old,review_schema=schema,local_simulation=local,proposal=proposal,tool_packet=None),
                                              {"moves":history,"allowed_options":t["allowed_options"]})
                final=calls[t["final_call"]]
                if t["format_correction_source_calls"] and t["final_call"].endswith("_final_correction"):
                    base=calls[t["format_correction_source_calls"][-1]]
                    assert base["user"]==expected
                    assert final["user"].startswith(expected+"\nYour previous response violated final_move choices:")
                else:assert final["user"]==expected
                assert final["schema"]==schema and local==t["local_simulation"] and pool==t["review_candidates"]
                assert json.loads(final["response_content"])["final_move"].strip().upper()==t["move"]
            else:
                ref=t["reference"]
                if ref.get("status")=="immediate_win_verified_locally":
                    _,winner=replay(history+[t["move"]]);assert winner==t["side"];local_fact+=1
                elif ref.get("status")=="immediate_threat_response_verified_locally":
                    assert t["move"] in ref["all_opponent_win_points"];local_fact+=1
                else:
                    eligible=[l for l in ref["lines"] if l.get("bestline") and l["bestline"][0] in t["allowed_options"]]
                    best=max(eligible,key=lambda l:l["eval"])
                    assert best["bestline"][0]==t["move"] and best["depth"]>0 and best["totalnodes"]>0
                    assert "INFO MAX_DEPTH 1\n" in ref["request"]
                    replay(history+best["bestline"]);opponent_search+=1
            history.append(t["move"])
        errors=[json.loads(p.read_text()) for p in (folder/"errors").glob("*.json")]
        if (folder/"game.json").exists():
            g=json.loads((folder/"game.json").read_text());_,winner=replay(history)
            assert history==g["moves"] and winner==g["winner"]
            assert winner or len(history)==225
            outcome="win" if winner==scenario["agent_side"] else "loss" if winner else "draw"
            assert outcome==g["outcome"];groups[outcome]+=1
        else:
            assert errors;outcome="incomplete";groups[outcome]+=1
        games.append({"scenario":sid,"outcome":outcome,"plies":len(history),"errors":errors})
    old=json.loads((out/"old_a_results.json").read_text())
    pairs=Counter()
    for g in games:
        before=old[g["scenario"]]["game"]
        if before and g["outcome"]!="incomplete":
            points={"win":1,"draw":.5,"loss":0}
            delta=points[g["outcome"]]-points[before["outcome"]]
            pairs["better" if delta>0 else "worse" if delta<0 else "same"]+=1
    inherited={name.rsplit("/",1)[-1][:-5] for name in json.loads((out/"source_manifest.json").read_text())
               if name.startswith("calls/") and name.endswith(".json")}
    fresh={k:v for k,v in calls.items() if k not in inherited}
    result={"model":MODEL,"scheduled":len(schedule),"groups":dict(groups),"games":games,
            "paired_both_terminal":dict(pairs),"agent_turns":agent_turns,"opponent_searches":opponent_search,"opponent_local_facts":local_fact,
            "requests":{"files":len(calls),"inherited_files":len(inherited),"fresh_files":len(fresh),
                        "successes":sum(not c.get("failed") for c in fresh.values()),
                        "prompt_tokens":sum(c.get("usage",{}).get("prompt_tokens",0) for c in fresh.values()),
                        "completion_tokens":sum(c.get("usage",{}).get("completion_tokens",0) for c in fresh.values()),
                        "http_attempts":len(list((out/"events").glob("*.json")))},
            "audit":{"frozen_assets":True,"all_terminal_replayed":True,"exact_revised_prompt":True,"no_external_advisor":True,"same_opponent":True}}
    if (out/"audited_results.json").exists():assert result==json.loads((out/"audited_results.json").read_text())
    else:write_new(out/"audited_results.json",result)
    print(json.dumps(result,ensure_ascii=False))
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--out",required=True,type=Path);a=p.parse_args();audit(a.out.resolve())
