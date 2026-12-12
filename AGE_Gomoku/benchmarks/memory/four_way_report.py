"""Read-only progress, paired full-game outcomes and audit for four memory arms."""
from collections import Counter
import html
import json
import re

from benchmarks.memory.four_way import OUT,ARMS,LABELS,dump,now,setup


def status():
    games=[];active=[]
    for folder in sorted((OUT/'games').glob('*')):
        if (folder/'game.json').exists():games.append(json.loads((folder/'game.json').read_text()))
        elif (folder/'start.json').exists():
            turns=sorted((folder/'turns').glob('*.json'))
            active.append({'game':folder.name,'saved_ply':json.loads(turns[-1].read_text())['ply'] if turns else 0})
    groups={}
    for arm in ARMS:
        rows=[g for g in games if g['arm']==arm];outcomes=Counter(g['outcome'] for g in rows)
        agent_turns=[t for g in rows for t in g['turns'] if t['actor']=='agent']
        groups[arm]={'completed':len(rows),'outcomes':dict(outcomes),'score':outcomes['win']+.5*outcomes['draw'],
                     'local_hit_turns':sum(any(not x.startswith('episode_') for x in t['trace']['memory_hits']) for t in agent_turns),
                     'whole_hit_turns':sum(any(x.startswith('episode_') for x in t['trace']['memory_hits']) for t in agent_turns),
                     'supplement_turns':sum(bool(t['trace']['memory_added_candidates']) for t in agent_turns),
                     'actual_calls':sum(g['actual_calls'] for g in rows),
                     'prompt_tokens_recorded':sum(g['prompt_tokens'] for g in rows),
                     'completion_tokens_recorded':sum(g['completion_tokens'] for g in rows),
                     'whole_episode_counts':dict(Counter(x for t in agent_turns for x in t['trace']['memory_hits'] if x.startswith('episode_')))}
    by_id={g['game_id']:g for g in games};pairs=[]
    score={'win':1,'draw':.5,'loss':0}
    for i in range(1,8):
        rows={a:by_id.get(f'four_{i:02d}_{a}') for a in ARMS}
        pairs.append({'index':i,'outcomes':{a:g['outcome'] if g else None for a,g in rows.items()},
                      'delta_vs_none':{a:score[rows[a]['outcome']]-score[rows['none']['outcome']]
                                       if rows[a] and rows['none'] else None for a in ARMS if a!='none'}})
    return {'completed':(OUT/'complete.json').exists(),'completed_games':len(games),'target':28,
            'groups':groups,'pairs':pairs,'active':active,'games':games,
            'errors':len(list((OUT/'games').glob('*/errors/*.json')))}


