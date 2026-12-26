"""Independent freestyle Gomoku reference, using row/column windows."""
from functools import lru_cache
N=15
def idx(m):
    x=ord(m[0])-65; y=int(m[1:])-1
    if not (0<=x<N and 0<=y<N): raise ValueError(m)
    return y*N+x
def label(i): return chr(65+i%N)+str(i//N+1)
WINDOWS=tuple(tuple((y+k*dy)*N+x+k*dx for k in range(5))
    for y in range(N) for x in range(N) for dx,dy in ((1,0),(0,1),(1,1),(1,-1))
    if 0<=x+4*dx<N and 0<=y+4*dy<N)
def wins(b,s): return any(all(b[i]==s for i in w) for w in WINDOWS)
@lru_cache(maxsize=4096)
def points(b,s):
    out=set()
    for w in WINDOWS:
        v=[b[i] for i in w]
        if v.count(s)==4 and v.count(0)==1: out.add(w[v.index(0)])
    return frozenset(out)
def replay(moves):
    b=[0]*225
    for k,m in enumerate(moves):
        i=idx(m); s=1 if k%2==0 else -1
        if b[i]: raise ValueError("occupied")
        b[i]=s
        if wins(b,s): raise ValueError("terminal history")
    return tuple(b), 1 if len(moves)%2==0 else -1
def after(b,i,s):
    if b[i]: raise ValueError("occupied")
    return b[:i]+(s,)+b[i+1:]
def facts(b,s,i):
    a=after(b,i,s)
    immediate=wins(a,s)
    own=points(a,s) if not immediate else frozenset()
    opp=points(a,-s) if not immediate else frozenset()
    return {"immediate_win":immediate,"opp_immediate_wins":sorted(map(label,opp)),
            "forced_win_in_3":not immediate and len(own)>=2 and not opp}
def answer(b,s,objective):
    if objective=="win": return sorted(map(label,points(b,s)))
    if objective=="block":
        return sorted(label(i) for i,v in enumerate(b) if not v and
            (lambda a: wins(a,s) or not points(a,-s))(after(b,i,s)))
    if objective=="force3":
        # A new double winning threat must include a newly placed stone in a
        # four-stone window. Checking all empty cells avoids candidate bias.
        return sorted(label(i) for i,v in enumerate(b) if not v and facts(b,s,i)["forced_win_in_3"])
    return []
