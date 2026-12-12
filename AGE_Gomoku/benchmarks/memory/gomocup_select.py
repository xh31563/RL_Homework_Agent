"""Freeze <=30 real Gomocup positions before looking at either LLM arm."""
from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path

from benchmarks.memory.gomocup_external import OUT, ROOT, Rapfi, canon, sha, source_games, write_new
from benchmarks.memory.audit_questions import gaps, pos, vcf
from src.common.board_utils import FastBoard, xy

SEED = 'gomocup-independent-memory-20261210'
STRATA = {'clear_choice': '窄选择攻防', 'contested': '多候选攻防', 'balanced': '接近均势的中盘'}


def ranking(text):
    return hashlib.sha256((SEED + ':' + text).encode()).hexdigest()


def protected_positions():
    protected = set()
    for p in [ROOT/'reports/memory_iteration_20261210/training_games.json',
              ROOT/'reports/memory_iteration_20261210/experience_scaling/games_100/training_games.json']:
        for game in json.loads(p.read_text())['records']:
            for i in range(10, len(game['moves'])+1):
                protected.add(canon(game['moves'][:i]))
    for p in (ROOT/'benchmarks/puzzles').glob('puzzles_v*.json'):
        for q in json.loads(p.read_text())['puzzles']:
            protected.add(canon(q['moves']))
    return protected


def main():
    if (OUT/'questions.json').exists():
        raise RuntimeError('The test set is already frozen')
    policy = {
        'seed': SEED, 'source': 'Gomocup 2026 official Freestyle15_1 and Freestyle15_2 PSQ games',
        'max_online_unique_questions': 30, 'selection_before_live_model_calls': True,
        'memory_blind_selection': True, 'online_score_blind_selection': True,
        'filter': '12..40 stones, legal nonterminal history, no immediate wins for either side, no own VCF <=7ply, no D4 overlap with training/previous puzzles',
        'judge_screen': {'nodes': 150000, 'multipv': 3, 'abs_best_value_max': 1600, 'min_complete_depth': 5},
        'strata': {'clear_choice': 'top1-top2 >=200; target10',
                   'contested': '50<=top1-top2<200; target10', 'balanced': '0<=top1-top2<50; target10'},
        'difficulty_note': 'External search separation strata, not calibrated human/LLM difficulty.',
        'exclusions': 'No selection based on Memory retrieval, LLM answers, or agreement with any Skill card.',
        'scoring': 'Referee score/near-optimality, no prescribed tactical shape; no unique-best claim.',
    }
    if not (OUT/'selection_policy.json').exists():
        write_new(OUT/'selection_policy.json', policy)
    else:
        assert json.loads((OUT/'selection_policy.json').read_text()) == policy
    protected = protected_positions()
    parse_rejects=[]
    games = sorted(source_games(parse_rejects), key=lambda x: ranking(x[1]['archive_member']))
    if not (OUT/'source_parse_rejections.json').exists():
        write_new(OUT/'source_parse_rejections.json', parse_rejects)
    buckets = {k: [] for k in STRATA}
    seen, rejections, checked = set(), Counter(), 0
    cache = OUT/'screening';cache.mkdir(exist_ok=True)
    judge = Rapfi()
    for moves, source in games:
        board = FastBoard()
        valid = True
        prefixes = []
        for i, move in enumerate(moves):
            if board.is_ended():
                valid = False;break
            board.play_stone(xy(move))
            if 12 <= i+1 <= 40 and not board.is_ended():
                prefixes.append(i+1)
        if not valid or not prefixes:
            rejections['invalid_or_short_game'] += 1;continue
        # One deterministic eligible snapshot per source game, independent of memory.
        prefixes.sort(key=lambda ply: ranking(source['archive_member']+':'+str(ply)))
        selected = None
        for ply in prefixes:
            history = moves[:ply];key = canon(history)
            if key in protected or key in seen:
                continue
            black, white = frozenset(map(pos, history[::2])), frozenset(map(pos, history[1::2]))
            own, opp = (black,white) if ply%2==0 else (white,black)
            if gaps(own,opp,1) or gaps(opp,own,1) or vcf(own,opp,3):
                continue
            selected = history,key;break
        if selected is None:
            rejections['trivial_or_protected']+=1;continue
        history,key=selected
        cid=ranking(source['archive_member']+':'+str(len(history)))[:20]
        path=cache/(cid+'.json')
        if path.exists():
            record=json.loads(path.read_text())
        else:
            reference=judge.analyze(history,nodes=150000,multipv=3)
            record={'moves':history,'source':source,'reference':reference}
            write_new(path,record)
        checked+=1
        ref=record['reference'];lines=ref['lines']
        if len(lines)<3 or not ref.get('complete_multipv_depth') or ref['complete_multipv_depth']<5:
            rejections['incomplete_reference']+=1;continue
        best=lines[0]['eval']
        if abs(best)>1600:
            rejections['decided_position']+=1;continue
        gap=best-max(x['eval'] for x in lines[1:])
        if gap<0:
            rejections['unfinished_order']+=1;continue
        stratum='clear_choice' if gap>=200 else 'contested' if gap>=50 else 'balanced'
        if len(buckets[stratum])>=10:
            rejections['stratum_full']+=1;continue
        seen.add(key)
        record={**record,'selection_id':cid,'stratum':stratum,'stratum_cn':STRATA[stratum],
                'reference_gap':gap,'screened_best_eval':best}
        buckets[stratum].append(record)
        print(json.dumps({'selected':sum(map(len,buckets.values())),'screened':checked,'stratum':stratum,
                          'ply':len(history),'eval':best,'gap':gap,'counts':{k:len(v) for k,v in buckets.items()}},ensure_ascii=False),flush=True)
        if all(len(v)==10 for v in buckets.values()):break
        if checked>=500:
            raise RuntimeError('Screening budget exhausted; retain results and revise openly before model calls')
    questions=[]
    for i in range(10):
        for stratum in STRATA:
            r=buckets[stratum][i];r['puzzle_id']=f'gc26_{len(questions)+1:02d}'
            r['objective']='Choose the strongest move for winning this freestyle Gomoku game. Compare attack and defense; do not aim for a prescribed shape.'
            questions.append(r)
    assert len(questions)==30
    assert len({q['source']['archive_member'] for q in questions})==30
    write_new(OUT/'questions.json',{'selection_policy':policy,'questions':questions,
                                   'screened':checked,'rejections':dict(rejections)})
    (OUT/'selected_sources').mkdir(exist_ok=True)
    import zipfile
    with zipfile.ZipFile(OUT/'sources/gomocup2026results.zip') as z:
        for q in questions:
            member=q['source']['archive_member']
            p=OUT/'selected_sources'/(q['puzzle_id']+'.psq');p.write_bytes(z.read(member))
    print('FROZEN',sha(OUT/'questions.json'),flush=True)


if __name__=='__main__':main()
