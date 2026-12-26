"""Deterministic development cases; no model or Harness used to label."""
import json, random
from pathlib import Path
from reference_solver import replay, answer, points, facts, idx, label
def make():
    rng=random.Random(2601)
    templates={
      "win":[(0,0),(1,0),(2,0),(3,0)],
      "block":[(0,0),(1,0),(2,0),(3,0)],
      "force3":[(0,0),(1,0),(2,0)],
      "quiet":[(0,0),(1,1),(2,-1)]
    }
    rows=[]; seen=set()
    for category, count, objective in [
        ("perception",12,"win"),("threat",16,"block"),
        ("lookahead",16,"force3"),("decision",12,"force3"),("routine",8,"quiet")]:
        for j in range(count):
            for attempt in range(500):
                side=1 if j%2==0 else -1
                dx,dy=[(1,0),(0,1),(1,1),(1,-1)][j%4]
                if (j//4)%2: dx,dy=-dx,-dy
                x,y=rng.randrange(2,13),rng.randrange(2,13)
                pts=[(x+a*dx-b*dy,y+a*dy+b*dx) for a,b in templates[objective]]
                if any(not(0<=a<15 and 0<=b<15) for a,b in pts): continue
                attack= -side if objective=="block" else side
                stones={1:[], -1:[]}
                stones[attack]=[label(b*15+a) for a,b in pts]
                # Single-ended four for defensive tasks; add a blocking stone.
                if objective=="block":
                    a,b=x-dx,y-dy
                    if 0<=a<15 and 0<=b<15: stones[side].append(label(b*15+a))
                target=max(len(stones[1]),len(stones[-1]),4)
                nblack=target+(side==-1); nwhite=target
                used=set(stones[1]+stones[-1])
                for s,n in [(1,nblack),(-1,nwhite)]:
                    while len(stones[s])<n:
                        m=label(rng.randrange(225))
                        if m not in used: stones[s].append(m); used.add(m)
                moves=[]
                for k in range(nblack):
                    moves.append(stones[1][k])
                    if k<nwhite: moves.append(stones[-1][k])
                try: b,s=replay(moves)
                except ValueError: continue
                if (b,s) in seen: continue
                if objective=="win" and not points(b,s): continue
                if objective=="block" and (points(b,s) or len(points(b,-s))!=1): continue
                if objective in ("force3","quiet") and (points(b,s) or points(b,-s)): continue
                best=answer(b,s,objective)
                if objective!="quiet" and not best: continue
                if objective=="quiet" and answer(b,s,"force3"): continue
                seen.add((b,s))
                rows.append(dict(id=f"A-{category}-{j+1:02}",category=category,objective=objective,
                                 moves=moves,side=s,best_moves=best,split="development"))
                break
            else: raise RuntimeError(category)
    return rows
if __name__=="__main__":
    rows=make()
    Path(__file__).with_name("cases_v1.json").write_text(json.dumps(rows,indent=2)+"\\n".replace("\\n","\n"))
    print("Generated",len(rows),"development positions")
