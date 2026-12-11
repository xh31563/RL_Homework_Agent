"""Independent finite-horizon continuous-four certificate, freestyle rules.
No imports from the Harness. Non-forcing first moves are outside this objective.
"""
from functools import lru_cache
from reference_solver import WINDOWS, label, replay, idx
MASKS=tuple(sum(1<<i for i in w) for w in WINDOWS)
FULL=(1<<225)-1
def masks(b,s):
    return tuple(sum(1<<i for i,v in enumerate(b) if v==c) for c in (s,-s))
@lru_cache(maxsize=32768)
def winning(own,opp):
    result=0
    for w in MASKS:
        if w&opp: continue
        missing=w&~own
        if missing and missing&(missing-1)==0: result|=missing
    return result
def bits(mask):
    while mask:
        bit=mask&-mask; mask^=bit
        yield bit
def forcing_candidates(own,opp):
    result=0
    for w in MASKS:
        if w&opp: continue
        missing=w&~own
        if missing.bit_count()==2: result|=missing
    return result
def prove(own,opp,depth):
    """Attacker to move; every nonterminal attack must create a direct win threat."""
    direct=winning(own,opp)
    if direct:return direct
    if depth<3:return 0
    result=0
    for a in bits(forcing_candidates(own,opp)):
        new=own|a
        if winning(opp,new):continue
        threats=winning(new,opp)
        if threats.bit_count()>=2:result|=a
        elif threats and depth>=5 and prove(new,opp|threats,depth-2):
            result|=a
    return result
def force5_answer(b,s):
    return sorted(label(a.bit_length()-1) for a in bits(prove(*masks(b,s),5)))
def defense_answer(b,s):
    """Moves avoiding opponent continuous-four wins within 3 plies.
    Includes own immediate wins. All empty cells enumerated.
    Not a global game-theoretic safe-move certificate.
    """
    own,opp=masks(b,s)
    direct=winning(own,opp)
    return sorted(label(a.bit_length()-1) for a in bits(FULL&~(own|opp))
                  if a&direct or not prove(opp,own|a,3))
