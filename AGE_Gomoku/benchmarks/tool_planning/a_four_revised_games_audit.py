"""Independent completed-run audit of three new arms and the named A baseline."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from benchmarks.tool_planning.compare_a_mcp import sha,digest,MODEL,write_new
from benchmarks.tool_planning.audit_a_mcp import replay
from benchmarks.tool_planning.audit_fixed_live import course_options


def audit(out):
    from benchmarks.tool_planning.a_four_revised_games import load,ARMS
    p=json.loads((out/"protocol.json").read_text())
    assert (out/"finished.json").exists()
    for amendment in p.get("execution_amendments", []):
        prior_path=out/amendment["old_protocol_file"]
        assert sha(prior_path)==amendment["old_protocol_sha256"]
        restored={k:v for k,v in p.items() if k!="execution_amendments"}
        assert amendment["changed_fields"]=={"network_connection_slots":{"before":2,"after":4}}
        assert restored["network_connection_slots"]==4
        restored["network_connection_slots"]=2
        assert restored==json.loads(prior_path.read_text())
    for name,value in p["input_hashes"].items():assert sha(out/name)==value,name
    for name,value in json.loads((out/"source_manifest.json").read_text()).items():assert sha(out/name)==value,name
    for name,value in p["engine_hashes"].items():assert sha(Path(p["advisor"]["binary"]).parent/name)==value
    before=json.loads((out/"source_protocol.json").read_text())
    assert p["opponent"]==before["opponent"] and p["advisor"]==before["advisor"]
    schedule=json.loads((out/"schedule.json").read_text());assert len(schedule)==30
    baseline=json.loads((out/"a_baseline_results.json").read_text())
    assert baseline["unique_scenarios"]==30 and baseline["final"]=={"win":9,"loss":18,"incomplete":3}
    sys.path.insert(0,str(out/"a_snapshot"))
    from benchmarks.tool_planning.hard50_run import build_review
    policy=load("audit_full_game_policy",out/"tools_snapshot/src/tools/game_evidence_policy.py")
    calls={f.stem:json.loads(f.read_text()) for f in (out/"calls").glob("*.json")}
    for c in calls.values():
        if c.get("failed"):continue
        assert c["reported_model"]==c["request"]["model"]==MODEL
        assert c["request_sha256"]==digest(c["request"])
        assert c["request"]["max_tokens"]==2400 and c["request"]["temperature"]==0
        assert c["request"]["thinking"]=={"type":"disabled"}
    hints_by_position={}
    for f in (out/"hints_input").glob("*_result.json"):
        request=json.loads(f.with_name(f.name.replace("_result.json",".json")).read_text())
        hints_by_position.setdefault(digest(request),[]).append(json.loads(f.read_text()))
    games=[];groups={};used_mcp=set();seen_final=set();opponent_search=local_fact=0
    for arm in ARMS:
        counts=Counter();turncounts=Counter()
        for s in schedule:
            folder=out/"games"/(s["scenario_id"]+"_"+arm)
            history=list(s["opening"]["moves"])
            for f in sorted((folder/"turns").glob("*.json")):
                t=json.loads(f.read_text())
                assert t["prefix"]==history and t["allowed_options"]==course_options(history)
                assert t["move"] in t["allowed_options"]
                assert t["side"]==(1 if len(history)%2==0 else -1)
                if t["actor"]=="agent":
                    turncounts["agent_turns"]+=1
                    assert t["side"]==s["agent_side"]
                    initial=calls[t["proposal_call"]];proposal=json.loads(initial["response_content"])
                    packet=None
                    if arm=="a_tool":
                        mid=t["mcp_record"]["mcp_id"];used_mcp.add(mid)
                        response=json.loads((out/"mcp_calls"/mid/"response.json").read_text())
                        assert response["arguments"]=={"moves":history,"candidates":proposal["candidates"],"options":t["allowed_options"]}
                        packet=response["result"]
                    else:assert t["mcp_record"] is None
                    q={"moves":history,"allowed_options":t["allowed_options"]}
                    old,schema,pool,local=build_review(q,True,proposal,packet)
                    expected=policy.layered_prompt(dict(review_user=old,review_schema=schema,local_simulation=local,proposal=proposal,tool_packet=packet),q)
                    assert pool==t["review_candidates"] and local==t["local_simulation"]
                    if arm!="a_tool":
                        suffix="\nRetrieved tactical Skill cards (guidance, not a forced move):\n" if arm=="a_skill" else "\nFrozen cross-game Memory (historical evidence, not a current proof):\n"
                        final=calls[t["final_call"]]
                        base_final=final
                        if t["final_call"].endswith("_final_correction"):
                            base_final=calls[t["format_correction_source_calls"][-1]]
                        assert base_final["user"].startswith(expected+suffix)
                        fields=hints_by_position.get(digest({"moves":history,"options":t["allowed_options"]}),[])
                        assert fields,"No matching frozen plugin retrieval"
                        key="skill" if arm=="a_skill" else "memory"
                        assert any(base_final["user"]==expected+suffix+h[key]["prompt_text"] for h in fields)
                        if arm=="a_skill":assert t["skill_ids"] and not t["memory_hits"]
                        else:assert not t["skill_ids"]
                        turncounts["plugin_injections"]+=bool(t["skill_ids"] or t["memory_hits"])
                        assert final["schema"]==schema
                    else:
                        assert not t["skill_ids"] and not t["memory_hits"]
                        ident=s["scenario_id"]+"_"+arm+"_p"+str(t["ply"])+"_final"
                        first=calls[ident]
                        assert first["user"]==expected
                        assert first["schema"]==policy.review_schema(schema,True)
                        dpath=out/"decisions"/(ident+".json")
                        if dpath.exists():
                            info=json.loads(dpath.read_text())
                            assert info["recommendation"]==policy.preferred(packet)
                            if "verification" in info:
                                turncounts["conflict_checks"]+=1
                                v=json.loads((out/"verification_calls"/ident/"response.json").read_text())
                                assert v["result"]==info["verification"]
                                last=calls[info["final_call_id"]]
                                assert last["user"]==policy.followup_prompt(expected,json.loads(first["response_content"]),v["result"])
                                assert last["schema"]==schema
                        final=calls[t["final_call"]]
                    assert t["final_call"] not in seen_final;seen_final.add(t["final_call"])
                    assert json.loads(final["response_content"])["final_move"].strip().upper()==t["move"]
                    assert t["move"] in final["schema"]["properties"]["final_move"]["enum"]
                else:
                    ref=t["reference"]
                    if ref.get("status")=="immediate_win_verified_locally":
                        _,winner=replay(history+[t["move"]]);assert winner==t["side"];local_fact+=1
                    elif ref.get("status")=="immediate_threat_response_verified_locally":
                        assert t["move"] in ref["all_opponent_win_points"];local_fact+=1
                    else:
                        eligible=[x for x in ref["lines"] if x.get("bestline") and x["bestline"][0] in t["allowed_options"]]
                        best=max(eligible,key=lambda x:x["eval"])
                        assert best["bestline"][0]==t["move"] and best["totalnodes"]>0 and best["depth"]>0
                        assert "INFO MAX_DEPTH 1\n" in ref["request"];replay(history+best["bestline"]);opponent_search+=1
                history.append(t["move"])
            errors=[json.loads(f.read_text()) for f in (folder/"errors").glob("*.json")]
            if (folder/"game.json").exists():
                g=json.loads((folder/"game.json").read_text());_,winner=replay(history)
                assert history==g["moves"] and winner==g["winner"] and (winner or len(history)==225)
                outcome="win" if winner==s["agent_side"] else "loss" if winner else "draw"
                assert outcome==g["outcome"]
            else:assert errors;outcome="incomplete"
            counts[outcome]+=1
            games.append({"scenario":s["scenario_id"],"arm":arm,"outcome":outcome,"plies":len(history),"errors":errors})
        groups[arm]={**dict(counts),**dict(turncounts),"scheduled":30}
    for mid in used_mcp:
        path=out/"mcp_calls"/mid/"response.json";r=json.loads(path.read_text())
        a=json.loads(next((path.parent/"server_audit").glob("advice-*.json")).read_text())
        assert a["arguments"]==r["arguments"] and a["result"]==r["result"]
        for m,f in a["full_result"]["candidates"].items():
            search=f["external_search"];replay(r["arguments"]["moves"]+search["principal_variation"])
            if search["status"]=="searched":
                line=a["engine_records"][m]["lines"][0];assert line["eval"]==-search["root_score"] and line["totalnodes"]>0
    verify_count=0
    for f in (out/"verification_calls").glob("*/response.json"):
        r=json.loads(f.read_text());a=json.loads(next((f.parent/"server_audit").glob("comparison-*.json")).read_text())
        assert r["arguments"]==a["arguments"] and r["result"]==a["result"]
        assert r["result"]["decision_policy"]=="advisory_only_original_legal_choices_unchanged"
        for m,d in a["full_result"]["candidates"].items():
            search=d["external_search"];replay(r["arguments"]["moves"]+search["principal_variation"])
            if search["status"]=="searched":
                assert search["root_score"]==-a["engine_records"][m]["lines"][0]["eval"]
        verify_count+=1
    # Named baseline is from prior completed batch, not a fresh concurrent control.
    groups["a"]={**baseline["final"],"scheduled":30,"source":"previous revised-A batch, includes authorized429 recovery"}
    newmap={(g["scenario"],g["arm"]):g for g in games}
    oldmap={g["scenario"]:g for g in baseline["records"]}
    pairs={}
    for arm in ARMS:
        c=Counter()
        for sid,old in oldmap.items():
            new=newmap[(sid,arm)]
            if old["outcome"]=="incomplete" or new["outcome"]=="incomplete":continue
            pts={"win":1,"draw":.5,"loss":0};delta=pts[new["outcome"]]-pts[old["outcome"]]
            c["better" if delta>0 else "worse" if delta<0 else "same"]+=1
        pairs[arm]=dict(c)
    result={"model":MODEL,"groups":groups,"games":games,"paired_vs_revised_A":pairs,
        "requests":{"files":len(calls),"successful":sum(not c.get("failed") for c in calls.values()),
          "http_attempts":len(list((out/"events").glob("*.json"))),
          "prompt_tokens":sum(c.get("usage",{}).get("prompt_tokens",0) for c in calls.values()),
          "completion_tokens":sum(c.get("usage",{}).get("completion_tokens",0) for c in calls.values()),
          "mcp_advice":len(used_mcp),"mcp_verifications":verify_count},
        "audit":{"frozen_inputs":True,"all_terminal_replayed":True,"exact_revised_prompts":True,
                 "MCP_client_server_equal":True,"same_opponent":True,"memory_read_only":True},
        "opponent_searches":opponent_search,"opponent_local_facts":local_fact}
    if (out/"audited_results.json").exists():assert json.loads((out/"audited_results.json").read_text())==result
    else:write_new(out/"audited_results.json",result)
    print(json.dumps({k:v for k,v in result.items() if k!="games"},ensure_ascii=False))
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--out",type=Path,required=True)
    audit(parser.parse_args().out.resolve())
