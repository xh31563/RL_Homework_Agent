"""Generate a deterministic synthetic challenge development suite."""
import json,random
from pathlib import Path
from reference_solver import replay,points,label,answer
from reference_v2 import masks,prove,force5_answer,defense_answer
rng=random.Random(2602)
def make():
    rows=[]; seen=set(); counts={"force5":0,"defense3":0,"quiet":0}
    targets={"force5":12,"defense3":12,"quiet":8}
    for attempt in range(30000):
        if counts==targets:break
        # Mix a central/edge cluster with broader noise and both sides to move.
        cx,cy=rng.randrange(2,13),rng.randrange(2,13)
        pool=[y*15+x for x in range(max(0,cx-3),min(15,cx+4))
                         for y in range(max(0,cy-3),min(15,cy+4))]
        length=rng.randrange(10,23)
        moves=[label(i) for i in rng.sample(pool,length)]
        try:b,s=replay(moves)
        except ValueError:continue
        if (b,s) in seen or points(b,s) or points(b,-s):continue
        own,opp=masks(b,s)
        if prove(own,opp,3):continue
        obj=None; best=[]
        if counts["force5"]<targets["force5"] and prove(own,opp,5):
            obj="force5";best=force5_answer(b,s)
        elif counts["defense3"]<targets["defense3"] and prove(opp,own,3):
            best=defense_answer(b,s)
            if 1<=len(best)<=6:obj="defense3"
        elif counts["quiet"]<targets["quiet"] and not prove(opp,own,3) and not prove(own,opp,5):
            obj="quiet"
        if obj is None:continue
        counts[obj]+=1;seen.add((b,s))
        rows.append(dict(id=f"A2-{obj}-{counts[obj]:02}",category=obj,objective=obj,
                         moves=moves,side=s,best_moves=best,split="challenge_development"))
    if counts!=targets:raise RuntimeError(counts)
    return sorted(rows,key=lambda c:(c["category"],c["id"]))
if __name__=="__main__":
    rows=make()
    Path(__file__).with_name("cases_v2.json").write_text(json.dumps(rows,indent=2)+"\n")
    print("Generated",len(rows))
