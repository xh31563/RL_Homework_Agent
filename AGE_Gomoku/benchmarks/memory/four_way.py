"""Four-arm full-game diagnostic with training-only local and whole-game memory."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'reports/memory_four_way_20261212'
PREVIOUS=ROOT/'reports/memory_sol61_8x_20261212'
ARMS=('none','local','whole','both')
LABELS={'none':'无记忆','local':'仅局部','whole':'仅整局','both':'两者结合'}


def now():return datetime.now(timezone.utc).isoformat()
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def dump(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    # Readers never observe a partial checkpoint, and an existing record cannot
    # be overwritten. Hard-link publication is atomic on this local filesystem.
    temp=path.with_name('.'+path.name+'.'+str(time.time_ns())+'.tmp')
    try:
        temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
        os.link(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def prepare():
    if (OUT/'protocol.json').exists():raise RuntimeError('Already prepared')
    from src.memory.episodes import state_features,clean_prose
    state=json.loads((PREVIOUS/'memory_versions/v015.json').read_text())
    assert len(state['summaries'])==15 and all(g.startswith('train_') for g in state['source_games'])
    OUT.mkdir(exist_ok=True)
    shutil.copyfile(PREVIOUS/'memory_versions/v015.json',OUT/'local_frozen.json')
    shutil.copyfile(PREVIOUS/'empty_cases.json',OUT/'empty_cases.json')
    episodes=[]
    for summary in state['summaries']:
        gid=summary['game_id'];path=PREVIOUS/'games'/gid/'game.json';g=json.loads(path.read_text())
        stages=[];previous=[]
        for t in g['turns']:
            if t['actor']!='agent':continue
            features=state_features(t['trace']['threats_summary'],t['ply']-1)
            stages.append({'source_turn':t['ply'],'state':features,'previous_tactics':previous})
            previous=features['tactics']
        milestones=[{'source_turn':p['turn'],'goal':clean_prose(p['goal']),
                     'lesson':clean_prose(p['lesson']),'failure_conditions':[clean_prose(c) for c in p['failure_conditions']],
                     'evidence_role':p['evidence_role']} for p in state['plans'] if p['game_id']==gid]
        milestones.sort(key=lambda p:p['source_turn'])
        episodes.append({'episode_id':'episode_'+gid,'game_id':gid,'outcome':g['outcome'],
                         'summary':clean_prose(summary['summary']),'milestones':milestones,'stages':stages,
                         'source_sha256':sha(path),'summary_model':summary['summarizer_model'],
                         'construction':'existing_sol61_whole_review_plus_ordered_milestones_and_observed_states_no_new_LLM'})
    dump(OUT/'whole_frozen.json',{'episodes':episodes,'source_memory_sha256':sha(OUT/'local_frozen.json')})
    scenarios=json.loads((PREVIOUS/'schedule.json').read_text())['test'][:7]
    for i,s in enumerate(scenarios):
        s['scenario_id']=f'four_{i+1:02d}';s['opponent_nodes']=[16,32,64][i%3]
    dump(OUT/'schedule.json',scenarios)
    shutil.copytree(ROOT/'src',OUT/'snapshot/src',ignore=shutil.ignore_patterns('__pycache__'))
    dump(OUT/'source_manifest.json',{str(p.relative_to(OUT/'snapshot')):sha(p) for p in sorted((OUT/'snapshot').rglob('*.py'))})
    shutil.copyfile(Path(__file__),OUT/'runner_snapshot.py')
    dump(OUT/'protocol.json',{'created':now(),'arms':list(ARMS),'labels':LABELS,'games_per_arm':7,'total_games':28,
         'model':'deepseek-v4.1-flash-mb','thinking':'disabled','max_tokens':2400,'temperature':0,'skill':False,
         'memory_update':False,'scope':'fixed-memory diagnostic; previous permission to write online memory unchanged',
         'source':'15 original completed training games only; exclude all earlier test feedback',
         'local_records':len(state['plans']),'whole_game_records':len(episodes),
         'whole_memory':'existing gpt-6.1-sol whole-game review + ordered source milestones; feature retrieval; no extra summarizer calls',
         'whole_retrieval':{'tactics_jaccard':.6,'phase_match':.2,'move_count_proximity':.1,'previous_state_jaccard':.1,'threshold':.60,'top_k':1},
         'candidate_policy':'preserve all3 base proposals; local may add2; whole adds no coordinates; fill to5',
         'local_policy':'same PlanMemoryStore and lesson metadata as previous online experiment; no simultaneous role-routing fix',
         'proposal':'cache memory-free call1 by exact system,user,schema; share actual proposal on identical positions',
         'tool_budget':{'base_max_nodes_per_candidate':16,'extra_nodes_per_candidate':112,'total_max_per_candidate':128,'target_plies':12,'candidate_limit':5},
         'opponent':{'engine':'same Rapfi classical','nodes':[16,32,64],'threads':1,
                     'binary_sha256':sha(ROOT/'reports/gomocup_memory_30_20261210/judge/pbrain-rapfi')},
         'difficulty':'prespecified weaker than previous128/512/2048 to reduce floor effect; no historical win-rate comparison',
         'opening_scope':'7 known configurations from6 original official openings; diagnostic not unseen or independent7openings',
         'order':'rotate arms by scenario; four game workers; global2 network requests',
         'terminal_rule':'real five-or-more or full board draw; provider errors remain incomplete',
         'hashes':{f:sha(OUT/f) for f in ['local_frozen.json','whole_frozen.json','empty_cases.json','schedule.json','runner_snapshot.py']}})
    print('Prepared 28 complete games; training-only59local/15whole memories',flush=True)


def setup():
    p=json.loads((OUT/'protocol.json').read_text())
    for name,h in p['hashes'].items():assert sha(OUT/name)==h,name
    for name,h in json.loads((OUT/'source_manifest.json').read_text()).items():assert sha(OUT/'snapshot'/name)==h,name
    sys.path.insert(0,str(OUT/'snapshot'))
    return p


def post(payload,request_id):
    from benchmarks.memory.online_sol import key
    slots=OUT/'connection_slots';slots.mkdir(exist_ok=True);handle=None
    while handle is None:
        for i in range(2):
            f=(slots/f'{i}.lock').open('a')
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);handle=f;break
            except BlockingIOError:f.close()
        if handle is None:time.sleep(.15)
    attempts=[];events=OUT/'request_events'/f'{request_id}.jsonl';events.parent.mkdir(exist_ok=True)
    def event(status,attempt):
        with events.open('a') as f:f.write(json.dumps({'time':now(),'status':status,'attempt':attempt})+'\n')
    try:
        for attempt in range(8):
            event('started',attempt+1)
            try:
                req=Request('https://llm-center.modelbest.co/v1/chat/completions',data=json.dumps(payload).encode(),
                            headers={'Authorization':'Bearer '+key(),'Content-Type':'application/json'})
                with urlopen(req,timeout=180) as r:result=json.load(r)
                event('completed',attempt+1);return result,attempts
            except HTTPError as e:
                attempts.append({'http_status':e.code});event('HTTP_'+str(e.code),attempt+1)
                if e.code not in [429,500,502,503,504] or attempt==7:raise RuntimeError('Provider HTTP '+str(e.code)) from None
            except (URLError,TimeoutError,OSError) as e:
                attempts.append({'error_type':type(e).__name__});event(type(e).__name__,attempt+1)
                if attempt==7:raise RuntimeError('Transport failure') from None
            time.sleep(min(45,5*2**attempt))
    finally:
        fcntl.flock(handle,fcntl.LOCK_UN);handle.close()


def client_class(protocol):
    from src.core.llm_client import LLMClient,extract_json_object
    class Client(LLMClient):
        def __init__(self,gid):
            super().__init__(api_key='transport-managed',model=protocol['model'],use_json_schema=False)
            self.calls=[];self.gid=gid
        def _request(self,system,user,schema):
            payload={'model':self.model,'messages':[{'role':'system','content':system},{'role':'user','content':user}],
                     'temperature':0,'thinking':{'type':'disabled'},'max_tokens':2400,
                     'response_format':{'type':'json_object'},'stream':False}
            raw,attempts=post(payload,self.gid+'_'+str(time.time_ns()))
            assert raw['model']==self.model
            return {'system':system,'user':user,'schema':schema,'reported_model':raw['model'],
                    'response_content':raw['choices'][0]['message'].get('content') or '',
                    'usage':raw['usage'],'prior_attempts':attempts,'finish_reason':raw['choices'][0].get('finish_reason'),
                    'thinking':'disabled'}
        def chat_json(self,system_prompt,user_prompt,schema=None,**kwargs):
            system=system_prompt+'\nThink concisely. Return the requested JSON answer; do not spend the entire token budget analyzing.'
            proposal='Task (Step 1 - Candidate Proposal)' in user_prompt
            if proposal:
                digest=hashlib.sha256(json.dumps([system,user_prompt,schema],sort_keys=True).encode()).hexdigest()
                path=OUT/'shared_proposals'/(digest+'.json');path.parent.mkdir(exist_ok=True)
                with path.with_suffix('.lock').open('a') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX)
                    if path.exists():
                        call=json.loads(path.read_text());assert call['system']==system and call['user']==user_prompt and call['schema']==schema
                        call={**call,'replayed_shared_proposal':True,'usage':{'prompt_tokens':0,'completion_tokens':0},'source_proposal_sha256':sha(path)}
                    else:
                        call=self._request(system,user_prompt,schema)
                        # Do not publish an unusable response as a reusable proposal.
                        extract_json_object(call['response_content']);dump(path,call)
                        call={**call,'replayed_shared_proposal':False,'source_proposal_sha256':sha(path)}
            else:call={**self._request(system,user_prompt,schema),'replayed_shared_proposal':False}
            self.calls.append(call)
            meta=self._record_usage(self.model,call['usage']['prompt_tokens'],call['usage']['completion_tokens'],len(call['prior_attempts']))
            meta['token_usage_estimated']=False
            return extract_json_object(call['response_content']),meta
    return Client


def play(index,arm):
    p=setup()
    from src.common.board_utils import FastBoard,xy,label
    from src.core.engine import GomokuHarnessEngine
    from src.memory.episodes import CombinedMemoryStore,LocalSummaryStore,WholeGameMemoryStore
    from benchmarks.memory.gomocup_external import Rapfi
    scenario=json.loads((OUT/'schedule.json').read_text())[index-1];gid=f'four_{index:02d}_{arm}';folder=OUT/'games'/gid
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if (folder/'game.json').exists():return
        local=LocalSummaryStore(OUT/'empty_cases.json',OUT/'local_frozen.json') if arm in ['local','both'] else None
        whole=WholeGameMemoryStore(OUT/'whole_frozen.json') if arm in ['whole','both'] else None
        store=CombinedMemoryStore(local,whole) if arm!='none' else None
        client=client_class(p)(gid)
        engine=GomokuHarnessEngine(client,memory_store=store,enable_memory=store is not None,enable_skills=False,
                                  sim_depth=3,preserve_memory_candidates=True,enable_forcing_proof=True,
                                  continuation_node_budget=112,continuation_max_plies=12)
        metadata={'game_id':gid,'arm':arm,'scenario':scenario,'started':now(),'protocol_sha256':sha(OUT/'protocol.json')}
        if not (folder/'start.json').exists():dump(folder/'start.json',metadata)
        else:metadata=json.loads((folder/'start.json').read_text());assert metadata['protocol_sha256']==sha(OUT/'protocol.json')
        board=FastBoard();moves=list(scenario['opening_moves']);turns=[]
        for m in moves:board.play_stone(xy(m))
        for path in sorted((folder/'turns').glob('*.json')):
            t=json.loads(path.read_text());assert t['ply']==len(moves)+1 and t['prefix_sha256']==hashlib.sha256(json.dumps(moves).encode()).hexdigest()
            board.play_stone(xy(t['move']));moves.append(t['move']);turns.append(t)
        while not board.is_ended():
            ply=len(moves)+1;row={'ply':ply,'side':board.now_playing,'prefix_sha256':hashlib.sha256(json.dumps(moves).encode()).hexdigest()}
            if board.now_playing==scenario['agent_side']:
                options=sorted(label((x,y)) for x in range(15) for y in range(15) if board.is_legal((x,y)))
                begin=len(client.calls)
                try:move,trace=engine.choose_move(board,options)
                except Exception as exc:
                    dump(folder/'errors'/f'{ply}_{time.time_ns()}.json',{'error_type':type(exc).__name__,'ply':ply,'calls':client.calls[begin:]})
                    raise
                assert not trace.active_skills and set(trace.baseline_candidates)<=set(trace.proposed_moves)
                if arm in ['none','whole']:assert not trace.memory_added_candidates
                row.update({'actor':'agent','move':move,'trace':trace.to_dict(),'calls':client.calls[begin:],
                            'memory_diagnostics':store.last_diagnostics if store is not None and not trace.fast_path else {}})
            else:
                ref=Rapfi().analyze(moves,nodes=scenario['opponent_nodes'],multipv=1,require_evaluation=False)
                move=ref['best_move'];row.update({'actor':'opponent','move':move,'reference':ref})
            assert board.is_legal(xy(move));board.play_stone(xy(move));moves.append(move);turns.append(row)
            dump(folder/'turns'/f'{ply:03d}.json',row)
            print(json.dumps({'game':gid,'ply':ply,'move':move,'actor':row['actor']}),flush=True)
        calls=[c for t in turns for c in t.get('calls',[])]
        result={**metadata,'moves':moves,'turns':turns,'total_moves':len(moves),'winner':board.winner,'finished':now(),
                'outcome':'win' if board.winner==scenario['agent_side'] else 'loss' if board.winner else 'draw',
                'logical_calls':len(calls),'actual_calls':sum(not c['replayed_shared_proposal'] for c in calls),
                'prompt_tokens':sum(c['usage']['prompt_tokens'] for c in calls),
                'completion_tokens':sum(c['usage']['completion_tokens'] for c in calls)}
        dump(folder/'game.json',result)
        print(json.dumps({'completed':gid,'outcome':result['outcome'],'moves':len(moves)}),flush=True)


def launch(index,arm):
    log=OUT/'runner_logs'/f'{index:02d}_{arm}.log';log.parent.mkdir(exist_ok=True)
    for attempt in range(3):
        with log.open('a') as f:
            result=subprocess.run([sys.executable,'-m','benchmarks.memory.four_way','play','--index',str(index),'--arm',arm],
                                  cwd=ROOT,stdout=f,stderr=f,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        if result.returncode==0:return
        if attempt<2:time.sleep(15*(attempt+1))
    raise RuntimeError('Worker failed: '+str(log.relative_to(OUT)))


def run():
    setup()
    with (OUT/'runner.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        tasks=[]
        for i in range(1,8):
            order=ARMS[(i-1)%4:]+ARMS[:(i-1)%4]
            tasks.extend((i,a) for a in order)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for f in as_completed([pool.submit(launch,*task) for task in tasks]):f.result()
        if not (OUT/'complete.json').exists():dump(OUT/'complete.json',{'finished':now(),'games':28})
        from benchmarks.memory.four_way_report import finalize
        finalize()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('mode',choices=['prepare','run','play','report'])
    parser.add_argument('--index',type=int);parser.add_argument('--arm',choices=ARMS);a=parser.parse_args()
    if a.mode=='prepare':prepare()
    elif a.mode=='run':run()
    elif a.mode=='play':play(a.index,a.arm)
    else:
        from benchmarks.memory.four_way_report import finalize
        finalize()
