"""Paired no-Skill live evaluation on <=30 frozen independent Gomocup positions."""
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
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'reports/gomocup_memory_30_20261210'


def sha(path):
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_new(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2);f.write('\n')


def prepare():
    qs=json.loads((OUT/'questions.json').read_text())['questions']
    assert len(qs)<=30
    source=OUT/'snapshot';shutil.copytree(ROOT/'src',source/'src',ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(ROOT/'reports/memory_initial_final_30_20261210/shared_transport.py',OUT/'transport.py')
    memory=ROOT/'reports/memory_iteration_20261210/experience_scaling/games_100/memory.json'
    shutil.copyfile(memory,OUT/'memory_frozen.json')
    manifest={str(p.relative_to(source)):sha(p) for p in sorted(source.rglob('*.py'))}
    write_new(OUT/'source_manifest.json',manifest)
    with zipfile.ZipFile(OUT/'source.zip','x',compression=zipfile.ZIP_DEFLATED) as z:
        for p in [Path(__file__),Path(__file__).with_name('gomocup_external.py'),Path(__file__).with_name('gomocup_select.py')]:z.write(p,'benchmarks/memory/'+p.name)
        for p in sorted(source.rglob('*.py')):z.write(p,str(p.relative_to(source)))
    protocol={'created_at':datetime.now(timezone.utc).isoformat(),'status':'frozen_before_live_calls',
              'arms':['no_memory','memory'],'same_core_memory_toggle_only':True,'model':'deepseek-v4.1-flash-mb',
              'temperature':0,'thinking':'disabled','max_tokens_per_call':1200,'max_unique_questions':30,
              'enable_skills':False,'skill_router':None,'skill_checks':False,'skill_shortlist':False,
              'general_tools':True,'simulation_depth':2,'forcing_proof':True,'safety_gate':True,
              'allowed_candidates':'all empty legal cells, no radius exclusion','memory_write':False,
              'memory_cases':519,'memory_sha256':sha(OUT/'memory_frozen.json'),
              'questions_sha256':sha(OUT/'questions.json'),'transport_sha256':sha(OUT/'transport.py'),
              'judge_manifest':json.loads((OUT/'judge/judge_manifest.json').read_text()),
              'selection':'memory-blind and model-outcome-blind external screening; fixed 10+10+10 strata',
              'question_ids':[q['puzzle_id'] for q in qs],
              'schedule':'2 concurrent subprocesses; alternating first arm by question; retain all failures',
              'scoring':{'reference_nodes':1000000,'reference_multipv':3,'continuation_nodes':600000,
                         'continuation_multipv':1,'same_action_same_cached_score':True,
                         'candidate_pool':'deeper external top3 + frozen screening top3 + both agent answers',
                         'primary':'within 100 external classical evaluation units of best evaluated action',
                         'sensitivity_thresholds':[50,200],'secondary':'paired evaluation regret and same-answer rate',
                         'limits':'finite search surrogate, not global proof, not full-game winrate; no absolute Elo or calibrated win-probability claim'},
              'failures':'no silent question replacements; no model retries beyond transport protocol; partial calls preserved'}
    write_new(OUT/'protocol.json',protocol)
    for arm in protocol['arms']:(OUT/'results'/arm).mkdir(parents=True,exist_ok=True)
    print(json.dumps({'prepared':len(qs),'model':protocol['model'],'memory_sha256':protocol['memory_sha256']}))


def worker(arm,pid):
    protocol=json.loads((OUT/'protocol.json').read_text())
    sys.path.insert(0,str(OUT/'snapshot'))
    from src.common.board_utils import FastBoard,xy,label
    from src.core.engine import GomokuHarnessEngine
    from src.memory.store import EpisodicMemoryStore
    manifest=json.loads((OUT/'source_manifest.json').read_text())
    for rel,digest in manifest.items():assert sha(OUT/'snapshot'/rel)==digest
    assert sha(OUT/'questions.json')==protocol['questions_sha256']
    assert sha(OUT/'memory_frozen.json')==protocol['memory_sha256']
    assert sha(OUT/'transport.py')==protocol['transport_sha256']
    spec=importlib.util.spec_from_file_location('frozen_gomocup_transport',OUT/'transport.py');t=importlib.util.module_from_spec(spec);spec.loader.exec_module(t)
    q=next(q for q in json.loads((OUT/'questions.json').read_text())['questions'] if q['puzzle_id']==pid)
    board=FastBoard()
    for move in q['moves']:
        assert not board.is_ended();board.play_stone(xy(move))
    assert not board.is_ended()
    options=sorted(label((x,y)) for x in range(15) for y in range(15) if board.is_legal((x,y)))
    store=EpisodicMemoryStore(str(OUT/'memory_frozen.json')) if arm=='memory' else None
    client=t.LiveClient(t.credential('claude-config'))
    engine=GomokuHarnessEngine(client,skill_router=None,memory_store=store,enable_skills=False,
                               enable_memory=store is not None,candidate_radius=2,sim_depth=2,enable_forcing_proof=True)
    row={'arm':arm,'puzzle_id':pid,'source':q['source'],'stratum':q['stratum'],
         'started_at':datetime.now(timezone.utc).isoformat(),'memory_cases':len(store) if store is not None else 0}
    started=time.perf_counter()
    try:
        move,trace=engine.choose_move(board,options,objective=q['objective'])
        assert not trace.active_skills and not trace.skill_candidate_checks and not trace.skill_checked_candidates
        assert move in options
        row.update({'final_move':move,'trace':trace.to_dict(),'memory_diagnostics':getattr(store,'last_diagnostics',{}),'error':None})
    except Exception as exc:
        # Do not expose request/credential objects or provider error bodies.
        row.update({'error':type(exc).__name__,'final_move':None})
    row.update({'calls':client.calls,'wire_attempts':client.wire_attempts,'usage':client.get_usage_stats(),
                'elapsed_ms':int((time.perf_counter()-started)*1000),'finished_at':datetime.now(timezone.utc).isoformat()})
    assert sha(OUT/'memory_frozen.json')==protocol['memory_sha256']
    write_new(OUT/'results'/arm/(pid+'.json'),row)
    print(json.dumps({k:row.get(k) for k in ['arm','puzzle_id','final_move','error']},ensure_ascii=False))


def launch(arm,pid):
    r=subprocess.run([sys.executable,'-m','benchmarks.memory.gomocup_run','worker','--arm',arm,'--puzzle-id',pid],cwd=ROOT,capture_output=True,text=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
    if r.returncode:return {'arm':arm,'puzzle_id':pid,'worker_exit':r.returncode}
    return json.loads(r.stdout.splitlines()[-1])


def run():
    p=json.loads((OUT/'protocol.json').read_text());tasks=[]
    for i,pid in enumerate(p['question_ids']):
        for arm in (p['arms'] if i%2==0 else p['arms'][::-1]):
            if not (OUT/'results'/arm/(pid+'.json')).exists():tasks.append((arm,pid))
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in as_completed([pool.submit(launch,*task) for task in tasks]):print(json.dumps(future.result()),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['prepare','run','worker']);p.add_argument('--arm',choices=['no_memory','memory']);p.add_argument('--puzzle-id');a=p.parse_args()
    if a.mode=='prepare':prepare()
    elif a.mode=='run':run()
    else:worker(a.arm,a.puzzle_id)
