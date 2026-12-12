"""Build a read-only browser of recorded memory and source coordinates."""
import json
from collections import Counter
from pathlib import Path

from benchmarks.memory.online_sol import OUT, sha
from src.common.board_utils import FastBoard, xy
from src.memory.plans import map_offset
from src.memory.symmetry_d4 import canonicalize_patch, extract_patch


def build():
    versions={};games={};records={}
    for name in ['v015','v030']:
        path=OUT/'memory_versions'/f'{name}.json'
        state=json.loads(path.read_text())
        versions[name]={'version':state['version'],'plan_ids':[p['plan_id'] for p in state['plans']],
                        'summaries':state['summaries'],'roles':dict(Counter(p['evidence_role'] for p in state['plans'])),
                        'sha256':sha(path)}
        for plan in state['plans']:
            gid=plan['game_id']
            if gid not in games:games[gid]=json.loads((OUT/'games'/gid/'game.json').read_text())
            game=games[gid];board=FastBoard()
            for move in game['moves'][:plan['turn']-1]:board.play_stone(xy(move))
            focus=board.moves[-1]
            key,transform=canonicalize_patch(extract_patch(board.board,focus,board.now_playing,9))
            assert key==plan['canonical_key']
            first=map_offset(plan['first_local'],focus,transform)
            branches=[{**b,'source_opponent':map_offset(b['opponent_local'],focus,transform),
                       'source_followup':map_offset(b['followup_local'],focus,transform)} for b in plan['branches']]
            records[plan['plan_id']]={'raw':plan,'source_first':first,
                                      'source_actual_move':game['moves'][plan['turn']-1],
                                      'source_prefix':game['moves'][:plan['turn']-1],
                                      'branches':branches}
    data={'versions':versions,'records':records}
    packed=json.dumps(data,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    template=Path(__file__).with_name('dashboard_assets')/'memory_browser.html'
    target=OUT/'memory_browser.html'
    target.write_text(template.read_text().replace('__MEMORY_DATA__',packed))
    print(f'{target}: {len(records)} records')
    return data


if __name__=='__main__':build()
