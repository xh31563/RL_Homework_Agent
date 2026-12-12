"""Common-reference AB analysis and web report for three decision search settings."""
import html
import json
from collections import Counter
from pathlib import Path

from benchmarks.memory.plan_experiment import BASE,OLD,ROOT,dump,sha
from benchmarks.memory.gomocup_report import board_svg
from benchmarks.memory.trace_dashboard import word_diff

VARIANTS={'standard':'基础：3步验证','budget4x':'决策搜索：约4倍节点上限','horizon12':'决策搜索：12步目标（预算封顶）'}


def main():
    qs=json.loads((BASE/'questions.json').read_text())['questions']
    allresults={};allscored={}
    for variant in VARIANTS:
        allresults[variant]={q['puzzle_id']:{a:json.loads((BASE/variant/'results'/a/(q['puzzle_id']+'.json')).read_text()) for a in ['no_memory','memory']} for q in qs}
        allscored[variant]={deep:{q['puzzle_id']:json.loads((BASE/variant/('scores_deep' if deep else 'scores')/(q['puzzle_id']+'.json')).read_text()) for q in qs} for deep in [False,True]}
    union={deep:{} for deep in [False,True]}
    for deep in [False,True]:
        for q in qs:
            pid=q['puzzle_id'];values={}
            for variant in VARIANTS:
                for move,value in allscored[variant][deep][pid]['candidate_values'].items():
                    if move in values:assert values[move]==value
                    values[move]=value
            union[deep][pid]=values
    summary={'status':'complete','questions':30,'skill':False,'model':'deepseek-v4.1-flash-mb',
             'variants':{},'common_reference':'union of all old and6new actions plus frozen reference candidates, separately for each external budget',
             'warning':'same30previously_examined_diagnostic; one generation per final arm; no reliable causal attribution to individual3steps',
             'shared_proposals':30,'source_plans':json.loads((BASE/'plans_frozen.json').read_text())['counts']}
    for variant in VARIANTS:
        result={'label':VARIANTS[variant],'external_budgets':{},'execution':{}}
        for deep in [False,True]:
            counts={a:0 for a in ['no_memory','memory']};rows=[];gains=[];regressions=[]
            for q in qs:
                pid=q['puzzle_id'];pool=union[deep][pid];best=max(pool.values());answers={}
                for arm,r in allresults[variant][pid].items():
                    assert r['error'] is None
                    value=pool[r['final_move']];loss=best-value
                    answers[arm]={'move':r['final_move'],'value':value,'regret':loss,'near_optimal':loss<=100,
                                  'memory_injected':bool(r['trace']['memory_hits'])}
                    counts[arm]+=loss<=100
                a,b=answers['no_memory'],answers['memory']
                if not a['near_optimal'] and b['near_optimal']:gains.append(pid)
                if a['near_optimal'] and not b['near_optimal']:regressions.append(pid)
                rows.append({'puzzle_id':pid,'answers':answers,'best_evaluated_value':best,'candidate_values':pool})
            oldcounts={a:0 for a in ['no_memory','memory']}
            for q in qs:
                pid=q['puzzle_id'];old=json.loads((OLD/('scores_deep' if deep else 'scores')/(pid+'.json')).read_text())
                for arm,a in old['answers'].items():oldcounts[arm]+=max(union[deep][pid].values())-a['value']<=100
            result['external_budgets']['deep' if deep else 'primary']={'counts':counts,'gains':gains,'regressions':regressions,
                                                                      'old_counts_same_reference':oldcounts,'rows':rows}
        allrows=[r for group in allresults[variant].values() for r in group.values()]
        memory=[group['memory'] for group in allresults[variant].values()]
        extensions=[f['extended_continuation'] for r in allrows for f in r['trace']['simulation_table'].values() if 'extended_continuation' in f]
        result['execution']={'decisions':len(allrows),'new_wire_calls':sum(r['usage']['calls'] for r in allrows),
             'replayed_proposals':sum(bool(c.get('replayed_shared_proposal')) for r in allrows for c in r['calls']),
             'prompt_tokens_new':sum(r['usage']['prompt_tokens'] for r in allrows),
             'completion_tokens_new':sum(r['usage']['completion_tokens'] for r in allrows),
             'same_answers':sum(g['memory']['final_move']==g['no_memory']['final_move'] for g in allresults[variant].values()),
             'baseline_preserved':all(set(r['trace']['baseline_candidates'])<=set(r['trace']['proposed_moves']) for r in allrows),
             'same_baseline_each_pair':all(g['memory']['trace']['baseline_candidates']==g['no_memory']['trace']['baseline_candidates'] for g in allresults[variant].values()),
             'injected_questions':sum(bool(r['trace']['memory_hits']) for r in memory),
             'retrieval_kinds':dict(Counter(r['memory_diagnostics'].get('retrieval_kind','none') for r in memory)),
             'historical_plan_hit_ids':[r['puzzle_id'] for r in memory if r['memory_diagnostics'].get('retrieved_plans')],
             'supplemented_ids':[r['puzzle_id'] for r in memory if r['trace']['memory_added_candidates']],
             'completed_depth_counts':dict(Counter(x['completed_total_plies'] for x in extensions)),
             'max_actual_completed_depth':max((x['completed_total_plies'] for x in extensions),default=3),
             'max_visited_depth':max((x['max_visited_ply'] for x in extensions),default=3),
             'extension_nodes_used':sum(x['extra_nodes_used'] for x in extensions),
             'budget_exhausted_candidates':sum(x['budget_exhausted'] for x in extensions)}
        summary['variants'][variant]=result
    proposals=[json.loads(p.read_text()) for p in (BASE/'proposals').glob('*.json')]
    summary['total_real_calls']=sum(p['usage']['calls'] for p in proposals)+sum(r['execution']['new_wire_calls'] for r in summary['variants'].values())
    dump(BASE/'comparison.json',summary)
    lines=['# 三项Memory改进与三种搜索预算AB实测','',
           '已完成同一Gomocup30题、关闭Skill，3种决策设置×有/无Memory。所有组共享同一份真实的无记忆候选提议，最终决策独立调用。',
           '', '| 决策设置 | 原评分 无/有Memory | 4倍外部评判 无/有Memory | 相同落点 |', '| --- | --- | --- | --- |']
    table=[];cards=[]
    for variant,r in summary['variants'].items():
        a=r['external_budgets']['primary']['counts'];b=r['external_budgets']['deep']['counts'];e=r['execution']
        lines.append(f"| {r['label']} | {a['no_memory']}/30 → {a['memory']}/30 | {b['no_memory']}/30 → {b['memory']}/30 | {e['same_answers']}/30 |")
        table.append(f'<tr><th>{r["label"]}</th><td>{a["no_memory"]}/30</td><td>{a["memory"]}/30</td><td>{b["no_memory"]}/30</td><td>{b["memory"]}/30</td></tr>')
        lines+=['',f'## {r["label"]}', '',json.dumps(e,ensure_ascii=False,indent=2),'',
                '原评分改善题：'+str(r['external_budgets']['primary']['gains'])+'；回退题：'+str(r['external_budgets']['primary']['regressions']),
                '加深评分改善题：'+str(r['external_budgets']['deep']['gains'])+'；回退题：'+str(r['external_budgets']['deep']['regressions']),'']
        primary={row['puzzle_id']:row for row in r['external_budgets']['primary']['rows']};deeper={row['puzzle_id']:row for row in r['external_budgets']['deep']['rows']}
        for q in qs:
            pid=q['puzzle_id'];runs=allresults[variant][pid];left=runs['no_memory'];right=runs['memory'];a=primary[pid]['answers']['no_memory'];b=primary[pid]['answers']['memory'];da=deeper[pid]['answers']['no_memory'];db=deeper[pid]['answers']['memory'];tr=right['trace']
            diff=word_diff(left['calls'][-1]['response_content'],right['calls'][-1]['response_content']);proposal=left['calls'][0]['response_content']
            details={'preserved_baseline':tr['baseline_candidates'],'no_memory_simulated':left['trace']['proposed_moves'],
                     'memory_simulated':tr['proposed_moves'],'memory_supplements':tr['memory_added_candidates'],
                     'retrieval':right['memory_diagnostics'],'validated_plans':tr['memory_plan_evidence'],
                     'no_memory_simulation':left['trace']['simulation_table'],'memory_simulation':tr['simulation_table']}
            note='没有注入记忆；两组最终差异不可归因于实际提示。' if not tr['memory_hits'] else '检索后已用共同工具表检查到我方续手；这是有限分支检验。'
            cards.append(f'<article data-variant="{variant}" id="{variant}-{pid}"><h2>{html.escape(r["label"])} · {pid}</h2><div class="context">'+board_svg(q['moves'],a['move'],b['move'])+f'<div><h3>无Memory {a["move"]} → 有Memory {b["move"]}</h3><p>原评分评价差 {a["regret"]} / {b["regret"]}；4倍外部评判 {da["regret"]} / {db["regret"]}。</p><p>{note}</p><p>基础候选：{html.escape(str(tr["baseline_candidates"]))}<br>记忆新增：{html.escape(str(tr["memory_added_candidates"]))}</p></div></div><p class="hint">'+html.escape('\n'.join(tr['memory_warnings']) or '无记忆注入')+'</p><details><summary>共同的无记忆候选分析</summary><div class="pair"><pre>'+html.escape(proposal)+'</pre><pre>'+html.escape(proposal)+'</pre></div></details><details open><summary>两份最终回答（橙色无Memory／绿色有Memory）</summary><div class="pair"><pre>'+diff['left']+'</pre><pre>'+diff['right']+'</pre></div></details><details><summary>计划分支、候选来源及实际搜索深度</summary><pre>'+html.escape(json.dumps(details,ensure_ascii=False,indent=2))+'</pre></details></article>')
    lines+=['## 实现与限制','',
            '1. 先无记忆提议3个候选，保留全部，再加最多2个记忆建议；未填满则用独立focus补到5个。无记忆组同样5个候选。候选来源和保留情况全部留痕。',
            '2. 同100盘独立训练棋局新增373条分支片段，190条来自最终获胜方、183条来自最终失败方。真实应手/续手与3步反事实分支分别标注。来源整盘胜负不是单步好坏标签；失利片段作为反例，不直接当强制AVOID。旧519条保持不变。',
            '3. 所有组5候选×最多4个对手应手×每应手最多3个我方续手。记忆验证复用同一张表，无额外当前局面搜索。',
            '基础3步额外展开上限为每候选4+12=16节点；约4倍组在此基础上最多再加48节点，总上限64；12步目标组最多再加240节点，总上限256。迭代加深只报告已完成的选择性战术树深度，节点耗尽不冒充完成12步；既不穷尽所有合法应手，也不是必胜证明。',
            '外部评分与上次同引擎/模型/预算，复用相同落点分值，只搜索新增落点；最终比较对三个设置全部落点取并集，保持同一评分参照。旧21/21、22/23结果不覆盖；共同候选池增大可能改变旧组重算分数，页面单独披露。',
            '因同时改变候选保留、经验表示和工具，不能把与旧版的增益都归因于Memory。主要看每个搜索预算内部有/无Memory的配对结果。共享提议是新的控随机协议，与旧版独立生成提议的比较有边界。',
            '这30题已被多次查看，是诊断复测，不是新留出集。新计划的严格几何迁移覆盖有限，条件原则提示和真实计划分开统计。',
            f'共{summary["total_real_calls"]}次真实模型调用；30份共享候选在各组离线重放，不重复计成180次真实提议。额外安全纠正调用如有，单独保留。',
            '', '## 文件入口','', '[浏览器看板](http://127.0.0.1:8876/plans) · [详细数据](./comparison.json) · [基础协议](./protocol.json) · [追加搜索协议](./extended_protocol.json)']
    (BASE/'REPORT.md').write_text('\n'.join(lines)+'\n')
    css='''body{margin:0;background:#f3f6fa;color:#22354c;font:14px/1.8 system-ui}main{max-width:1200px;margin:auto;padding:25px}section,article{padding:24px;border:1px solid #dce5ed;background:white;border-radius:12px;margin:22px 0}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:12px;border-bottom:1px solid #e0e7ef}th{font-weight:500}thead{background:#edf3f9}.context{display:grid;grid-template-columns:250px 1fr;gap:25px}svg{width:250px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:14px}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:450px;overflow:auto;background:#f6f9fc;padding:14px;font:12px/1.9 monospace}.removed{background:#ffe0cd}.added{background:#c8efdc}.hint{background:#eef8f2;padding:12px;font-size:12px}summary{cursor:pointer}select{padding:10px;font:inherit}a{color:#216c9c}.scroll{overflow:auto}article[hidden]{display:none}@media(max-width:700px){main{padding:12px}.context,.pair{grid-template-columns:1fr}article,section{padding:16px}}'''
    page='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>分支Memory · 三种搜索AB</title><style>'+css+'</style></head><body><main><h1>分支 Memory · 三种搜索设置AB</h1><section><h2>同一30题，不带Skill</h2><div class="scroll"><table><thead><tr><th>决策搜索</th><th>原评分：无Memory</th><th>原评分：有Memory</th><th>加深评分：无Memory</th><th>加深评分：有Memory</th></tr></thead><tbody>'+''.join(table)+'</tbody></table></div><p>评价差≤100计为合格。三种设置使用相同原始题目、共享基础候选和共同外部评分参照。12步是目标，实际深度受预算约束，展开逐题事实查看。</p><a href="REPORT.md">完整报告与限制</a> · <a href="comparison.json">全部对比数据</a><p>历史结果：旧核心原评分21/30→21/30，加深22/30→23/30；新增工具和候选池使跨版本比较不能单独归因于Memory。</p><label>逐题配置 <select id="variant">'+''.join(f'<option value="{v}">{name}</option>' for v,name in VARIANTS.items())+'</select></label><nav>'+''.join(f'<a href="#standard-{q["puzzle_id"]}" data-question="{q["puzzle_id"]}">{i+1:02d} </a>' for i,q in enumerate(qs))+'</nav></section>'+''.join(cards)+'''</main><script>function show(){const v=document.getElementById('variant').value;document.querySelectorAll('article[data-variant]').forEach(a=>a.hidden=a.dataset.variant!==v);document.querySelectorAll('[data-question]').forEach(a=>a.href='#'+v+'-'+a.dataset.question)}document.getElementById('variant').onchange=show;show();</script></body></html>'''
    (BASE/'PlanMemory三组结果.html').write_text(page)
    print(json.dumps({v:{'primary':r['external_budgets']['primary']['counts'],'deep':r['external_budgets']['deep']['counts'],'execution':r['execution']} for v,r in summary['variants'].items()},ensure_ascii=False))


if __name__=='__main__':main()
