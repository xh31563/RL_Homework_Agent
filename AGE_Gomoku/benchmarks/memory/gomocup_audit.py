"""No-model-call follow-up: stronger referee on differing answers and provenance."""
from __future__ import annotations
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from benchmarks.memory.gomocup_external import OUT, Rapfi, write_new, canon, sha


def audit_one(q):
    pid=q['puzzle_id'];target=OUT/'followup'/(pid+'.json')
    if target.exists():return json.loads(target.read_text())
    a=json.loads((OUT/'results/no_memory'/(pid+'.json')).read_text())
    b=json.loads((OUT/'results/memory'/(pid+'.json')).read_text())
    judge=Rapfi();values={}
    for move in sorted({a['final_move'],b['final_move']}):
        r=judge.analyze(q['moves']+[move],nodes=2400000,multipv=1)
        values[move]={'value':-r['lines'][0]['eval'],'reference':r}
    delta=values[b['final_move']]['value']-values[a['final_move']]['value']
    row={'puzzle_id':pid,'node_budget_per_continuation':2400000,'values':values,
         'memory_minus_no_memory':delta,'first_prompt_identical':a['calls'][0]['user']==b['calls'][0]['user'],
         'kind':b.get('memory_diagnostics',{}).get('retrieval_kind','none'),
         'interpretation':'Referee-budget sensitivity only; no extra model samples, no causal attribution from one generation.'}
    write_new(target,row);print(pid,'stronger_judge_delta',delta,flush=True);return row


def main():
    qs=json.loads((OUT/'questions.json').read_text())['questions']
    rows=[json.loads((OUT/'scores'/(q['puzzle_id']+'.json')).read_text()) for q in qs]
    changed=[q for q,r in zip(qs,rows) if not r['same_move']]
    with ThreadPoolExecutor(max_workers=3) as pool:checks=list(pool.map(audit_one,changed))
    memory=[]
    for q,r in zip(qs,rows):
        b=json.loads((OUT/'results/memory'/(q['puzzle_id']+'.json')).read_text());tr=b['trace']
        suggestions=list(dict.fromkeys(re.findall(r'CONSIDER\s+([A-O](?:1[0-5]|[1-9]))\b','\n'.join(tr['memory_warnings']))))
        memory.append({'puzzle_id':q['puzzle_id'],'kind':b.get('memory_diagnostics',{}).get('retrieval_kind','none'),
                       'same_move':r['same_move'],'warnings':tr['memory_warnings'],'suggestions':suggestions,
                       'proposed_suggestions':[m for m in suggestions if m in tr['model_proposed_moves']],
                       'selected_suggestions':[m for m in suggestions if m==b['final_move']],
                       'forcing_guard':tr.get('forcing_guard_move'),'safety_retry':tr.get('safety_retried')})
    near=[]
    for i,a in enumerate(qs):
        blacka=set(a['moves'][::2]);whitea=set(a['moves'][1::2])
        for b in qs[i+1:]:
            ba=set(b['moves'][::2]);wa=set(b['moves'][1::2]);union=len(blacka|ba)+len(whitea|wa)
            overlap=(len(blacka&ba)+len(whitea&wa))/union
            if overlap>=.8:near.append({'a':a['puzzle_id'],'b':b['puzzle_id'],'raw_color_jaccard':overlap})
    result={'changed_answer_checks':checks,'memory':memory,'memory_kind_counts':dict(Counter(x['kind'] for x in memory)),
            'memory_hit_same_move':sum(x['kind']!='none' and x['same_move'] for x in memory),
            'source_opening_counts':dict(Counter(q['source']['opening_id'] for q in qs)),
            'raw_near_duplicates':near,'d4_unique_positions':len({canon(q['moves']) for q in qs}),
            'model_calls_added':0,'question_set_changed':False}
    write_new(OUT/'followup_summary.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ['memory','changed_answer_checks']},ensure_ascii=False))


if __name__=='__main__':main()
