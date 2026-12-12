"""15 new complete training games +30 online AB games, with6.1-sol reflection."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path
from urllib.error import HTTPError,URLError
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'reports/memory_sol61_8x_20261212'
OLD=ROOT/'reports/gomocup_memory_30_20261210'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as f:json.dump(obj,f,ensure_ascii=False,indent=2);f.write('\n')
def now():return datetime.now(timezone.utc).isoformat()
def key():return json.loads((Path.home()/'.claude/settings.json').read_text())['env']['ANTHROPIC_AUTH_TOKEN'].strip()


def post(endpoint,payload,timeout=180):
    import fcntl
    slots=OUT/'connection_slots';slots.mkdir(exist_ok=True)
    acquired=None
    while acquired is None:
        for i in range(2):
            handle=(slots/f'{i}.lock').open('a')
            try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB);acquired=handle;break
            except BlockingIOError:handle.close()
        if acquired is None:time.sleep(.25)
    try:return _post_locked(endpoint,payload,timeout)
    finally:
        fcntl.flock(acquired,fcntl.LOCK_UN);acquired.close()


def _post_locked(endpoint,payload,timeout=180):
    attempts=[]
    def event(status,attempt):
        path=OUT/'request_events'/f'{os.getpid()}.jsonl';path.parent.mkdir(exist_ok=True)
        with path.open('a') as f:f.write(json.dumps({'time':now(),'endpoint':endpoint,'model':payload['model'],'status':status,'attempt':attempt})+'\n')
    for i in range(8):
        event('started',i+1)
        try:
            req=Request('https://llm-center.modelbest.co/v1/'+endpoint,data=json.dumps(payload).encode(),
                        headers={'Authorization':'Bearer '+key(),'Content-Type':'application/json'})
            with urlopen(req,timeout=timeout) as r:result=json.load(r)
            event('completed',i+1)
            return result,attempts
        except HTTPError as e:
            attempts.append({'http_status':e.code})
            event('HTTP_'+str(e.code),i+1)
            if i==7 or e.code not in [429,500,502,503,504]:raise RuntimeError('Provider HTTP '+str(e.code)) from None
        except (URLError,TimeoutError,OSError) as e:
            attempts.append({'error_type':type(e).__name__})
            event(type(e).__name__,i+1)
            if i==7:raise RuntimeError('Transport failure') from None
        time.sleep(min(45,5*2**i))


def prepare():
    if (OUT/'protocol.json').exists():raise RuntimeError('Already prepared')
    from src.common.board_utils import FastBoard,xy,label
    from src.memory.symmetry_d4 import transform_local_coord
    source=OLD/'sources/openings_freestyle15_piskvork.txt'
    openings=[]
    for line in source.read_text().splitlines():
        ns=[int(x.strip()) for x in line.split(',') if x.strip()]
        openings.append(list(zip(ns[::2],ns[1::2])))
    schedules={}
    for phase in ['train','test']:
        games=[]
        for i in range(15):
            opening_id=(i%6)+(0 if phase=='train' else 6)
            transform=(i//6)%8
            moves=[]
            for x,y in openings[opening_id]:
                dx,dy=transform_local_coord(x,y,transform);moves.append(label((7+dx,7+dy)))
            b=FastBoard()
            for move in moves:
                assert not b.is_ended();b.play_stone(xy(move))
            assert not b.is_ended()
            games.append({'scenario_id':f'{phase}_{i+1:02d}','opening_id':opening_id,
                          'transform':transform,'opening_moves':moves,'agent_side':1 if i%2==0 else -1,
                          'opponent_nodes':[128,512,2048][i%3]})
        schedules[phase]=games
    dump(OUT/'schedule.json',schedules)
    dump(OUT/'empty_cases.json',{'version':1,'patch_size':9,'cases':[],'total_cases':0})
    dump(OUT/'memory_versions/v000.json',{'version':0,'plans':[],'summaries':[],'source_games':[],'summarizer':'gpt-6.1-sol'})
    import shutil
    shutil.copytree(ROOT/'src',OUT/'snapshot/src',ignore=shutil.ignore_patterns('__pycache__'))
    dump(OUT/'source_manifest.json',{str(p.relative_to(OUT/'snapshot')):sha(p) for p in sorted((OUT/'snapshot').rglob('*.py'))})
    with zipfile.ZipFile(OUT/'source.zip','x',compression=zipfile.ZIP_DEFLATED) as z:
        for p in (OUT/'snapshot').rglob('*.py'):z.write(p,str(p.relative_to(OUT/'snapshot')))
        z.write(Path(__file__),'benchmarks/memory/online_sol.py')
    dump(OUT/'protocol.json',{'created':now(),'mode':'complete_games_online_learning',
         'train_games':15,'test_games_total':30,'test_games_per_arm':15,'arms':['no_memory','memory'],
         'schedule_sha256':sha(OUT/'schedule.json'),'opening_source_sha256':sha(source),
         'train_opening_ids':list(range(6)),'test_opening_ids':list(range(6,12)),
         'agent_model':'deepseek-v4.1-flash-mb','thinking':'enabled','max_tokens_per_call':3200,
         'summarizer_model':'gpt-6.1-sol','summarizer_input':'only_this_completed_game_before_current_version',
         'skill':False,'tool_budget':{'candidate_limit':5,'shared3ply_nodes_max':16,
                                     'extra_nodes_per_candidate':112,'total_nodes_cap':128,
                                     'relative_to_original3ply_cap':8,'target_plies':12},
         'opponents':{'engine':'Rapfi classical model260809','nodes':[128,512,2048],'threads':1,
                      'binary_sha256':sha(OLD/'judge/pbrain-rapfi'),'config_sha256':sha(OLD/'judge/config.toml')},
         'memory':'fresh15games_only; old519and373kept_as_history_not_mixed',
         'write_policy':'after_each_training_and_each_memory_test_game; none_midgame; no_memory_test_games_never_ingested',
         'online_causality':'eachgame_reads_previous_version_only; preserves_all_versions; testorder_fixed',
         'outcome':'actual_five_or_more_or_full_board_draw; errors_are_incomplete_not_losses',
         'match_comparison':'same15opening_color_opponent_configurations; paired outcomes; no_holdout_learning_claim',
         'temperature':0,'training_agent_memory':True,'automatic_forcing_and_safety':True})
    print('PREPARED15training+30test',flush=True)


def setup():
    sys.path.insert(0,str(OUT/'snapshot'))
    p=json.loads((OUT/'protocol.json').read_text())
    assert sha(OUT/'schedule.json')==p['schedule_sha256']
    for rel,h in json.loads((OUT/'source_manifest.json').read_text()).items():assert sha(OUT/'snapshot'/rel)==h
    if (OUT/'runtime_amendment.json').exists():
        p['max_tokens_per_call']=json.loads((OUT/'runtime_amendment.json').read_text())['max_tokens_per_call']
    if (OUT/'thinking_budget_settings.json').exists():
        p.update(json.loads((OUT/'thinking_budget_settings.json').read_text()))
    return p


def play(phase,index,arm,version):
    import fcntl
    folder=OUT/'games'/f'{phase}_{index:02d}_{arm}'
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _play(phase,index,arm,version)


def _play(phase,index,arm,version):
    protocol=setup()
    from src.common.board_utils import FastBoard,xy,label
    from src.core.engine import GomokuHarnessEngine
    from src.core.llm_client import LLMClient,extract_json_object
    from src.memory.plans import PlanMemoryStore
    from benchmarks.memory.gomocup_external import Rapfi
    scenario=json.loads((OUT/'schedule.json').read_text())[phase][index-1]
    gid=f'{phase}_{index:02d}_{arm}';folder=OUT/'games'/gid
    final=folder/'game.json'
    if final.exists():print(json.dumps({'game':gid,'already_complete':True}));return
    folder.mkdir(parents=True,exist_ok=True)
    memory=OUT/'memory_versions'/f'v{version:03d}.json';memory_hash=sha(memory)
    metadata={'game_id':gid,'phase':phase,'arm':arm,'scenario':scenario,'memory_version':version if arm=='memory' else None,
              'memory_sha256':memory_hash if arm=='memory' else None,'started':now()}
    if not (folder/'start.json').exists():dump(folder/'start.json',metadata)
    else:assert json.loads((folder/'start.json').read_text())['memory_sha256']==metadata['memory_sha256']
    class Client(LLMClient):
        def __init__(self):
            super().__init__(base_url='https://llm-center.modelbest.co/v1',api_key=key(),model=protocol['agent_model'],use_json_schema=False)
            self.calls=[]
        def chat_json(self,system_prompt,user_prompt,schema=None,**kwargs):
            actual_system=system_prompt+'\nThink concisely. Return the requested JSON answer; do not spend the entire token budget analyzing.'
            started=time.perf_counter();payload={'model':self.model,'messages':[{'role':'system','content':actual_system},
                    {'role':'user','content':user_prompt}],'temperature':0,'thinking':{'type':protocol['thinking']},
                    'max_tokens':protocol['max_tokens_per_call'],'response_format':{'type':'json_object'},'stream':False}
            if protocol['thinking']=='enabled':
                payload['thinking']['budget_tokens']=protocol.get('reasoning_budget_tokens',2048)
                payload['reasoning_effort']=protocol.get('reasoning_effort','medium')
            result,attempts=post('chat/completions',payload)
            assert result.get('model')==self.model
            text=result['choices'][0]['message'].get('content') or '';usage=result['usage']
            self.calls.append({'system':actual_system,'user':user_prompt,'schema':schema,'response_content':text,
                               'reported_model':result['model'],'thinking':protocol['thinking'],'usage':usage,
                               'thinking_settings':payload['thinking'],'reasoning_effort':payload.get('reasoning_effort'),
                               'elapsed_ms':int((time.perf_counter()-started)*1000),'prior_attempts':attempts,
                               'finish_reason':result['choices'][0].get('finish_reason')})
            meta=self._record_usage(self.model,usage['prompt_tokens'],usage['completion_tokens'],len(attempts));meta['token_usage_estimated']=False
            body=extract_json_object(text)
            return body,meta
    class SolSummaryStore(PlanMemoryStore):
        def retrieve_verified(self,ctx):
            hint=super().retrieve_verified(ctx)
            by_id={p['plan_id']:p for p in self.plans}
            for plan in hint.plans:
                source=by_id[plan['plan_id']]
                # Free-form source reasoning can mention untransformed old
                # coordinates; retain it in provenance, not current-board advice.
                plan.update({'lesson':source.get('lesson',''),
                             'evidence_role':source.get('evidence_role'),'summarizer_model':source.get('summarizer_model')})
            return hint
    client=Client();store=SolSummaryStore(OUT/'empty_cases.json',memory) if arm=='memory' else None
    engine=GomokuHarnessEngine(client,memory_store=store,enable_memory=store is not None,enable_skills=False,
                 sim_depth=3,preserve_memory_candidates=True,enable_forcing_proof=True,
                 continuation_node_budget=112,continuation_max_plies=12)
    b=FastBoard();moves=list(scenario['opening_moves']);turns=[]
    for m in moves:b.play_stone(xy(m))
    # Per-turn checkpoints allow genuine resume, preserving earlier decisions.
    for path in sorted((folder/'turns').glob('*.json')):
        r=json.loads(path.read_text());assert r['ply']==len(moves)+1 and r['prefix_sha256']==hashlib.sha256(json.dumps(moves).encode()).hexdigest()
        b.play_stone(xy(r['move']));moves.append(r['move']);turns.append(r)
    while not b.is_ended():
        ply=len(moves)+1;path=folder/'turns'/f'{ply:03d}.json';prefix=list(moves);row={'ply':ply,'side':b.now_playing,'prefix_sha256':hashlib.sha256(json.dumps(prefix).encode()).hexdigest()}
        if b.now_playing==scenario['agent_side']:
            options=sorted(label((x,y)) for x in range(15) for y in range(15) if b.is_legal((x,y)))
            begin=len(client.calls)
            try:move,trace=engine.choose_move(b,options)
            except Exception as exc:
                dump(folder/'errors'/f'{ply:03d}_{time.time_ns()}.json',{'error':type(exc).__name__,'calls':client.calls[begin:],'ply':ply})
                raise
            assert not trace.active_skills and set(trace.baseline_candidates)<=set(trace.proposed_moves)
            row.update({'actor':'agent','move':move,'trace':trace.to_dict(),'calls':client.calls[begin:],
                        'memory_diagnostics':getattr(store,'last_diagnostics',{})})
        else:
            ref=Rapfi().analyze(moves,nodes=scenario['opponent_nodes'],multipv=1,require_evaluation=False)
            move=ref['best_move'];row.update({'actor':'opponent','move':move,'reference':ref})
        assert b.is_legal(xy(move));b.play_stone(xy(move));moves.append(move);dump(path,row);turns.append(row)
        print(json.dumps({'game':gid,'ply':ply,'actor':row['actor'],'move':move,'memory_version':version if arm=='memory' else None}),flush=True)
    assert sha(memory)==memory_hash
    result={**metadata,'moves':moves,'winner':b.winner,'agent_side':scenario['agent_side'],
            'outcome':'win' if b.winner==scenario['agent_side'] else 'loss' if b.winner else 'draw',
            'total_moves':len(moves),'turns':turns,'finished':now(),
            'actual_calls':sum(len(t.get('calls',[])) for t in turns),
            'prompt_tokens':sum(c['usage']['prompt_tokens'] for t in turns for c in t.get('calls',[])),
            'completion_tokens':sum(c['usage']['completion_tokens'] for t in turns for c in t.get('calls',[]))}
    dump(final,result);print(json.dumps({'completed':gid,'outcome':result['outcome'],'moves':len(moves),'calls':result['actual_calls']}),flush=True)


SOL_INSTRUCTIONS='''你是五子棋经验总结器。只总结输入这盘已完成真实对局，不允许使用其他测试题、未来对局或虚构变化。输出严格JSON：{"game_summary":"中文","lessons":[{"turn":整数,"first_move":"坐标","goal":"不含绝对坐标的可迁移中文目标","lesson":"不含绝对坐标的原则","failure_conditions":["条件"],"evidence_role":"observed_success|observed_failure|counterfactual_hypothesis","source_reason":"根据已提供工具事实的简短说明"}]}。
选2至4个有价值的agent决策回合，first_move必须来自该回合allowed_moves。实际落点是观察事实；其他候选只是反事实假设，不能写成真的成功经验。整盘胜负不证明某一步的好坏，不要因为输了就把所有动作写错。优先总结能在被阻挡后保留后续进攻的计划、选择性搜索失效的条件与明显数值推理错误。立即胜负无需总结。坐标只能放在first_move字段，文字目标和条件不要出现旧局绝对坐标。'''


def summarize(gid,version,reflect_only=False):
    import fcntl
    lockpath=OUT/'games'/gid/'reflection.lock'
    with lockpath.open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _summarize(gid,version,reflect_only)


def _summarize(gid,version,reflect_only=False):
    setup();folder=OUT/'games'/gid;game=json.loads((folder/'game.json').read_text());old=OUT/'memory_versions'/f'v{version:03d}.json'
    target=OUT/'memory_versions'/f'v{version+1:03d}.json'
    if target.exists() and not reflect_only:
        assert gid in json.loads(target.read_text())['source_games'];return
    from src.common.board_utils import FastBoard,xy
    from src.core.tools import simulate_candidates
    from src.memory.symmetry_d4 import canonicalize_patch,extract_patch,transform_local_coord
    decisions=[];allowed={}
    for row in game['turns']:
        if row['actor']!='agent' or row['trace'].get('fast_path'):continue
        tr=row['trace'];pool=list(dict.fromkeys(tr['proposed_moves']+[row['move']]))
        allowed[row['ply']]=pool
        compact={}
        for m,f in tr['simulation_table'].items():
            ext=f.get('extended_continuation',{})
            branches=sorted(f.get('reply_branches',[]),key=lambda b:b['bounded_value'])[:2]
            compact[m]={'score_delta':f.get('score_delta'),'opp_best_reply':f.get('opp_best_reply'),
                        'my_best_followup':f.get('my_best_followup'),'opp_immediate_wins':f.get('opp_immediate_wins'),
                        'worst_checked_branches':[{'opponent_reply':b['opponent_reply'],'my_best_followup':b['my_best_followup'],
                                                   'bounded_value':b['bounded_value'],'opponent_wins':b['opponent_wins'],
                                                   'opponent_unstoppable':b['opponent_unstoppable']} for b in branches],
                        'extended_check':{k:ext.get(k) for k in ['value','line','completed_total_plies','budget_exhausted']}}
        decisions.append({'turn':row['ply'],'actual_move':row['move'],'allowed_moves':pool,
                          'actual_following_moves':game['moves'][row['ply']-1:row['ply']+4],
                          'analysis':tr['rationale'],'phase':tr['phase'],
                          'candidate_evidence':compact})
    # Retain all move history; give reflection the6 most informative non-fast
    # decisions, selected from tactical score deterioration, never test outcomes.
    if len(decisions)>6:
        decisions=sorted(decisions,key=lambda d:(min((f.get('score_delta') or 0) for f in d['candidate_evidence'].values()),d['turn']))[:6]
        decisions.sort(key=lambda d:d['turn'])
    payload_input={'game_id':gid,'moves':game['moves'],'agent_side':game['agent_side'],'winner':game['winner'],
                   'outcome':game['outcome'],'agent_decisions':decisions}
    prompt=json.dumps(payload_input,ensure_ascii=False)
    if not (folder/'sol61_summary_input.json').exists():
        dump(folder/'sol61_summary_input.json',{'instructions':SOL_INSTRUCTIONS,'input':payload_input,
                                              'input_sha256':hashlib.sha256(prompt.encode()).hexdigest()})
    request={'model':'gpt-6.1-sol','instructions':SOL_INSTRUCTIONS,'input':prompt,
             'reasoning':{'effort':'medium'},'max_output_tokens':8000,'stream':False}
    rawpath=folder/'sol61_summary_response.json'
    if rawpath.exists():raw=json.loads(rawpath.read_text())
    else:
        raw,attempts=post('responses',request,timeout=240)
        assert raw.get('model')=='gpt-6.1-sol'
        dump(rawpath,{'model':raw['model'],'output':raw['output'],'usage':raw.get('usage'),
                      'status':raw.get('status'),'attempts':attempts,'input_sha256':hashlib.sha256(prompt.encode()).hexdigest()})
        raw=json.loads(rawpath.read_text())
    if reflect_only:
        print(json.dumps({'reflection_cached':gid,'model':raw['model']}),flush=True)
        return
    text=''.join(c.get('text','') for item in raw['output'] if item.get('type')=='message' for c in item.get('content',[]) if c.get('type')=='output_text')
    from src.core.llm_client import extract_json_object
    reflection=extract_json_object(text);validated=[];rejected=[]
    import re
    for i,lesson in enumerate(reflection.get('lessons',[])[:4]):
        turn=lesson.get('turn');move=lesson.get('first_move')
        if turn not in allowed or move not in allowed[turn]:rejected.append({'index':i,'reason':'turn_or_move_not_in_provided_evidence'});continue
        if lesson.get('evidence_role') not in ['observed_success','observed_failure','counterfactual_hypothesis']:rejected.append({'index':i,'reason':'invalid_evidence_role'});continue
        is_actual=game['moves'][turn-1]==move
        if not is_actual:lesson['evidence_role']='counterfactual_hypothesis'
        prose=' '.join(str(lesson.get(k,'')) for k in ['goal','lesson','failure_conditions'])
        if re.search(r'(?<![A-Za-z0-9])[A-O](?:1[0-5]|[1-9])(?![A-Za-z0-9])',prose):rejected.append({'index':i,'reason':'stale_absolute_coordinates_in_rule'});continue
        b=FastBoard()
        for m in game['moves'][:turn-1]:b.play_stone(xy(m))
        focus=b.moves[-1];canon,t=canonicalize_patch(extract_patch(b.board,focus,b.now_playing,9))
        def local(m):
            if not m:return None
            x,y=xy(m);return transform_local_coord(x-focus[0],y-focus[1],t)
        facts=simulate_candidates(b,[move],depth=3,include_branches=True)[move]
        branches=[{'opponent_local':local(r['opponent_reply']),'followup_local':local(r['my_best_followup']),
                   'kind':'verified_legal_bounded_counterfactual_3ply','score_after_followup':r['score_after_followup'],
                   'opponent_wins':r['opponent_wins'],'opponent_unstoppable':r['opponent_unstoppable']} for r in facts.get('reply_branches',[])]
        if is_actual and len(game['moves'])>turn+1:
            branches.insert(0,{'opponent_local':local(game['moves'][turn]),'followup_local':local(game['moves'][turn+1]),'kind':'observed_actual_continuation'})
        role=lesson['evidence_role']
        plan={'plan_id':f'sol61_{gid}_t{turn}_{i}','game_id':gid,'turn':turn,'side':b.now_playing,'canonical_key':canon,
              'patch_size':9,'first_local':local(move),'tags':[],
              'source_outcome':'eventual_source_loss' if role=='observed_failure' else 'counterfactual_recovery_hypothesis' if not is_actual else 'observed_plan_not_causal_win_proof',
              'actual_game_outcome':game['outcome'],'evidence_role':role,'summarizer_model':'gpt-6.1-sol',
              'evidence_type':'sol61_summary_of_recorded_game_plus_separately_labeled_3ply_checks',
              'goal':lesson['goal'],'lesson':lesson['lesson'],'branches':branches,
              'failure_conditions':lesson['failure_conditions'],'source_reason':lesson['source_reason'],
              'causal_status':'summary_hypothesis_not_expert_label','source_actual_line':game['moves'][turn-1:turn+4]}
        validated.append(plan)
    state=json.loads(old.read_text());assert gid not in state['source_games']
    state['version']=version+1;state['source_games'].append(gid);state['plans']+=validated
    state['summaries'].append({'game_id':gid,'summary':reflection.get('game_summary',''),'new_plans':len(validated),
                               'rejected':rejected,'summarizer_model':raw['model'],'reflection_sha256':sha(rawpath)})
    state['parent_sha256']=sha(old);state['created']=now();dump(target,state)
    dump(folder/'memory_update.json',{'before':version,'after':version+1,'plans_added':len(validated),
                                     'rejected':rejected,'after_sha256':sha(target),'summarizer':'gpt-6.1-sol'})
    print(json.dumps({'summarized':gid,'version':version+1,'new_plans':len(validated),'total_plans':len(state['plans'])}),flush=True)


def launch(mode,**args):
    command=[sys.executable,'-m','benchmarks.memory.online_sol',mode]
    for k,v in args.items():command+=['--'+k.replace('_','-'),str(v)]
    log=OUT/'runner_logs'/('_'.join(str(v) for v in [mode,*args.values()])+'.log');log.parent.mkdir(exist_ok=True)
    for attempt in range(3):
        with log.open('a') as f:r=subprocess.run(command,cwd=ROOT,stdout=f,stderr=f,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        if r.returncode==0:return
        if attempt<2:time.sleep(15*(attempt+1))
    raise RuntimeError('Worker failed; see '+str(log.relative_to(OUT)))


def run():
    # Baseline games cannot contaminate online training or Memory evaluation.
    with ThreadPoolExecutor(max_workers=3) as pool:
        baseline=pool.submit(run_baseline)
        version=0
        for i in range(1,16):
            launch('play',phase='train',index=i,arm='memory',version=version)
            launch('summarize',game_id=f'train_{i:02d}_memory',version=version)
            version+=1;print('TRAIN_COMPLETE',i,'version',version,flush=True)
        for i in range(1,16):
            launch('play',phase='test',index=i,arm='memory',version=version)
            launch('summarize',game_id=f'test_{i:02d}_memory',version=version)
            version+=1;print('ONLINE_TEST_COMPLETE',i,'version',version,flush=True)
        baseline.result()
    dump(OUT/'complete.json',{'finished':now(),'train_games':15,'test_games':30,'final_memory_version':30})


def run_parallel():
    """Independent training rollout, followed by causally versioned online workers."""
    # The schedule and all opening/opponent settings remain frozen. Every game
    # acquires a file lock and resumes only its own saved legal history.
    with ThreadPoolExecutor(max_workers=2) as outer:
        baseline=outer.submit(run_baseline)
        with ThreadPoolExecutor(max_workers=4) as train_pool:
            training=[train_pool.submit(launch,'play',phase='train',index=i,arm='memory',version=0) for i in range(1,16)]
            for future in as_completed(training):future.result()
        versions=sorted((OUT/'memory_versions').glob('v*.json'))
        latest=json.loads(versions[-1].read_text());version=latest['version']
        for i in range(1,16):
            if f'train_{i:02d}_memory' in latest['source_games']:
                continue
            launch('summarize',game_id=f'train_{i:02d}_memory',version=version)
            version+=1;print('TRAIN_SUMMARY_COMPLETE',i,'version',version,flush=True)
            latest=json.loads((OUT/'memory_versions'/f'v{version:03d}.json').read_text())
        with ThreadPoolExecutor(max_workers=3) as test_pool:
            active={};next_index=1
            while next_index<=15 and len(active)<3:
                if f'test_{next_index:02d}_memory' in latest['source_games']:
                    next_index+=1;continue
                future=test_pool.submit(launch,'play',phase='test',index=next_index,arm='memory',version=version)
                active[future]=next_index;next_index+=1
            while active:
                future=next(as_completed(active));i=active.pop(future);future.result()
                launch('summarize',game_id=f'test_{i:02d}_memory',version=version)
                version+=1;print('ONLINE_TEST_COMPLETE',i,'version',version,flush=True)
                if next_index<=15:
                    while next_index<=15 and f'test_{next_index:02d}_memory' in latest['source_games']:
                        next_index+=1
                    if next_index>15:continue
                    future=test_pool.submit(launch,'play',phase='test',index=next_index,arm='memory',version=version)
                    active[future]=next_index;next_index+=1
        baseline.result()
    dump(OUT/'complete.json',{'finished':now(),'train_games':15,'test_games':30,'final_memory_version':version,'schedule':'parallel_training_then_online3workers'})
    from benchmarks.memory.online_finish import main as finish_report
    finish_report()


def run_baseline():
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(launch,'play',phase='test',index=i,arm='no_memory',version=0) for i in range(1,16)]
        for f in as_completed(futures):f.result()


def prefetch_reflections():
    for i in range(1,16):
        gid=f'train_{i:02d}_memory'
        while not (OUT/'games'/gid/'game.json').exists():time.sleep(5)
        if (OUT/'games'/gid/'sol61_summary_response.json').exists():continue
        launch('reflect',game_id=gid,version=0)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['prepare','run','run-parallel','play','summarize','reflect','prefetch']);p.add_argument('--phase',choices=['train','test']);p.add_argument('--index',type=int);p.add_argument('--arm',choices=['no_memory','memory']);p.add_argument('--version',type=int,default=0);p.add_argument('--game-id');a=p.parse_args()
    if a.mode=='prepare':prepare()
    elif a.mode=='run':run()
    elif a.mode=='run-parallel':run_parallel()
    elif a.mode=='play':play(a.phase,a.index,a.arm,a.version)
    elif a.mode=='prefetch':prefetch_reflections()
    else:summarize(a.game_id,a.version,reflect_only=a.mode=='reflect')
