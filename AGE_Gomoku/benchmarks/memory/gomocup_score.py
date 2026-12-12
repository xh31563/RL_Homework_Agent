"""Offline independent continuation scoring, after the test set has been frozen."""
from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmarks.memory.gomocup_external import OUT, ROOT, Rapfi, sha, write_new
from src.common.board_utils import FastBoard, xy


def top_moves(reference):
    return [line['bestline'][0] for line in reference['lines'] if line['bestline']]


def score_question(q, deep=False):
    pid=q['puzzle_id'];target=OUT/('scores_deep' if deep else 'scores')/(pid+'.json')
    if target.exists():return json.loads(target.read_text())
    p=json.loads((OUT/'protocol.json').read_text());rule=p['scoring'];judge=Rapfi()
    if deep:
        rule={**rule,'reference_nodes':4000000,'continuation_nodes':2400000}
    cache=OUT/('judge_calls_deep' if deep else 'judge_calls')/pid;cache.mkdir(parents=True,exist_ok=True)
    parent=cache/'reference.json'
    if not parent.exists():write_new(parent,judge.analyze(q['moves'],nodes=rule['reference_nodes'],multipv=rule['reference_multipv']))
    ref=json.loads(parent.read_text())
    arms={a:json.loads((OUT/'results'/a/(pid+'.json')).read_text()) for a in p['arms']}
    candidates=set(top_moves(ref)+top_moves(q['reference']))
    if deep:
        candidates.update(json.loads((OUT/'scores'/(pid+'.json')).read_text())['candidate_values'])
    candidates.update(r['final_move'] for r in arms.values() if not r.get('error'))
    evaluated={}
    for move in sorted(candidates):
        file=cache/(move+'.json')
        if file.exists():record=json.loads(file.read_text())
        else:
            b=FastBoard()
            for m in q['moves']:b.play_stone(xy(m))
            assert b.is_legal(xy(move));b.play_stone(xy(move))
            if b.is_ended():
                record={'move':move,'value':30000 if b.winner else 0,'terminal':True}
            else:
                r=judge.analyze(q['moves']+[move],nodes=rule['continuation_nodes'],multipv=rule['continuation_multipv'])
                # Positive referee score is good for side-to-move (the opponent).
                record={'move':move,'value':-r['lines'][0]['eval'],'terminal':False,'reply_reference':r}
            write_new(file,record)
        evaluated[move]=record['value']
    best=max(evaluated.values());answers={}
    for arm,row in arms.items():
        if row.get('error'):
            answers[arm]={'error':row['error'],'move':None,'near_optimal':False};continue
        move=row['final_move'];value=evaluated[move];regret=max(0,best-value)
        answers[arm]={'move':move,'value':value,'regret':regret,'near_optimal':regret<=100,
                      'within_50':regret<=50,'within_200':regret<=200,
                      'reference_top1':move==ref['best_move'],'reference_top3':move in top_moves(ref),
                      'memory_kind':row.get('memory_diagnostics',{}).get('retrieval_kind','none'),
                      'memory_hits':len(row['trace']['memory_hits'])}
    a,b=answers['no_memory'],answers['memory']
    record={'puzzle_id':pid,'stratum':q['stratum'],'candidate_values':evaluated,'best_evaluated_value':best,
            'answers':answers,'same_move':a['move']==b['move'],'parent_reference':str(parent.relative_to(ROOT)),
            'outcome':'gain' if not a['near_optimal'] and b['near_optimal'] else 'regression' if a['near_optimal'] and not b['near_optimal'] else 'same_grade'}
    write_new(target,record)
    print(json.dumps({'scored':pid,'deep':deep,'moves':{k:v.get('move') for k,v in answers.items()},'outcome':record['outcome']}),flush=True)
    return record


def main(deep=False):
    protocol=json.loads((OUT/'protocol.json').read_text())
    assert sha(OUT/'questions.json')==protocol['questions_sha256']
    assert sha(OUT/'memory_frozen.json')==protocol['memory_sha256']
    qs=json.loads((OUT/'questions.json').read_text())['questions']
    # No new model calls: the deeper referee cannot change selection or either answer.
    with ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(lambda q:score_question(q,deep=deep),qs))
    result={'questions':len(rows),'rows':rows,'arms':{},'same_move':sum(r['same_move'] for r in rows),
            'outcomes':dict(Counter(r['outcome'] for r in rows)),'strata':{}}
    for arm in protocol['arms']:
        import statistics
        answers=[r['answers'][arm] for r in rows]
        valid=[r for r in answers if not r.get('error')]
        result['arms'][arm]={'near_optimal':sum(r['near_optimal'] for r in answers),
                             'within_50':sum(r.get('within_50',False) for r in answers),
                             'within_200':sum(r.get('within_200',False) for r in answers),
                             'reference_top1':sum(r.get('reference_top1',False) for r in answers),
                             'reference_top3':sum(r.get('reference_top3',False) for r in answers),
                             'errors':len(answers)-len(valid),
                             'mean_regret':sum(r['regret'] for r in valid)/len(valid),
                             'median_regret':statistics.median(r['regret'] for r in valid),
                             'capped_mean_regret_1000':sum(min(1000,r['regret']) for r in valid)/len(valid),
                             'external_searched_losses':sum(r['value'] < -29000 for r in valid),
                             'memory_kinds':dict(Counter(r.get('memory_kind','none') for r in valid))}
    for stratum in sorted({r['stratum'] for r in rows}):
        part=[r for r in rows if r['stratum']==stratum]
        result['strata'][stratum]={arm:sum(r['answers'][arm]['near_optimal'] for r in part) for arm in protocol['arms']}
    import math
    gains=result['outcomes'].get('gain',0);losses=result['outcomes'].get('regression',0);n=gains+losses
    result['paired_exact_two_sided_p']=min(1,2*sum(math.comb(n,k) for k in range(min(gains,losses)+1))/2**n) if n else 1
    result['referee_budget_multiplier']=4 if deep else 1
    result['status']='posthoc_referee_sensitivity' if deep else 'prespecified_primary'
    write_new(OUT/('summary_deep.json' if deep else 'summary.json'),result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--deep',action='store_true');args=parser.parse_args();main(deep=args.deep)
