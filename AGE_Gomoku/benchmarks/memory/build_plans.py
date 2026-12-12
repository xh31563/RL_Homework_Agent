"""Extract observed success/failure branches from the SAME 100 training games.

No Gomocup test boards, labels or external judge calls are used for extraction.
"""
import hashlib
import json
from collections import Counter
from pathlib import Path

from src.common.board_utils import FastBoard,xy
from src.core.tools import scan_threats,simulate_candidates
from src.memory.symmetry_d4 import canonicalize_patch,extract_patch,transform_local_coord

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'reports/gomocup_plan_memory_30_20261211'


def main():
    path=OUT/'plans_frozen.json'
    if path.exists():raise RuntimeError('Frozen plans already exist')
    source=ROOT/'reports/memory_iteration_20261210/experience_scaling/games_100/training_games.json'
    games=json.loads(source.read_text())['records'];plans=[]
    for game in games:
        board=FastBoard();options={1:[], -1:[]}
        for index,move in enumerate(game['moves']):
            if board.is_ended():break
            if 8<=index<len(game['moves'])-2:
                threats=scan_threats(board)
                if not threats.my_win_moves and not threats.opp_win_moves:
                    focus=board.moves[-1]
                    key,t=canonicalize_patch(extract_patch(board.board,focus,board.now_playing,9))
                    first=xy(move)
                    local=lambda m:transform_local_coord(xy(m)[0]-focus[0],xy(m)[1]-focus[1],t)
                    if max(abs(first[0]-focus[0]),abs(first[1]-focus[1]))<=4:
                        tags=[]
                        for attr,tag in [('opp_open_fours','missed_block_open_three'),('opp_fork_points','missed_block_fork'),
                                         ('my_fork_points','missed_fork'),('my_open_fours','missed_open_four')]:
                            if getattr(threats,attr):tags.append(tag)
                        tags.append('attack' if move in threats.my_open_threes+threats.my_rush_fours else threats.phase)
                        options[board.now_playing].append((index,key,t,focus,local(move),tags,board.clone()))
            board.play_stone(xy(move))
        for side,rows in options.items():
            # Two independently located snapshots per side, selected without test feedback.
            rows=sorted(rows,key=lambda r:hashlib.sha256((game['game_id']+':'+str(r[0])).encode()).hexdigest())[:2]
            for index,key,t,focus,first,tags,before in rows:
                move=game['moves'][index]
                def local(m):
                    if not m:return None
                    x,y=xy(m);return transform_local_coord(x-focus[0],y-focus[1],t)
                facts=simulate_candidates(before,[move],depth=3,include_branches=True)[move]
                branches=[{'opponent_local':local(game['moves'][index+1]),'followup_local':local(game['moves'][index+2]),
                           'kind':'observed_actual_continuation_not_counterfactual_proof'}]
                branches += [{'opponent_local':local(b['opponent_reply']),'followup_local':local(b['my_best_followup']),
                              'kind':'counterfactual_bounded_3ply','opponent_wins':b['opponent_wins'],
                              'opponent_unstoppable':b['opponent_unstoppable'],
                              'score_after_followup':b['score_after_followup']} for b in facts.get('reply_branches',[])]
                outcome='eventual_source_win' if side==game['winner'] else 'eventual_source_loss'
                plans.append({'plan_id':f"plan_{game['game_id']}_t{index+1}",'game_id':game['game_id'],
                              'turn':index+1,'side':side,'canonical_key':key,'patch_size':9,'first_local':first,
                              'tags':tags,'source_outcome':outcome,
                              'evidence_type':'recorded_3ply_plus_labeled_bounded_counterfactual_branches',
                              'goal':'maintain forcing initiative and an effective continuation after a block' if 'attack' in tags else 'resolve current danger while retaining a continuation',
                              'branches':branches,'source_actual_line':game['moves'][index:index+5],
                              'failure_conditions':['opponent has a faster forcing counterattack',
                                                    'local shape matches but remote stones change the sequence',
                                                    'historical continuation blocked or occupied on current board'],
                              'causal_status':'whole_game_outcome_is_not_a_move_quality_label'})
        print('extracted',game['game_id'],'total',len(plans),flush=True)
    result={'version':1,'training_games':len(games),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
            'source':'same100games_no_test_source_used','plans':plans,
            'counts':dict(Counter(p['source_outcome'] for p in plans)),
            'observed_vs_counterfactual':'branches individually labeled; later win/loss never assumed causal'}
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print('COMPLETE',len(plans),result['counts'],flush=True)


if __name__=='__main__':main()
