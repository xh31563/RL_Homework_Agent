"""Analyze completed trajectories without changing policies or rerunning models."""
import html
import json
from collections import Counter

from benchmarks.memory.online_report import status
from benchmarks.memory.online_sol import OUT, dump


def main():
    state=status()
    assert state['completed_games']==45 and state['completed']
    games={g['game_id']:g for g in state['games']};pairs=[];events=[]
    for i in range(1,16):
        a=games[f'test_{i:02d}_no_memory'];b=games[f'test_{i:02d}_memory']
        first=next((j+1 for j,(x,y) in enumerate(zip(a['moves'],b['moves'])) if x!=y),None)
        if first is None and len(a['moves'])!=len(b['moves']):
            first=min(len(a['moves']),len(b['moves']))+1
        for t in b['turns']:
            if t['actor']!='agent':continue
            tr=t['trace'];added=tr['memory_added_candidates'];hits=tr['memory_hits']
            if added or hits:
                events.append({'game_id':b['game_id'],'ply':t['ply'],'move':t['move'],
                               'added_candidates':added,'injected_ids':hits,
                               'selected_added_candidate':t['move'] in added,
                               'rejected_after_addition':bool(added) and not hits})
        relevant=[e for e in events if e['game_id']==b['game_id']]
        pairs.append({'index':i,'first_divergent_ply':first,'no_memory':a['outcome'],'memory':b['outcome'],
                      'injected_turns':sum(bool(e['injected_ids']) for e in relevant),
                      'candidate_addition_turns':sum(bool(e['added_candidates']) for e in relevant),
                      'rejected_after_addition_turns':sum(e['rejected_after_addition'] for e in relevant)})
    a=games['test_15_no_memory'];b=games['test_15_memory'];ply=next(p['first_divergent_ply'] for p in pairs if p['index']==15)
    turns={arm:next(t for t in g['turns'] if t['ply']==ply) for arm,g in [('no_memory',a),('memory',b)]}
    result={'pairs':pairs,'events':events,'supplement_turns':sum(bool(e['added_candidates']) for e in events),
            'selected_supplement_turns':sum(e['selected_added_candidate'] for e in events),
            'rejected_after_addition_turns':sum(e['rejected_after_addition'] for e in events),
            'games_with_any_memory_path':sum(bool(p['injected_turns'] or p['candidate_addition_turns']) for p in pairs),
            'regression':{'index':15,'first_divergent_ply':ply,'turns':turns},
            'posthoc_engine_reviews':[json.loads(p.read_text()) for p in sorted((OUT/'regression_review').glob('ply17_*.json'))]}
    path=OUT/'postmortem.json'
    if not path.exists():dump(path,result)
    assert json.loads(path.read_text())==result
    notes=[
        '本轮45盘全部完成：训练3胜12负；无Memory测试1胜14负；在线Memory测试0胜15负。配对0改善、1回退、14相同。',
        '记忆测试继续学习：v015的59条计划增长到v030的118条，30份总结均由gpt-6.1-sol生成。179次查询，28次有相似度过线，26次存在合法且未标成失败的建议，最终18手注入文字。',
        '必须区分文字注入和候选影响：15手补充候选，只有1手最终选中新补充落点；其中6手建议在后续验证被拒绝，但已进入工具候选，甚至有1手选中该被拒绝建议（第8盘第26手M12）。这6手的拒绝含义是“不再作为可信记忆提示”，并不自动禁止独立选该落点。',
        '7盘没有最终文字注入，但第14盘仍发生候选补充；真正两条路径都没有影响的只有6盘。不能把零文字注入一概写成记忆完全未参与。',
        '唯一回退是第15对。前16手棋序完全相同，第17手基础候选同为F4、G3、B6；无Memory补齐B9、B10，有Memory加入C10后补齐B9。最终分别选F4、B9。三个基础候选始终保留，但补充候选及提示不同。B9在两组候选中均存在，模型没有直接照走C10。',
        '第17手有Memory理由强调了对手F4/G3回复下的高分，却未讨论工具记录的更低B10回复，也未讨论B9的6步扩展值-3368；F4扩展值+3105仅完成5步。完成深度不同、奇偶不同，这些本地启发式值不宜直接当成确定胜负排序，但理由确实没有覆盖较差分支。',
        '外部引擎事后复核：8192节点时F4/B9/C10为222/173/59；32768节点时为226/234/59（均从代理视角）。F4与B9排序翻转，不能证明首次分歧就是输棋原因；没有重复模型对局或固定候选/提示消融，无法把整盘回退单独归因于记忆文字。',
        '记忆语义问题：第17手推荐来自第3盘的counterfactual_hypothesis，内容是“所有候选都难以避免败势时回溯更早防守”，却仍携带落点作为推荐。当前路由主要依据source_outcome是否等于eventual_source_loss；这种假设没有被分到仅警示层。应让失败复盘和未验证假设提供条件提醒，只有有支持证据的可迁移行动进入候选补充。',
        '泛化瓶颈：最初3盘28次查询全部低于0.65门槛；后来命中增加，其中第15盘使用了此前测试第3盘经验。每组15个配置实际来自6个原始开局及对称变换，存在相关性，不能称15个完全独立开局或冻结留出评测。',
        '8倍指本地每候选节点上限由16增至128；实际多完成4—8步选择性搜索，目标12步未达到。正式DeepSeek内部thinking因预运行耗尽预算无JSON而关闭，两组统一2400输出token。此次只验证了8倍本地搜索与6.1-sol总结的组合，不能宣称模型内部推理已增强8倍。',
        '下一轮优先建议：先修正经验角色与候选补充的验证顺序，再固定第15对第17手棋盘，以相同候选分别有无提示做重复对比；之后另建较弱对手、更多独立原始开局的完整对局批次。本轮回退已报告，未修改在测策略或启动新比赛。'
    ]
    lines=['# 在线Memory完整对局复盘','']
    for n,note in enumerate(notes,1):lines.extend([f'{n}. {note}',''])
    lines+=['[结果看板](http://127.0.0.1:8876/online) · [第15对网页复盘](http://127.0.0.1:8876/reports/memory_sol61_8x_20261212/postmortem.html)']
    (OUT/'POSTMORTEM.md').write_text('\n'.join(lines)+'\n')
    columns=[]
    for arm,title in [('no_memory','无Memory：F4（最终胜）'),('memory','在线Memory：B9（最终负）')]:
        t=turns[arm];tr=t['trace'];table=[]
        for move,f in tr['simulation_table'].items():
            ext=f.get('extended_continuation',{})
            table.append(f'<tr><td>{move}</td><td>{f.get("score_after_opp_reply")}</td><td>{f.get("opp_best_reply")}</td><td>{ext.get("value")}</td><td>{ext.get("completed_total_plies")}</td></tr>')
        columns.append(f'<section><h2>{title}</h2><a href="/online/game?game=test_15_{arm}&step=17">跳转第17手棋盘 ↗</a><p>候选：'+html.escape(', '.join(tr['proposed_moves']))+'</p><h3>模型公开回答</h3><p>'+html.escape(tr['rationale'])+'</p><table><tr><th>落点</th><th>3步值</th><th>对手回复</th><th>扩展值</th><th>完成步数</th></tr>'+''.join(table)+'</table></section>')
    document='<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>在线Memory复盘</title><style>body{background:#f3f6fa;color:#21334b;font:15px/1.8 system-ui;margin:0}main{max-width:1250px;margin:auto;padding:24px}section{background:white;padding:22px;border-radius:12px;margin:18px 0}.cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}table{border-collapse:collapse;width:100%}th,td{text-align:left;border-bottom:1px solid #ddd;padding:6px}a{color:#176b96}@media(max-width:800px){.cols{grid-template-columns:1fr}}</style><main><a href="/online">← 完整对局结果</a><h1>第15对回退与本轮机制复盘</h1><section>'+''.join('<p>'+html.escape(note)+'</p>' for note in notes[:5])+'</section><div class="cols">'+''.join(columns)+'</div><section>'+''.join('<p>'+html.escape(note)+'</p>' for note in notes[5:])+'</section></main>'
    (OUT/'postmortem.html').write_text(document)
    print(json.dumps({k:v for k,v in result.items() if k not in ['pairs','events','regression','posthoc_engine_reviews']},ensure_ascii=False))


if __name__=='__main__':main()
