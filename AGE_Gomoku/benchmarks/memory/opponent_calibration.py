"""Calibrate valid fixed-depth Rapfi before freezing a separate four-arm run."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from benchmarks.memory.four_way import ROOT,PREVIOUS,dump,sha,now
from benchmarks.memory.gomocup_external import Rapfi

CAL=ROOT/'reports/opponent_calibration_20261212'
MAIN=ROOT/'reports/memory_calibrated_four_way_20261212'
OLD=ROOT/'reports/memory_four_way_20261212'


def searched_reply(moves,depth):
    """Fail closed: never accept a depth-zero or unscored default response."""
    ref=Rapfi().analyze(moves,nodes=0,multipv=1,max_depth=depth,start_depth=1,require_evaluation=False)
    valid=[r for r in ref['lines'] if r.get('depth',0)>=depth and 'eval' in r
           and r.get('bestline') and r['bestline'][0]==ref['best_move']]
    mode='completed_fixed_depth'
    if not valid:
        # Engines may bypass search for an actual immediate mate. Verify on the
        # board rather than accepting an unexamined special-case response.
        from src.common.board_utils import FastBoard,xy
        b=FastBoard()
        for m in moves:b.play_stone(xy(m))
        side=b.now_playing;b.play_stone(xy(ref['best_move']))
        if not b.is_ended() or b.winner!=side:
            raise RuntimeError('Opponent did not complete required search')
        mode='independently_verified_immediate_win'
    ref['search_contract']={'requested_depth':depth,'node_cutoff':False,'start_depth':1,
                            'accepted_as':mode,'validated':True}
    return ref


def quality():
    CAL.mkdir(exist_ok=True)
    if not (CAL/'protocol.json').exists():
        dump(CAL/'protocol.json',{'created':now(),'source':'training games only; no new formal four-arm results',
             'settings':[1,2,3],'nodes':0,'start_depth':1,'quality_requirement':'completed requested depth and scored PV matching move, or independently verified immediate win',
             'pilot_rule':'depth1 first3 training configurations; prefer baseline score in[1/3,2/3]; if3wins raise depth, if0wins use validated depth1 and disclose floor; no weaken by depth0',
             'formal_games':28,'formal_memory':'same v015 59local/15whole; fixed across arms'})
    positions=[]
    for i in range(1,16):
        g=json.loads((PREVIOUS/'games'/f'train_{i:02d}_memory'/'game.json').read_text())
        # Select opening and midgame prefixes by length, before seeing scores.
        for n in [len(g['scenario']['opening_moves']),min(16,len(g['moves'])-1)]:
            if not any(p['moves']==g['moves'][:n] for p in positions):
                positions.append({'id':f'train_{i:02d}_ply{n}','moves':g['moves'][:n]})
    def check(task):
        p,d=task;path=CAL/'quality'/f'{p["id"]}_depth{d}.json'
        if not path.exists():
            ref=searched_reply(p['moves'],d)
            dump(path,{'position':p,'depth':d,'reference':ref})
        return json.loads(path.read_text())
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(check,[(p,d) for p in positions for d in [1,2,3]]))
    summary={'positions':len(positions),'calls':len(rows),'by_depth':{}}
    for d in [1,2,3]:
        subset=[r for r in rows if r['depth']==d]
        summary['by_depth'][str(d)]={'calls':len(subset),'valid':sum(r['reference']['search_contract']['validated'] for r in subset),
              'nodes_min':min(r['reference']['lines'][0].get('totalnodes',0) for r in subset if r['reference']['lines']),
              'nodes_max':max(r['reference']['lines'][0].get('totalnodes',0) for r in subset if r['reference']['lines'])}
    if not (CAL/'quality_results.json').exists():dump(CAL/'quality_results.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return summary


def pilot(depth):
    folder=CAL/f'pilot_depth{depth}'
    if not (folder/'protocol.json').exists():
        folder.mkdir(exist_ok=True)
        for name in ['local_frozen.json','whole_frozen.json','empty_cases.json']:
            shutil.copyfile(OLD/name,folder/name)
        scenarios=json.loads((PREVIOUS/'schedule.json').read_text())['train'][:3]
        for i,s in enumerate(scenarios):
            s.update({'scenario_id':f'cal_train_{i+1:02d}','opponent_depth':depth,'opponent_nodes':0})
        dump(folder/'schedule.json',scenarios)
        shutil.copytree(ROOT/'src',folder/'snapshot/src',ignore=shutil.ignore_patterns('__pycache__'))
        dump(folder/'source_manifest.json',{str(p.relative_to(folder/'snapshot')):sha(p) for p in sorted((folder/'snapshot').rglob('*.py'))})
        dump(folder/'protocol.json',{'created':now(),'model':'deepseek-v4.1-flash-mb','thinking':'disabled','max_tokens':2400,
                                    'calibration_only':True,'arm':'none','depth':depth,
                                    'hashes':{f:sha(folder/f) for f in ['local_frozen.json','whole_frozen.json','empty_cases.json','schedule.json']}})
    def play(i):
        path=folder/'games'/f'four_{i:02d}_none'/'game.json'
        if path.exists():return json.loads(path.read_text())
        log=folder/f'pilot_{i}.log'
        with log.open('a') as f:
            r=subprocess.run([sys.executable,'-m','benchmarks.memory.calibrated_four_way','play','--index',str(i),'--arm','none'],
                 cwd=ROOT,stdout=f,stderr=f,env={**os.environ,'GOMOKU_CALIBRATED_OUT':str(folder),'PYTHONDONTWRITEBYTECODE':'1'})
        if r.returncode:raise RuntimeError('Pilot failed: '+str(log))
        return json.loads(path.read_text())
    with ThreadPoolExecutor(max_workers=3) as pool:games=list(pool.map(play,range(1,4)))
    outcomes=Counter(g['outcome'] for g in games)
    result={'depth':depth,'completed':3,'outcomes':dict(outcomes),'baseline_score':outcomes['win']+.5*outcomes['draw'],
            'source':'first3trainingconfigurations; calibration only, not formal test'}
    if not (folder/'results.json').exists():dump(folder/'results.json',result)
    print(json.dumps(result,ensure_ascii=False),flush=True)
    return result


def select():
    quality()
    if (CAL/'selection.json').exists():return json.loads((CAL/'selection.json').read_text())
    results=[];chosen=1
    for depth in [1,2,3]:
        r=pilot(depth);results.append(r);chosen=depth
        if r['baseline_score']<3:break
    choice={'created':now(),'selected_depth':chosen,'pilot_results':results,
            'intermediate_difficulty_observed':1<=results[-1]['baseline_score']<=2,
            'nodes':0,'start_depth':1,'no_depth0_fallback':True,
            'rule':'raise fixed depth only after3/3 baseline wins; stop at first non-ceiling depth, at most3',
            'limits':'3 training configurations give noisy calibration; formal results never choose difficulty'}
    dump(CAL/'selection.json',choice);return choice


def prepare_main():
    if (MAIN/'protocol.json').exists():raise RuntimeError('Already prepared')
    choice=json.loads((CAL/'selection.json').read_text())
    MAIN.mkdir(exist_ok=True)
    for name in ['local_frozen.json','whole_frozen.json','empty_cases.json']:
        shutil.copyfile(OLD/name,MAIN/name)
    scenarios=json.loads((PREVIOUS/'schedule.json').read_text())['test'][:7]
    for i,s in enumerate(scenarios):
        s.update({'scenario_id':f'calibrated_{i+1:02d}','opponent_nodes':0,'opponent_depth':choice['selected_depth']})
    dump(MAIN/'schedule.json',scenarios)
    shutil.copytree(ROOT/'src',MAIN/'snapshot/src',ignore=shutil.ignore_patterns('__pycache__'))
    dump(MAIN/'source_manifest.json',{str(p.relative_to(MAIN/'snapshot')):sha(p) for p in sorted((MAIN/'snapshot').rglob('*.py'))})
    shutil.copyfile(Path(__file__).with_name('calibrated_four_way.py'),MAIN/'runner_snapshot.py')
    shutil.copyfile(Path(__file__),MAIN/'calibration_snapshot.py')
    shutil.copyfile(Path(__file__).with_name('gomocup_external.py'),MAIN/'engine_adapter_snapshot.py')
    protocol=json.loads((OLD/'protocol.json').read_text())
    protocol.update({'created':now(),'opponent':{'engine':'same Rapfi classical','max_depth':choice['selected_depth'],'start_depth':1,'nodes':0,
                       'search_validation':'completed requested depth + scored PV matching final move OR verified immediate win',
                       'binary_sha256':sha(ROOT/'reports/gomocup_memory_30_20261210/judge/pbrain-rapfi')},
                     'difficulty':'selected using separate training-only baseline pilots; all formal configurations share selected depth',
                     'calibration_selection_sha256':sha(CAL/'selection.json'),
                     'hashes':{f:sha(MAIN/f) for f in ['local_frozen.json','whole_frozen.json','empty_cases.json','schedule.json','runner_snapshot.py','calibration_snapshot.py','engine_adapter_snapshot.py']}})
    dump(MAIN/'protocol.json',protocol)
    print('Prepared calibrated28games, fixed depth',choice['selected_depth'],flush=True)


def main():
    choice=select();print(json.dumps(choice,ensure_ascii=False),flush=True)
    if not (MAIN/'protocol.json').exists():prepare_main()
    with (MAIN/'run.log').open('a') as f:
        r=subprocess.run([sys.executable,'-u','-m','benchmarks.memory.calibrated_four_way','run'],cwd=ROOT,stdout=f,stderr=f)
    if r.returncode:raise RuntimeError('Formal run failed; inspect '+str(MAIN/'run.log'))


if __name__=='__main__':main()
