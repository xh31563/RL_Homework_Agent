"""Export final four-arm results and standalone replay with baseline provenance."""
from collections import Counter
import json
from pathlib import Path
from benchmarks.tool_planning.compare_a_mcp import write_new
from benchmarks.tool_planning.export_three_games import HTML


def export(out):
    report=json.loads((out/"audited_results.json").read_text())
    baseline=json.loads((out/"a_baseline_results.json").read_text())
    schedule=json.loads((out/"schedule.json").read_text())
    baseline_map={r["scenario"]:Path(r["source"]) for r in baseline["records"]}
    view=[]
    for arm in ("a","a_tool","a_skill","a_memory"):
        for s in schedule:
            sid=s["scenario_id"]
            source=baseline_map[sid] if arm=="a" else out
            f=source/"games"/(sid+"_"+arm)
            turns=[json.loads(p.read_text()) for p in sorted((f/"turns").glob("*.json"))]
            errors=[json.loads(p.read_text()) for p in (f/"errors").glob("*.json")]
            outcome=json.loads((f/"game.json").read_text())["outcome"] if (f/"game.json").exists() else "incomplete"
            view.append({"id":sid,"arm":arm,"agent_side":s["agent_side"],
                "moves":s["opening"]["moves"]+[t["move"] for t in turns],
                "opening_length":len(s["opening"]["moves"]),"outcome":outcome,
                "outcome_label":{"win":"胜","draw":"和","loss":"负","incomplete":"未完成"}[outcome],
                "turns":[{k:v for k,v in t.items() if k in ("ply","move","actor","side","rationale","review_candidates")} for t in turns],
                "error":errors[-1].get("error","") if errors else ""})
    page=HTML.replace("三组各30盘 · 原版棋局","修改版四组各30盘")
    page=page.replace("原版：A、单工具、A＋工具，每组30盘","修改版：A、A＋工具、A＋Skill、A＋Memory各30盘")
    page=page.replace("这是修改前已完成批次的棋谱，不是新修改版结果。","A组引用此前完成的修改版30场景（含授权429恢复），其余三组来自本次补跑。")
    page=page.replace("const names={a:'A',tool_only:'单工具',a_tool:'A＋工具'};",
                      "const names={a:'修改版 A',a_tool:'A＋工具',a_skill:'A＋Skill',a_memory:'A＋Memory'};")
    packed=json.dumps(view,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    dest=Path(__file__).resolve().parents[3]/"docs"
    (dest/"results/a-four-revised-30games-replay.html").write_text(page.replace("__DATA__",packed))
    write_new(dest/"a-four-revised-30games-results-20261213.json",report)
    print(json.dumps(report["groups"],ensure_ascii=False))


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--out",required=True,type=Path)
    export(p.parse_args().out.resolve())
