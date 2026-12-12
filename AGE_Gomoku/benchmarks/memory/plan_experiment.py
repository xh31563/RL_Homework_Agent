"""Matched no-Skill evaluation of candidate preservation and branch-plan memory.

The live first proposal is shared across both arms; final choices are independent.
Saved source/usage distinguish a replayed proposal from a new provider request.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'reports/gomocup_plan_memory_30_20261211'
OLD=ROOT/'reports/gomocup_memory_30_20261210'


def sha(path):
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x') as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.write('\n')


def transport():
    spec=importlib.util.spec_from_file_location('plan_transport',BASE/'transport.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def prepare():
    if (BASE/'protocol.json').exists():raise RuntimeError('Already frozen')
    shutil.copyfile(OLD/'questions.json',BASE/'questions.json')
    shutil.copyfile(OLD/'memory_frozen.json',BASE/'memory_frozen.json')
    shutil.copyfile(OLD/'transport.py',BASE/'transport.py')
    shutil.copytree(ROOT/'src',BASE/'snapshot/src',ignore=shutil.ignore_patterns('__pycache__'))
    manifests={str(p.relative_to(BASE/'snapshot')):sha(p) for p in sorted((BASE/'snapshot').rglob('*.py'))}
    dump(BASE/'source_manifest.json',manifests)
    with zipfile.ZipFile(BASE/'source.zip','x',compression=zipfile.ZIP_DEFLATED) as z:
        for p in (BASE/'snapshot').rglob('*.py'):z.write(p,str(p.relative_to(BASE/'snapshot')))
        z.write(Path(__file__),'benchmarks/memory/plan_experiment.py')
    qs=json.loads((BASE/'questions.json').read_text())['questions']
    plans=json.loads((BASE/'plans_frozen.json').read_text())
    from benchmarks.memory.gomocup_external import canon
    training=json.loads((ROOT/'reports/memory_iteration_20261210/experience_scaling/games_100/training_games.json').read_text())['records']
    protected={canon(q['moves']) for q in qs}
    assert all(canon(g['moves'][:i]) not in protected for g in training for i in range(8,len(g['moves'])+1))
    dump(BASE/'protocol.json',{'created':datetime.now(timezone.utc).isoformat(),
         'questions_sha256':sha(BASE/'questions.json'),'memory_sha256':sha(BASE/'memory_frozen.json'),
         'plans_sha256':sha(BASE/'plans_frozen.json'),'transport_sha256':sha(BASE/'transport.py'),
         'question_ids':[q['puzzle_id'] for q in qs],'arms':['no_memory','memory'],
         'model':'deepseek-v4.1-flash-mb','temperature':0,'max_tokens':1200,'thinking':'disabled',
         'skill':False,'memory_write':False,'legacy_cases':519,'branch_plans':len(plans['plans']),
         'plan_outcomes':plans['counts'],'source_isolation':'same100traininggames_no_test_D4_prefix_overlap',
         'proposal':'one real memory-free proposal per question, exactly replayed in both arms',
         'wire_budget':'30 shared proposals + 60 independent final requests; safety retries if needed separately reported',
         'candidate_policy':'keep all3 baseline proposals; add up to2 memory suggestions; fill to5 independently otherwise',
         'standard_tool_budget':{'candidate_limit':5,'depth':3,'opponent_reply_limit':4,'my_followup_limit':3},
         'memory_validation':'same simulated table as no-memory, no additional current-board search',
         'first_prompt_shared_but_final_independent':True,
         'testing_status':'same30examined_questions_diagnostic_not_new_holdout',
         'old_history':'old21/30 both at depth2/3candidates, not a matched new-core control',
         'scoring':'same external referee two budgets; reuse identical move scores, add new moves, shared enlarged pool for all4 old/new decisions'})
    print('FROZEN',len(qs),'questions',len(plans['plans']),'plans')


def setup():
    sys.path.insert(0,str(BASE/'snapshot'))
    p=json.loads((BASE/'protocol.json').read_text())
    for f,k in [('questions.json','questions_sha256'),('memory_frozen.json','memory_sha256'),('plans_frozen.json','plans_sha256'),('transport.py','transport_sha256')]:assert sha(BASE/f)==p[k]
    for rel,h in json.loads((BASE/'source_manifest.json').read_text()).items():assert sha(BASE/'snapshot'/rel)==h
    return p


def prepare_extended():
    """Freeze additive stronger-tool variants without changing the running standard arm."""
    target=BASE/'extended_snapshot'
    shutil.copytree(ROOT/'src',target/'src',ignore=shutil.ignore_patterns('__pycache__'))
    dump(BASE/'extended_source_manifest.json',{str(p.relative_to(target)):sha(p) for p in sorted(target.rglob('*.py'))})
    with zipfile.ZipFile(BASE/'extended_source.zip','x',compression=zipfile.ZIP_DEFLATED) as z:
        for p in target.rglob('*.py'):z.write(p,str(p.relative_to(target)))
    dump(BASE/'extended_protocol.json',{'base_protocol_sha256':sha(BASE/'protocol.json'),
         'user_requested':'all options: decision4x and12ply plus both external judge budgets',
         'variants':{'budget4x':{'extra_node_cap_per_candidate':48,'requested_total_plies':7},
                     'horizon12':{'extra_node_cap_per_candidate':240,'requested_total_plies':12}},
         'budget_accounting':'shared3ply visits <=4 opponent+12 followup=16 per candidate; budget4x adds48 =><=64; horizon12 adds240 =><=256',
         'limits':'caps not guaranteed consumption; iterative depth completion separately logged; selective tactical beam, never exhaustive12ply proof',
         'proposal':'identical shared live proposal reused across all3 variants/2 arms',
         'source_compatibility':'standard source remains frozen; extended source adds disabled-by-default bounded search only'})
    print('Extended variants frozen')


class ProposalCaptured(Exception):pass


def worker(mode,pid,arm='no_memory',variant='standard'):
    protocol=setup()
    if variant!='standard':
        sys.path.insert(0,str(BASE/'extended_snapshot'))
        for rel,h in json.loads((BASE/'extended_source_manifest.json').read_text()).items():assert sha(BASE/'extended_snapshot'/rel)==h
    t=transport()
    from src.common.board_utils import FastBoard,xy,label
    from src.core.engine import GomokuHarnessEngine
    from src.memory.plans import PlanMemoryStore
    q=next(q for q in json.loads((BASE/'questions.json').read_text())['questions'] if q['puzzle_id']==pid)
    b=FastBoard()
    for m in q['moves']:b.play_stone(xy(m))
    options=sorted(label((x,y)) for x in range(15) for y in range(15) if b.is_legal((x,y)))
    proposal_path=BASE/'proposals'/(pid+'.json')
    if mode=='propose':
        class Capture(t.LiveClient):
            def chat_json(self,*args,**kwargs):
                super().chat_json(*args,**kwargs)
                raise ProposalCaptured()
        c=Capture(t.credential('claude-config'))
        engine=GomokuHarnessEngine(c,enable_memory=False,enable_skills=False,sim_depth=3,
                                  preserve_memory_candidates=True,enable_forcing_proof=True)
        try:engine.choose_move(b,options,objective=q['objective'])
        except ProposalCaptured:pass
        assert len(c.calls)==1
        dump(proposal_path,{'puzzle_id':pid,'call':c.calls[0],'usage':c.get_usage_stats(),'wire_attempts':c.wire_attempts})
        print(json.dumps({'proposal':pid,'error':None}),flush=True);return
    shared=json.loads(proposal_path.read_text())
    class Replay(t.LiveClient):
        def __init__(self,key):super().__init__(key);self.replayed=False
        def chat_json(self,*args,**kwargs):
            if not self.replayed:
                self.replayed=True;call=shared['call']
                assert kwargs['system_prompt']==call['system'] and kwargs['user_prompt']==call['user'] and kwargs['schema']==call['schema']
                self.calls.append({**call,'replayed_shared_proposal':True,'usage':{'prompt_tokens':0,'completion_tokens':0},'source_proposal_sha256':sha(proposal_path)})
                return json.loads(call['response_content']),{'prompt_tokens':0,'completion_tokens':0,'token_usage_estimated':False}
            return super().chat_json(*args,**kwargs)
    client=Replay(t.credential('claude-config'))
    store=PlanMemoryStore(BASE/'memory_frozen.json',BASE/'plans_frozen.json') if arm=='memory' else None
    engine=GomokuHarnessEngine(client,memory_store=store,enable_memory=store is not None,enable_skills=False,
                              sim_depth=3,preserve_memory_candidates=True,enable_forcing_proof=True,
                              **({} if variant=='standard' else {'continuation_node_budget':48 if variant=='budget4x' else 240,
                                                                 'continuation_max_plies':7 if variant=='budget4x' else 12}))
    row={'arm':arm,'variant':variant,'puzzle_id':pid,'source':q['source'],'stratum':q['stratum'],
         'started':datetime.now(timezone.utc).isoformat(),'source_proposal_sha256':sha(proposal_path)}
    start=time.perf_counter()
    try:
        move,tr=engine.choose_move(b,options,objective=q['objective'])
        assert not tr.active_skills and not tr.skill_candidate_checks and not tr.skill_checked_candidates
        assert set(tr.baseline_candidates)<=set(tr.proposed_moves)
        row.update({'final_move':move,'trace':tr.to_dict(),'memory_diagnostics':getattr(store,'last_diagnostics',{}),'error':None})
    except Exception as exc:row.update({'error':type(exc).__name__,'final_move':None})
    row.update({'calls':client.calls,'usage':client.get_usage_stats(),'wire_attempts':client.wire_attempts,
                'elapsed_ms':int((time.perf_counter()-start)*1000),'finished':datetime.now(timezone.utc).isoformat()})
    dump(BASE/variant/'results'/arm/(pid+'.json'),row)
    print(json.dumps({k:row.get(k) for k in ['variant','arm','puzzle_id','final_move','error']}),flush=True)


def launch(mode,pid,arm,variant):
    r=subprocess.run([sys.executable,'-m','benchmarks.memory.plan_experiment',mode,'--puzzle-id',pid,'--arm',arm,'--variant',variant],cwd=ROOT,capture_output=True,text=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
    if r.returncode:
        error={'mode':mode,'puzzle_id':pid,'arm':arm,'exit':r.returncode}
        # Tracebacks contain only file paths here; do not emit provider details.
        print(json.dumps(error),flush=True);return error
    row=json.loads(r.stdout.strip().splitlines()[-1]);print(json.dumps(row),flush=True);return row


def run(variant):
    p=json.loads((BASE/'protocol.json').read_text());tasks=[]
    for pid in p['question_ids']:
        if not (BASE/'proposals'/(pid+'.json')).exists():tasks.append(('propose',pid,'no_memory',variant))
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in as_completed([pool.submit(launch,*task) for task in tasks]):
            if future.result().get('exit'):raise RuntimeError('Proposal worker failed')
    tasks=[]
    for i,pid in enumerate(p['question_ids']):
        for arm in p['arms'][::1 if i%2==0 else -1]:
            if not (BASE/variant/'results'/arm/(pid+'.json')).exists():tasks.append(('worker',pid,arm,variant))
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in as_completed([pool.submit(launch,*task) for task in tasks]):
            if future.result().get('exit'):raise RuntimeError('Decision worker failed')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['prepare','prepare-extended','run','propose','worker']);p.add_argument('--puzzle-id');p.add_argument('--arm',default='no_memory',choices=['no_memory','memory']);p.add_argument('--variant',default='standard',choices=['standard','budget4x','horizon12']);a=p.parse_args()
    if a.mode=='prepare':prepare()
    elif a.mode=='prepare-extended':prepare_extended()
    elif a.mode=='run':run(a.variant)
    else:worker(a.mode,a.puzzle_id,a.arm,a.variant)