def page():
    if not (OUT/'protocol.json').exists():return '<meta charset="utf-8">四组实验尚未准备。'
    s=status();rows=[]
    for arm in ARMS:
        r=s['groups'][arm];o=r['outcomes']
        rows.append(f'<tr><th>{LABELS[arm]}</th><td>{r["completed"]}/7</td><td>{o.get("win",0)}</td><td>{o.get("draw",0)}</td><td>{o.get("loss",0)}</td><td>{r["score"]}</td><td>{r["local_hit_turns"]}</td><td>{r["whole_hit_turns"]}</td></tr>')
    pairs=[]
    for p in s['pairs']:
        cells=[]
        for arm in ARMS:
            outcome=p['outcomes'][arm]
            cells.append(f'<td><a href="/four-way/game?game=four_{p["index"]:02d}_{arm}">{outcome} ↗</a></td>' if outcome else '<td>未完成</td>')
        change='；'.join(LABELS[a]+('改善' if d>0 else '回退' if d<0 else '相同') for a,d in p['delta_vs_none'].items() if d is not None)
        pairs.append(f'<tr><td>{p["index"]:02d}</td>'+''.join(cells)+'<td>'+change+'</td></tr>')
    progress='全部完成' if s['completed'] else '运行中，每20秒刷新'
    quality_notice='对手质量提示：16／32／64节点实测存在深度0截断、VAL_NONE评价及远处A1回退落点，可能造成四组都容易赢。当前胜率不能单独作为记忆增益证据。'

    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="20"><title>四组Memory完整对局</title><style>body{{font:14px/1.9 system-ui;background:#f3f6fa;color:#21334b;margin:0}}main{{max-width:1250px;margin:auto;padding:25px}}section{{background:white;padding:24px;border-radius:12px;margin:20px 0}}table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:11px;border-bottom:1px solid #dfe6ed}}a{{color:#176b96}}.scroll{{overflow:auto}}pre{{white-space:pre-wrap}}.note{{color:#65768a}}</style><main><a href="/">← 实验首页</a><h1>无记忆／仅局部／仅整局／两者结合</h1><p>{progress} · {s['completed_games']}/28盘 · Skill关闭 · 8倍本地搜索预算</p><section><b>{quality_notice}</b></section><section><h2>四组实际完整对局结果</h2><div class="scroll"><table><tr><th>配置</th><th>完成</th><th>胜</th><th>和</th><th>负</th><th>得分</th><th>局部注入手数</th><th>整局注入手数</th></tr>{''.join(rows)}</table></div><p class="note">7个逐一配对的开局／颜色／对手配置，每组7盘。接口错误不算负。样本很小，不能把单盘变化当稳定收益。</p></section><section><h2>逐对结果与回放</h2><div class="scroll"><table><tr><th>配置</th>{''.join('<th>'+LABELS[a]+'</th>' for a in ARMS)}<th>相对无记忆</th></tr>{''.join(pairs)}</table></div></section><section><h2>本轮协议</h2><p>固定最初15盘训练的v015：59条局部计划、15份整盘复盘；不读取此前测试反馈。整局层按攻防状态、阶段、手数接近程度和前两手状态检索最多一盘，使用真实6.1-sol已有整盘总结及有序关键经验，不额外调用模型总结。它不迁移落点或新增候选。局部层沿用上一轮机制；两者结合分别保留两层提示。</p><p>DeepSeek v4.1 Flash MB，temperature=0，内部thinking关闭，输出上限2400token。同盘面首次候选提议共享缓存；最终选择独立调用。每组5候选、3步验证加112节点／候选，上限128，相对原16为8倍，12步为受预算约束的目标。</p><p>对手同版Rapfi，预先降为16／32／64节点，避免上一轮多数都输的地板效应。7配置来自6个已看过的官方原始开局，属于固定记忆诊断，不是新留出集；不与上轮不同难度胜率直接比较。此轮不在线写入，以隔离两类记忆作用。</p><p><a href="/reports/memory_four_way_20261212/REPORT.md">结果报告 ↗</a> · <a href="/reports/memory_four_way_20261212/regression_04.html">第4对结合组回退 ↗</a> · <a href="/reports/memory_four_way_20261212/regression_07.html">第7对仅整局回退 ↗</a> · <a href="/reports/memory_four_way_20261212/protocol.json">原始协议 ↗</a> · <a href="/reports/memory_four_way_20261212/whole_memory.html">15份整局记忆阅读页 ↗</a> · <a href="/reports/memory_four_way_20261212/whole_frozen.json">完整JSON ↗</a></p></section><section><h2>正在进行／等待恢复</h2><pre>{html.escape(json.dumps(s['active'],ensure_ascii=False,indent=2))}</pre><p>错误记录{s['errors']}份，未完成对局不计胜负。</p></section></main></html>'''


def game_page(gid):
    if not re.fullmatch(r'four_0[1-7]_(none|local|whole|both)',gid):raise ValueError('Invalid game')
    folder=OUT/'games'/gid
    if (folder/'game.json').exists():g=json.loads((folder/'game.json').read_text())
    else:
        start=json.loads((folder/'start.json').read_text());turns=[json.loads(p.read_text()) for p in sorted((folder/'turns').glob('*.json'))]
        g={**start,'moves':start['scenario']['opening_moves']+[r['move'] for r in turns],'turns':turns,'outcome':'运行中'}
    packed=json.dumps(g,ensure_ascii=False).replace('<','\\u003c')
    return '''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>四组实验棋盘回放</title><style>body{font:14px/1.9 system-ui;background:#f3f6fa;color:#21334b}main{max-width:1250px;margin:auto;padding:20px}.grid{display:grid;grid-template-columns:420px 1fr;gap:20px}canvas{width:100%;background:#eed6ad}section{background:white;padding:20px;margin:15px 0;border-radius:10px}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:520px;overflow:auto}a{color:#176b96}input{width:65%}@media(max-width:850px){.grid{grid-template-columns:1fr}}</style><main><a href="/four-way">← 四组结果</a><h1 id="title"></h1><p id="meta"></p><div class="grid"><div><canvas id="board" width="600" height="600"></canvas><p><button id="prev">上一手</button><input id="step" type="range" min="0"><button id="next">下一手</button></p><p id="position"></p></div><div><section><h2>本手公开回答</h2><pre id="answer"></pre></section><section><h2>两层记忆与候选</h2><pre id="memory"></pre></section></div></div></main><script id="dataset" type="application/json">'''+packed+'''</script><script>
const g=JSON.parse(document.getElementById('dataset').textContent),$=id=>document.getElementById(id);$('title').textContent=g.game_id;$('meta').textContent='结果：'+g.outcome+' · 代理执'+(g.scenario.agent_side===1?'黑':'白')+' · 对手节点'+g.scenario.opponent_nodes;$('step').max=g.moves.length;const requestedStep=new URLSearchParams(location.search).get('step');$('step').value=requestedStep===null?g.moves.length:Math.max(0,Math.min(g.moves.length,Number(requestedStep)||0));
function draw(){const n=+$('step').value,c=$('board').getContext('2d'),o=48,s=36;c.clearRect(0,0,600,600);c.font='13px system-ui';c.textAlign='center';for(let i=0;i<15;i++){let p=o+s*i;c.strokeStyle='#a58a62';c.beginPath();c.moveTo(o,p);c.lineTo(o+14*s,p);c.moveTo(p,o);c.lineTo(p,o+14*s);c.stroke();c.fillStyle='#40536b';c.fillText(String.fromCharCode(65+i),p,25);c.fillText(i+1,22,p+4)}for(let i=0;i<n;i++){let m=g.moves[i],x=o+(m.charCodeAt(0)-65)*s,y=o+(parseInt(m.slice(1))-1)*s;c.beginPath();c.arc(x,y,13,0,Math.PI*2);c.fillStyle=i%2?'white':'#25364c';c.fill();c.stroke();c.fillStyle=i%2?'#25364c':'white';c.font='10px system-ui';c.fillText(i+1,x,y+3)}let t=g.turns.find(t=>t.ply===n);$('position').textContent=n+'/'+g.moves.length+'手 '+(g.moves[n-1]||'空盘');$('answer').textContent=t?(t.actor==='agent'?JSON.stringify({move:t.move,reason:t.trace.rationale,fast_path:t.trace.fast_path},null,2):'Rapfi落点：'+t.move):'官方开局';$('memory').textContent=t?.actor==='agent'?JSON.stringify({hits:t.trace.memory_hits,added:t.trace.memory_added_candidates,baseline:t.trace.baseline_candidates,candidates:t.trace.proposed_moves,memory:t.memory_diagnostics},null,2):'该手无代理检索'}
$('step').oninput=draw;$('prev').onclick=()=>{$('step').value=Math.max(0,+$('step').value-1);draw()};$('next').onclick=()=>{$('step').value=Math.min(g.moves.length,+$('step').value+1);draw()};draw();</script>'''


def finalize():
    p=setup();s=status()
    if s['completed_games']!=28 or not s['completed']:raise RuntimeError('Not all games complete')
    from src.common.board_utils import FastBoard,xy
    for g in s['games']:
        b=FastBoard()
        for m in g['moves']:
            assert not b.is_ended();b.play_stone(xy(m))
        assert b.is_ended() and b.winner==g['winner']
        for t in g['turns']:
            if t['actor']!='agent':continue
            tr=t['trace'];assert not tr['active_skills'] and set(tr['baseline_candidates'])<=set(tr['proposed_moves'])
            ids=tr['memory_hits']
            if g['arm'] in ['none','whole']:assert not tr['memory_added_candidates']
            if g['arm'] in ['none','local']:assert not any(x.startswith('episode_') for x in ids)
            if g['arm']=='none':assert not ids
    comparisons={}
    for arm in ARMS[1:]:
        delta=[r['delta_vs_none'][arm] for r in s['pairs']]
        comparisons[arm]={'gains':sum(d>0 for d in delta),'regressions':sum(d<0 for d in delta),'ties':sum(d==0 for d in delta)}
    pairwise={}
    outcome_score={'win':1,'draw':.5,'loss':0}
    for left_index,left in enumerate(ARMS):
        for right in ARMS[left_index+1:]:
            deltas=[outcome_score[r['outcomes'][right]]-outcome_score[r['outcomes'][left]] for r in s['pairs']]
            pairwise[left+'_vs_'+right]={'left':left,'right':right,'right_gains':sum(d>0 for d in deltas),'right_regressions':sum(d<0 for d in deltas),'ties':sum(d==0 for d in deltas)}
    by_id={g['game_id']:g for g in s['games']}
    trajectory_comparisons=[]
    for i in range(1,8):
        base=by_id[f'four_{i:02d}_none']
        for arm in ARMS[1:]:
            other=by_id[f'four_{i:02d}_{arm}']
            first=next((j+1 for j,(a,b) in enumerate(zip(base['moves'],other['moves'])) if a!=b),None)
            if first is None and len(base['moves'])!=len(other['moves']):first=min(len(base['moves']),len(other['moves']))+1
            row={'scenario':i,'arm':arm,'same_trajectory':base['moves']==other['moves'],
                 'first_divergent_ply':first,'no_memory_outcome':base['outcome'],'arm_outcome':other['outcome']}
            if first is not None:
                row['no_memory_move']=base['moves'][first-1];row['arm_move']=other['moves'][first-1]
                turn=next(t for t in other['turns'] if t['ply']==first)
                row['divergence_actor']=turn['actor']
                if turn['actor']=='agent':
                    row.update({'memory_ids_at_divergence':turn['trace']['memory_hits'],
                                'added_candidates_at_divergence':turn['trace']['memory_added_candidates'],
                                'arm_public_rationale':turn['trace']['rationale']})
            trajectory_comparisons.append(row)
    search={}
    for arm in ARMS:
        rows=[g for g in s['games'] if g['arm']==arm]
        extensions=[f['extended_continuation'] for g in rows for t in g['turns'] if t['actor']=='agent'
                    for f in t['trace']['simulation_table'].values() if f.get('extended_continuation')]
        search[arm]={'completed_depth_histogram':dict(Counter(e['completed_total_plies'] for e in extensions)),
                     'extra_node_max_observed':max((e['extra_nodes_used'] for e in extensions),default=0),
                     'actual_nonreplayed_calls':sum(g['actual_calls'] for g in rows)}
    opponent_quality={}
    for g in s['games']:
        for turn in g['turns']:
            if turn['actor']!='opponent':continue
            nodes=g['scenario']['opponent_nodes']
            key=str(nodes)
            r=opponent_quality.setdefault(key,{'calls':0,'depth_zero_returns':0,'depth_histogram':{},'unavailable_eval_returns':0,'a1_returns':0})
            r['calls']+=1;r['a1_returns']+=turn['move']=='A1'
            details='\n'.join(turn['reference']['output'])
            depths=re.findall(r'MESSAGE Speed .*?Depth (\d+)-\d+',details)
            if depths:
                depth=depths[-1];r['depth_histogram'][depth]=r['depth_histogram'].get(depth,0)+1
                r['depth_zero_returns']+=depth=='0'
            r['unavailable_eval_returns']+='Eval VAL_NONE' in details
    result={k:v for k,v in s.items() if k!='games'}
    result.update({'completed_at':now(),'comparisons_vs_none':comparisons,
                   'trajectory_comparisons':trajectory_comparisons,'actual_search':search,'all_pairwise_comparisons':pairwise,
                   'opponent_search_quality':opponent_quality,
                   'prompt_tokens_recorded':sum(g['prompt_tokens'] for g in s['games']),
                   'completion_tokens_recorded':sum(g['completion_tokens'] for g in s['games']),
                   'limits':'7 paired configs/6knownoriginalopenings; fixed training-only memories; no causal attribution from one stochastic game; failed/interrupted usage may be incomplete',
                   'protocol_sha256':__import__('hashlib').sha256((OUT/'protocol.json').read_bytes()).hexdigest()})
    if not (OUT/'final_results.json').exists():dump(OUT/'final_results.json',result)
    lines=['# 四组Memory完整对局诊断','', '28盘全部完成。固定训练后59条局部计划与15份整局复盘，Skill关闭、相同8倍本地预算，对手16/32/64节点。','',
           '| 配置 | 胜 | 和 | 负 | 得分/7 | 局部注入手数 | 整局注入手数 |','| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for arm in ARMS:
        r=s['groups'][arm];o=r['outcomes'];lines.append(f'| {LABELS[arm]} | {o.get("win",0)} | {o.get("draw",0)} | {o.get("loss",0)} | {r["score"]} | {r["local_hit_turns"]} | {r["whole_hit_turns"]} |')
    lines+=['', '[第4对回退：四份回答与工具记录](http://127.0.0.1:8876/reports/memory_four_way_20261212/regression_04.html)', '', '## 与无记忆逐对比较','']
    for a,r in comparisons.items():lines.append(f'- {LABELS[a]}：改善{r["gains"]}、回退{r["regressions"]}、相同{r["ties"]}。')
    lines+=['','## 逐对结果与首次棋序分歧','',
            '| 配置 | 无记忆 | 仅局部 | 仅整局 | 两者结合 |',
            '| --- | --- | --- | --- | --- |']
    for pair in s['pairs']:
        lines.append('| '+str(pair['index'])+' | '+' | '.join(pair['outcomes'][a] for a in ARMS)+' |')
    lines+=['','| 配置 | 比较组 | 首次分歧 | 无记忆落点 | 比较组落点 | 当手记忆注入 |',
            '| --- | --- | --- | --- | --- | --- |']
    for r in trajectory_comparisons:
        lines.append(f'| {r["scenario"]} | {LABELS[r["arm"]]} | {r["first_divergent_ply"] or "全盘相同"} | {r.get("no_memory_move","—")} | {r.get("arm_move","—")} | '+', '.join(r.get('memory_ids_at_divergence',[]))+' |')
    lines+=['','## 检索来源分布','']
    for arm in ['whole','both']:
        lines.append('- '+LABELS[arm]+'：'+json.dumps(s['groups'][arm]['whole_episode_counts'],ensure_ascii=False))
    lines+=['','## 实际搜索完成深度','']
    for arm,r in search.items():
        lines.append('- '+LABELS[arm]+'：'+json.dumps(r['completed_depth_histogram'],ensure_ascii=False)+'；额外节点最大实际使用'+str(r['extra_node_max_observed'])+'。')
    lines+=['','## 对手预算的实际局限','',
            '这次预先降低到16/32/64节点，但实测存在尚未完成有效迭代就截断（深度0、VAL_NONE）的应手，有时返回远处A1。因此仅按节点数调弱造成质量不稳定；高胜率可能反映对手过弱，不能证明记忆有效。每档统计如下：','']
    for nodes,r in opponent_quality.items():
        lines.append('- '+nodes+'节点：'+str(r['calls'])+'次应手，深度0返回'+str(r['depth_zero_returns'])+'次，VAL_NONE返回'+str(r['unavailable_eval_returns'])+'次，A1返回'+str(r['a1_returns'])+'次。')
    lines+=['','整局记忆使用已有真实gpt-6.1-sol整盘总结，加来源对局阶段序列与有序关键经验。检索按攻防特征和前两手状态，不是语义向量检索；不推荐坐标。局部机制保持上轮实现，失败角色和验证顺序问题未同时修正，避免混入其他变量。',
            '', '每组7盘来自6个已看过的原始开局，且包含对称复用，不能解释为稳定棋力或独立留出成绩。四组因落点不同而经历不同局面与模型调用数；节点和输出上限相同，实际token数不强行相等。共用同盘面的首次提议、最终决策分别调用，温度0也不保证服务完全确定。',
            '', '此轮固定记忆以隔离两层作用，原在线实验所有版本保留。没有把本轮测试再写回训练库；整局来源最终胜负只是观察，不证明某一步因果。错误不计负，额外失败/中断账单可能不完整。',
            '', '[四组结果与逐手回放](http://127.0.0.1:8876/four-way) · [全部结果JSON](./final_results.json) · [冻结协议](./protocol.json) · [整局记忆原文](./whole_frozen.json)']
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ['pairs','active']},ensure_ascii=False),flush=True)
