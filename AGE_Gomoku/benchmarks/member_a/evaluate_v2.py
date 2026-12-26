"""Member A development benchmark. Run from AGE_Gomoku."""
import argparse, json, sys, time, os, hashlib
from pathlib import Path
from collections import Counter
from reference_v2 import force5_answer, defense_answer
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from reference_solver import replay, answer, points, facts, idx, label
from src.common.board_utils import FastBoard
from src.core.perception import build_board_context
from src.core.tools import simulate_candidates
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient

# context, evidence, perception, lookahead, adaptive
GROUPS={"Baseline":(0,0,0,0,0),"A-Perception":(0,0,1,0,0),
        "A-Lookahead":(0,0,0,1,0),"A-Decision":(1,1,0,0,0),
        "A-Fixed":(1,1,1,1,0),"TAAR-Full":(1,1,1,1,1)}
FLAGS=("CONTEXT_REPLAY","EVIDENCE_BOUND","PERCEPTION","LOOKAHEAD","ADAPTIVE")
def configure(group):
    config=dict(zip(FLAGS,GROUPS[group]))
    for k,val in config.items():os.environ["GOMOKU_A_"+k]=str(val)
    return config
def expected_answer(b,s,obj):
    if obj=="force5":return force5_answer(b,s)
    if obj=="defense3":return defense_answer(b,s)
    return answer(b,s,obj)
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--mode",choices=["audit","mock","live"],default="audit")
    ap.add_argument("--groups",nargs="+",choices=list(GROUPS),default=["Baseline","A-Fixed","TAAR-Full"])
    ap.add_argument("--limit",type=int,default=0,help="Maximum cases per category; 0=all")
    ap.add_argument("--output",default="outputs/a_benchmark_v2")
    ap.add_argument("--no-fast-path",action="store_true")
    ap.add_argument("--no-forcing-proof",action="store_true")
    ap.add_argument("--dataset",choices=["v1","v2"],default="v2")
    ap.add_argument("--depth",type=int,choices=[1,2,3],default=2)
    args=ap.parse_args()
    args.fast_path=not args.no_fast_path
    dataset=Path(__file__).with_name("cases_"+args.dataset+".json")
    rows=json.loads(dataset.read_text())
    if args.limit<0:ap.error("--limit must be nonnegative")
    counts=Counter(); selected=[]
    for c in rows:
        if args.limit and counts[c["category"]]>=args.limit: continue
        counts[c["category"]]+=1; selected.append(c)
    out=Path(args.output); out.mkdir(parents=True,exist_ok=True)
    stamp=str(time.time_ns())
    path=out/f"{args.mode}_{stamp}.jsonl"
    results=[]
    groups=["audit"] if args.mode=="audit" else args.groups
    with path.open("w") as f:
        for group in groups:
            if group!="audit":
                config=configure(group)
                context,bound,_,_,adaptive=GROUPS[group]
                engine=GomokuHarnessEngine(LLMClient(mock_mode=args.mode=="mock"),
                    enable_context_replay=context,enable_evidence_bound=bound,
                    enable_skills=False,enable_memory=False,enable_forcing_proof=not args.no_forcing_proof,
                    enable_adaptive_budget=adaptive,
                    enable_fast_path=args.fast_path,sim_depth=args.depth)
            else:
                config={k:1 for k in FLAGS}
                for k,val in config.items():os.environ["GOMOKU_A_"+k]=str(val)
            for c in selected:
                b,s=replay(c["moves"])
                assert s==c["side"] and expected_answer(b,s,c["objective"])==c["best_moves"],c["id"]
                fb=FastBoard.from_move_labels(c["moves"])
                row={"group":group,"id":c["id"],"category":c["category"],
                     "objective":c["objective"],"best_moves":c["best_moves"],"flags":config}
                start=time.perf_counter()
                try:
                    if group=="audit":
                        ctx=build_board_context(fb)
                        own=set(map(label,points(b,s))); opp=set(map(label,points(b,-s)))
                        row["matrix_ok"]=all(ctx.board_matrix[x][y]==b[y*15+x] for x in range(15) for y in range(15))
                        row["history_ok"]=ctx.side==s and ctx.last_move==c["moves"][-1]
                        row["win_points_ok"]=set(ctx.threats.my_win_moves)==own and set(ctx.threats.opp_win_moves)==opp
                        row["candidate_coverage"]=set(c["best_moves"]).issubset(ctx.candidates)
                        probes=list(dict.fromkeys(c["best_moves"][:2]+ctx.focus_candidates[:3]))
                        table=simulate_candidates(fb,probes,depth=args.depth)
                        mismatches=[]
                        for m in probes:
                            expected=facts(b,s,idx(m)); actual=table[m]
                            for key,ak in [("immediate_win","immediate_win"),("opp_immediate_wins","opp_immediate_wins"),("forced_win_in_3","creates_unstoppable_open_four")]:
                                a=actual[ak]; v=expected[key]
                                if key=="opp_immediate_wins": a=sorted(a)
                                if a!=v: mismatches.append({"move":m,"field":ak,"actual":a,"expected":v})
                        row["probes"]=len(probes); row["mismatches"]=mismatches
                    else:
                        move,trace=engine.choose_move(fb)
                        route=(trace.fast_path or ("adaptive_early_exit" if trace.rationale.startswith("Adaptive 1-call:") else "review"))
                        row.update(route=route,move=move,correct=(move in c["best_moves"]) if c["best_moves"] else None,
                            legal=b[idx(move)]==0,trace=trace.to_dict(),
                            unreviewed_model_choice=(trace.model_selected_move not in trace.simulation_table)
                            if trace.model_selected_move and trace.simulation_table else None)
                        engine.reset_traces()
                except Exception as exc:
                    # Avoid storing credentials or arbitrary provider response text.
                    row["error"]=type(exc).__name__
                row["elapsed_ms"]=round((time.perf_counter()-start)*1000,2)
                results.append(row); f.write(json.dumps(row,ensure_ascii=False)+"\n"); f.flush()
                print(group,c["id"],row.get("error",row.get("correct",len(row.get("mismatches",[])))),flush=True)
    summary={}
    for group in groups:
        rr=[x for x in results if x["group"]==group]; ok=[x for x in rr if "error" not in x]
        d={"attempted":len(rr),"completed":len(ok),"errors":len(rr)-len(ok)}
        if group=="audit":
            for k in ("matrix_ok","history_ok","win_points_ok","candidate_coverage"):
                d[k]=sum(x[k] for x in ok)
            d["probes"]=sum(x["probes"] for x in ok)
            d["fact_mismatches"]=sum(len(x["mismatches"]) for x in ok)
        else:
            scored=[x for x in ok if x["correct"] is not None]
            d["routes"]=dict(Counter(x["route"] for x in ok))
            d["calls_histogram"]=dict(Counter(x["trace"]["api_calls"] for x in ok))
            d["accuracy_all_attempted"]=sum(x["correct"] for x in scored)/sum(bool(x["best_moves"]) for x in rr) if any(x["best_moves"] for x in rr) else None
            d["total_tokens"]=sum(x["trace"]["prompt_tokens"]+x["trace"]["completion_tokens"] for x in ok)
            d.update(scored=len(scored),correct=sum(x["correct"] for x in scored),
                accuracy=sum(x["correct"] for x in scored)/len(scored) if scored else None,
                scored_attempted=sum(bool(x["best_moves"]) for x in rr),
                legal=sum(x["legal"] for x in ok),
                review_eligible=sum(x["unreviewed_model_choice"] is not None for x in ok),
                unreviewed=sum(x["unreviewed_model_choice"] is True for x in ok),
                mean_ms=sum(x["elapsed_ms"] for x in ok)/len(ok) if ok else None,
                api_calls=sum(x["trace"]["api_calls"] for x in ok),
                prompt_tokens=sum(x["trace"]["prompt_tokens"] for x in ok),
                completion_tokens=sum(x["trace"]["completion_tokens"] for x in ok),
                safety_retries=sum(x["trace"]["safety_retried"] for x in ok))
        summary[group]=d
    report={"mode":args.mode,"fast_path":args.fast_path,"depth":args.depth,
             "cases":len(selected),"summary":summary,"details":str(path),
            "model":os.getenv("GOMOKU_MODEL"),
            "json_schema":os.getenv("GOMOKU_JSON_SCHEMA"),
            "skills":False,"memory":False,"forcing_proof":not args.no_forcing_proof if args.mode!="audit" else False,
            "dataset":args.dataset,"group_flags":{g:dict(zip(FLAGS,GROUPS[g])) for g in groups if g!="audit"},
            "dataset_sha256":hashlib.sha256(dataset.read_bytes()).hexdigest()}
    path.with_suffix(".summary.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    return int(any("error" in x or (args.mode=="audit" and (
        x["mismatches"] or not all(x[k] for k in ("matrix_ok","history_ok","win_points_ok","candidate_coverage"))
        )) for x in results))
if __name__=="__main__": raise SystemExit(main())
