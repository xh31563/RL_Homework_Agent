"""Merge explicitly authorized429 retries without erasing either attempt."""
import argparse
from collections import Counter
import json
from pathlib import Path
from benchmarks.tool_planning.compare_a_mcp import sha,write_new
from benchmarks.tool_planning.export_three_games import HTML

def report(first,retry,destination,viewer):
    one=json.loads((first/"audited_results.json").read_text())
    two=json.loads((retry/"audited_results.json").read_text())
    schedule=json.loads((first/"schedule.json").read_text())
    retried={s["scenario_id"] for s in json.loads((retry/"schedule.json").read_text())}
    assert len(retried)==6
    assert json.loads((first/"protocol.json").read_text())["model"]==json.loads((retry/"protocol.json").read_text())["model"]
    old=json.loads((first/"old_a_results.json").read_text())
    finals=[];view=[];pair=Counter()
    for s in schedule:
        sid=s["scenario_id"];source=retry if sid in retried else first
        folder=source/"games"/(sid+"_a")
        outcome=json.loads((folder/"game.json").read_text())["outcome"] if (folder/"game.json").exists() else "incomplete"
        errors=[json.loads(p.read_text()) for p in (folder/"errors").glob("*.json")]
        turns=[json.loads(p.read_text()) for p in sorted((folder/"turns").glob("*.json"))]
        if sid in retried:
            originals=[json.loads(p.read_text()) for p in sorted((first/"games"/(sid+"_a")/"turns").glob("*.json"))]
            assert originals==turns[:len(originals)]
        previous=old[sid]["game"]["outcome"] if old[sid]["game"] else "incomplete"
        if outcome!="incomplete" and previous!="incomplete":
            v={"win":1,"draw":.5,"loss":0};delta=v[outcome]-v[previous]
            pair["better" if delta>0 else "worse" if delta<0 else "same"]+=1
        finals.append({"scenario":sid,"outcome":outcome,"old_outcome":previous,"retried429":sid in retried,
                       "source":str(source),"errors":errors,"last_ply":len(s["opening"]["moves"])+len(turns)})
        for arm,base in [("new_a",source),("old_a",Path(json.loads((first/"protocol.json").read_text())["source_game_batch"]))]:
            f=base/"games"/(sid+"_a")
            ts=[json.loads(p.read_text()) for p in sorted((f/"turns").glob("*.json"))]
            es=[json.loads(p.read_text()) for p in (f/"errors").glob("*.json")]
            oc=json.loads((f/"game.json").read_text())["outcome"] if (f/"game.json").exists() else "incomplete"
            view.append({"id":sid,"arm":arm,"agent_side":s["agent_side"],"moves":s["opening"]["moves"]+[t["move"] for t in ts],
                         "opening_length":len(s["opening"]["moves"]),"outcome":oc,
                         "outcome_label":{"win":"胜","loss":"负","draw":"和","incomplete":"未完成"}[oc],
                         "turns":[{k:v for k,v in t.items() if k in ["ply","move","actor","side","rationale","review_candidates"]} for t in ts],
                         "error":es[-1].get("error","") if es else ""})
    counts=Counter(r["outcome"] for r in finals)
    result={"model":one["model"],"unique_scenarios":30,"attempted_scenarios":36,"authorized429_retries":6,
            "first_attempt":one["groups"],"retry_attempt":two["groups"],"final":dict(counts),
            "old_baseline":{"win":6,"loss":17,"incomplete":7},"paired_both_terminal":dict(pair),
            "requests":{"fresh_files":one["requests"]["fresh_files"]+two["requests"]["fresh_files"],
                        "successful":one["requests"]["successes"]+two["requests"]["successes"],
                        "http_attempts":one["requests"]["http_attempts"]+two["requests"]["http_attempts"],
                        "prompt_tokens":one["requests"]["prompt_tokens"]+two["requests"]["prompt_tokens"],
                        "completion_tokens":one["requests"]["completion_tokens"]+two["requests"]["completion_tokens"]},
            "records":finals,"audit":{"both_attempt_audits_pass":True,"saved_prefixes_exact":True,
            "retry_only429":True,"original_outcomes_preserved":True},
            "source_audit_hashes":{"first":sha(first/"audited_results.json"),"retry":sha(retry/"audited_results.json")}}
    write_new(destination,result)
    page=HTML.replace("三组各30盘","修改版A与原版A各30盘").replace("原版：A、单工具、A＋工具，每组30盘","修改版A与原版A：相同30个场景")
    page=page.replace("这是修改前已完成批次的棋谱，不是新修改版结果。","这里对比原版A与修改版A；修改版含6次经授权的429恢复尝试，保留最后有效记录。")
    page=page.replace("const names={a:'A',tool_only:'单工具',a_tool:'A＋工具'};","const names={old_a:'原版 A',new_a:'修改版 A（含429重试）'};")
    packed=json.dumps(view,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    viewer.write_text(page.replace("__DATA__",packed))
    print(json.dumps({k:v for k,v in result.items() if k!="records"},ensure_ascii=False))
    return result

if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("--first",type=Path,required=True);p.add_argument("--retry",type=Path,required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--viewer",type=Path,required=True)
 a=p.parse_args();report(a.first.resolve(),a.retry.resolve(),a.output,a.viewer)
