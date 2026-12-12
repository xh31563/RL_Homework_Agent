"""Score new answers with identical external evidence for all old/new arms.

Only new action evaluations are searched; immutable historical scores are reused.
Candidate pools include every compared old/new move and reference alternative.
"""
from __future__ import annotations
import argparse
import json
import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from benchmarks.memory.plan_experiment import BASE,OLD,dump,sha
from benchmarks.memory.gomocup_external import Rapfi
from src.common.board_utils import FastBoard,xy


def score_one(q,variant='standard',deep=False):
    pid=q['puzzle_id'];out=BASE/variant
    filename='scores_deep' if deep else 'scores';target=out/filename/(pid+'.json')
    if target.exists():return json.loads(target.read_text())
    old=json.loads((OLD/filename/(pid+'.json')).read_text())
    rows={a:json.loads((out/'results'/a/(pid+'.json')).read_text()) for a in ['no_memory','memory']}
    candidates=dict(old['candidate_values'])
    oldcache=OLD/('judge_calls_deep' if deep else 'judge_calls')/pid
    cache=out/('judge_calls_deep' if deep else 'judge_calls')/pid
    # Deeper reference is already frozen and independent of the new outputs.
    if not deep:
        parent=json.loads((OLD/'judge_calls'/pid/'reference.json').read_text())
    else:parent=json.loads((OLD/'judge_calls_deep'/pid/'reference.json').read_text())
    for r in rows.values():
        move=r['final_move']
        if move in candidates or move is None:continue
        path=cache/(move+'.json')
        if path.exists():rec=json.loads(path.read_text())
        else:
            board=FastBoard()
            for m in q['moves']:board.play_stone(xy(m))
            assert board.is_legal(xy(move));board.play_stone(xy(move))
            if board.is_ended():rec={'move':move,'value':30000 if board.winner else 0,'terminal':True}
            else:
                reference=Rapfi().analyze(q['moves']+[move],nodes=2400000 if deep else 600000,multipv=1)
                rec={'move':move,'value':-reference['lines'][0]['eval'],'reference':reference,'terminal':False}
            dump(path,rec)
        candidates[move]=rec['value']
    best=max(candidates.values());answers={}
    for name,r in rows.items():
        if r.get('error'):
            answers[name]={'error':r['error'],'near_optimal':False};continue
        move=r['final_move'];value=candidates[move];loss=best-value
        answers[name]={'move':move,'value':value,'regret':loss,'near_optimal':loss<=100,
                       'within_50':loss<=50,'within_200':loss<=200,
                       'memory_injected':bool(r['trace']['memory_hits']),
                       'memory_kind':r.get('memory_diagnostics',{}).get('retrieval_kind','none'),
                       'baseline_candidates':r['trace']['baseline_candidates'],
                       'supplements':r['trace']['memory_added_candidates']}
    historic={name:{'move':a['move'],'value':a['value'],'regret':best-a['value'],
                    'near_optimal':best-a['value']<=100} for name,a in old['answers'].items()}
    a,b=answers['no_memory'],answers['memory']
    result={'puzzle_id':pid,'variant':variant,'deep':deep,'candidate_values':candidates,'best_evaluated_value':best,
            'answers':answers,'old_answers_on_common_reference':historic,'old_frozen_scores':old['answers'],
            'same_move':a.get('move')==b.get('move'),
            'outcome':'gain' if not a['near_optimal'] and b['near_optimal'] else 'regression' if a['near_optimal'] and not b['near_optimal'] else 'same_grade'}
    dump(target,result);print(json.dumps({'scored':pid,'variant':variant,'deep':deep,'outcome':result['outcome']}),flush=True);return result


def main(variant='standard',deep=False):
    p=json.loads((BASE/'protocol.json').read_text());assert sha(BASE/'questions.json')==p['questions_sha256']
    qs=json.loads((BASE/'questions.json').read_text())['questions']
    with ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(lambda q:score_one(q,variant,deep),qs))
    result={'variant':variant,'deep_external_judge':deep,'total':len(rows),'rows':rows,
            'same_move':sum(r['same_move'] for r in rows),'outcomes':dict(Counter(r['outcome'] for r in rows)),
            'arms':{},'old_arms_on_common_reference':{}}
    for arm in ['no_memory','memory']:
        valid=[r['answers'][arm] for r in rows if not r['answers'][arm].get('error')]
        result['arms'][arm]={'near_optimal':sum(a['near_optimal'] for a in valid),'within_50':sum(a['within_50'] for a in valid),
                             'within_200':sum(a['within_200'] for a in valid),'errors':len(rows)-len(valid),
                             'injected':sum(a['memory_injected'] for a in valid),
                             'memory_kinds':dict(Counter(a['memory_kind'] for a in valid))}
        result['old_arms_on_common_reference'][arm]=sum(r['old_answers_on_common_reference'][arm]['near_optimal'] for r in rows)
    n=result['outcomes'].get('gain',0)+result['outcomes'].get('regression',0);small=min(result['outcomes'].get('gain',0),result['outcomes'].get('regression',0))
    result['descriptive_paired_p']=min(1,2*sum(math.comb(n,k) for k in range(small+1))/2**n) if n else 1
    dump(BASE/variant/('summary_deep.json' if deep else 'summary.json'),result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--variant',default='standard');p.add_argument('--deep',action='store_true');a=p.parse_args();main(a.variant,a.deep)
