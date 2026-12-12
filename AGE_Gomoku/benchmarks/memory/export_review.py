"""Export compact, credential-free evidence for GitHub; no network/model calls.

Original experiment files are read only. Exported records omit request bodies,
provider metadata, internal reasoning and machine-specific paths. Their source
hashes identify the original local files; export hashes verify this package.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[2]
REPORTS=ROOT/'reports'
DEST=ROOT.parent/'docs/results'
EXPERIMENTS={
    'skill30':'memory_initial_final_30_20261210',
    'no_skill30':'memory_no_skill_30_20261210',
    'initial_without_memory30':'memory_initial_no_memory_30_20261210',
    'gomocup30':'gomocup_memory_30_20261210',
    'plan_search30':'gomocup_plan_memory_30_20261211',
    'online45':'memory_sol61_8x_20261212',
    'four_way_low_nodes':'memory_four_way_20261212',
    'four_way_calibrated':'memory_calibrated_four_way_20261212',
    'calibration':'opponent_calibration_20261212',
}
SUMMARY_NAMES=['summary.json','summary_deep.json','comparison.json','final_results.json',
               'protocol.json','extended_protocol.json','schedule.json','quality_results.json','selection.json',
               'runtime_amendment.json','thinking_budget_settings.json','parallel_schedule_amendment.json',
               'reflection_input_policy.json']
PATH_RE=re.compile(r'/(?:Users|user|home)/[^\s\"\'<>，。；：）)]+')
SECRET_RE=re.compile(r'\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:Bearer\s+)(?!\[)[A-Za-z0-9._+/=-]{12,}')


def digest(data):return hashlib.sha256(data).hexdigest()
def clean(value):
    if isinstance(value,dict):return {k:clean(v) for k,v in value.items()}
    if isinstance(value,list):return [clean(v) for v in value]
    if isinstance(value,str):
        value=PATH_RE.sub('[LOCAL_PATH]',value)
        if SECRET_RE.search(value):raise ValueError('Credential-like value in export; no value printed')
    return value


def compact_game(game):
    rows=[]
    for t in game['turns']:
        row={k:t[k] for k in ['ply','actor','move','side']}
        if t['actor']=='agent':
            tr=t['trace']
            row['trace']={k:tr.get(k) for k in ['rationale','fast_path','phase','memory_hits',
                'baseline_candidates','proposed_moves','memory_added_candidates','simulation_budget']}
            row['simulation']={m:{'score_after_my_move':f.get('score_after_my_move'),
                 'score_after_opp_reply':f.get('score_after_opp_reply'),'score_delta':f.get('score_delta'),
                 'opponent_reply':f.get('opp_best_reply'),'followup':f.get('my_best_followup'),
                 'extended_value':f.get('extended_continuation',{}).get('value'),
                 'completed_plies':f.get('extended_continuation',{}).get('completed_total_plies')}
                 for m,f in tr.get('simulation_table',{}).items()}
        else:
            ref=t['reference'];row['search_contract']=ref.get('search_contract')
            row['opponent_depths']=[pv.get('depth') for pv in ref.get('lines',[])]
        rows.append(row)
    return {k:game[k] for k in ['game_id','arm','scenario','outcome','moves','total_moves']}|{'turns':rows}


def export():
    sources=[];written=[]
    def write(rel,payload,source=None):
        content=(json.dumps(clean(payload),ensure_ascii=False,indent=2)+'\n').encode()
        dest=DEST/rel;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(content)
        item={'export':str(rel),'export_sha256':digest(content),'bytes':len(content)}
        if source is not None:
            item.update({'source':str(source.relative_to(ROOT.parent)),
                         'source_sha256':digest(source.read_bytes())})
        written.append(item)
    for eid,folder in EXPERIMENTS.items():
        base=REPORTS/folder
        for name in SUMMARY_NAMES:
            p=base/name
            if p.exists():write(Path(eid)/name,json.loads(p.read_text()),p)
        games=[]
        for p in sorted((base/'games').glob('*/game.json')):
            g=json.loads(p.read_text());games.append(compact_game(g))
            sources.append({'experiment':eid,'game_id':g['game_id'],
                            'source':str(p.relative_to(ROOT.parent)),'source_sha256':digest(p.read_bytes())})
        if games:write(Path(eid)/'games_compact.json',{'games':games,'omitted':'full prompts, provider responses, request IDs and full simulation trees'})
    stages=[]
    for p in sorted((REPORTS/'memory_iteration_20261210/runs').glob('*/result.json')):
        s=json.loads(p.read_text());stages.append({'stage':s['stage'],'summary':s['summary'],
                    'memory_enabled':s['memory_enabled'],'source_sha256':digest(p.read_bytes())})
    write(Path('development5.json'),{'scope':'reused development questions, Skill enabled, not heldout','stages':stages})
    memories={
        'training_v015.json':REPORTS/'memory_sol61_8x_20261212/memory_versions/v015.json',
        'online_v030.json':REPORTS/'memory_sol61_8x_20261212/memory_versions/v030.json',
        'whole_training15.json':REPORTS/'memory_calibrated_four_way_20261212/whole_frozen.json',
        'legacy_plans373.json':REPORTS/'gomocup_plan_memory_30_20261211/plans_frozen.json',
    }
    for name,p in memories.items():write(Path('memories')/name,json.loads(p.read_text()),p)
    for eid,name,source in [
        ('four_way_calibrated','same_prompt_case01.json',REPORTS/'memory_calibrated_four_way_20261212/config01_comparison.json'),
        ('four_way_calibrated','same_prompt_case07.json',REPORTS/'memory_calibrated_four_way_20261212/config07_comparison.json'),
    ]:
        raw=json.loads(source.read_text());records={}
        for arm,entry in raw['records'].items():
            t=entry.get('turn',entry);calls=t['calls']
            records[arm]={'move':t['move'],'rationale':t['trace']['rationale'],
                'memory_ids':t['trace']['memory_hits'],'candidates':t['trace']['proposed_moves'],
                'final_system_sha256':digest(calls[-1]['system'].encode()),
                'final_user_sha256':digest(calls[-1]['user'].encode())}
        write(Path(eid)/name,{'checks':raw['checks'],'records':records,
                           'scope':'hashes refer to original full strings; prompts omitted, public rationale retained'},source)
    write(Path('calibration')/'pilot_games_compact.json',{'games':[compact_game(json.loads(p.read_text()))
         for p in sorted((REPORTS/'opponent_calibration_20261212/pilot_depth1/games').glob('*/game.json'))]})
    write(Path('source_games.json'),{'sources':sources})
    # Counts in this index are checked against per-game records by --verify.
    index={'status':'completed historical experiments','metric_warning':'puzzle accuracy, engine near-optimal counts and full-game outcomes are different metrics',
           'experiments':EXPERIMENTS,'games':{},'local_paths_removed':True,
           'original_archives_included':False,'live_model_calls_required_to_view':False}
    for eid in ['online45','four_way_low_nodes','four_way_calibrated']:
        gs=json.loads((DEST/eid/'games_compact.json').read_text())['games']
        index['games'][eid]={'count':len(gs),'outcomes':{a:dict(Counter(g['outcome'] for g in gs if g['arm']==a)) for a in sorted({g['arm'] for g in gs})}}
    write(Path('index.json'),index)
    render_replay()
    replay=DEST/'replay.html'
    written.append({'export':'replay.html','export_sha256':digest(replay.read_bytes()),'bytes':replay.stat().st_size})
    (DEST/'manifest.json').write_text(json.dumps({'format_version':1,'files':written,
        'source_hash_scope':'Original local files are not bundled; export hashes validate committed data. Source hashes are provenance identifiers, not downloadable artifacts.',
        'transform':'remove machine absolute paths, compact games, omit complete request bodies and internal/provider records'},ensure_ascii=False,indent=2)+'\n')
    verify()


def verify():
    manifest=json.loads((DEST/'manifest.json').read_text())
    for f in manifest['files']:
        p=DEST/f['export'];data=p.read_bytes();assert digest(data)==f['export_sha256'],f['export']
        assert not SECRET_RE.search(data.decode()),f['export']
        assert not PATH_RE.search(data.decode()),f['export']
    from src.common.board_utils import FastBoard,xy
    total=0
    for eid in ['online45','four_way_low_nodes','four_way_calibrated']:
        games=json.loads((DEST/eid/'games_compact.json').read_text())['games']
        expected=45 if eid=='online45' else 28;assert len(games)==expected
        for g in games:
            b=FastBoard()
            for move in g['moves']:
                assert not b.is_ended();b.play_stone(xy(move))
            assert b.is_ended();side=g['scenario']['agent_side']
            assert g['outcome']==('win' if b.winner==side else 'loss' if b.winner else 'draw')
        if eid.startswith('four_way'):
            result=json.loads((DEST/eid/'final_results.json').read_text())
            for arm,group in result['groups'].items():
                actual=Counter(g['outcome'] for g in games if g['arm']==arm)
                assert dict(actual)==group['outcomes'];assert sum(actual.values())==7
        total+=len(games)
    for name,count in [('training_v015.json',59),('online_v030.json',118),('legacy_plans373.json',373)]:
        assert len(json.loads((DEST/'memories'/name).read_text())['plans'])==count
    assert len(json.loads((DEST/'memories/whole_training15.json').read_text())['episodes'])==15
    for name in ['same_prompt_case01.json','same_prompt_case07.json']:
        r=json.loads((DEST/'four_way_calibrated'/name).read_text());assert all(r['checks'].values())
        records=list(r['records'].values())
        assert len({x['final_user_sha256'] for x in records})==1
        assert len({x['final_system_sha256'] for x in records})==1
        assert len({x['move'] for x in records})==2
    pilots=json.loads((DEST/'calibration/pilot_games_compact.json').read_text())['games']
    assert len(pilots)==3
    for g in pilots:
        b=FastBoard()
        for move in g['moves']:
            assert not b.is_ended();b.play_stone(xy(move))
        assert b.is_ended()
        assert g['outcome']==('win' if b.winner==g['scenario']['agent_side'] else 'loss' if b.winner else 'draw')
    calibrated=json.loads((DEST/'four_way_calibrated/games_compact.json').read_text())['games']
    opponent=[t for g in calibrated for t in g['turns'] if t['actor']=='opponent']
    assert len(opponent)==496
    assert all(t['search_contract']['validated'] and t['search_contract']['node_cutoff'] is False
               and max(t['opponent_depths'],default=0)>=1 for t in opponent)
    print(f'Export verified: {len(manifest["files"])} files, {total}+{len(pilots)} games replayed; 496 valid opponent replies; no new model calls.')


def render_replay():
    packed={}
    for eid in ['online45','four_way_low_nodes','four_way_calibrated']:
        packed[eid]=json.loads((DEST/eid/'games_compact.json').read_text())['games']
    packed['calibration']=json.loads((DEST/'calibration/pilot_games_compact.json').read_text())['games']
    template=Path(__file__).with_name('dashboard_assets')/'review_replay.html'
    data=json.dumps(packed,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    (DEST/'replay.html').write_text(template.read_text().replace('__REVIEW_DATA__',data))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--verify',action='store_true')
    args=parser.parse_args();verify() if args.verify else export()
