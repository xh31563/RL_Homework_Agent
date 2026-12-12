"""Read-only live progress for full-game online memory learning."""
import html
import json
from collections import Counter
from pathlib import Path

from benchmarks.memory.online_sol import OUT


def status():
    games=[];active=[]
    for folder in sorted((OUT/'games').glob('*')):
        if (folder/'game.json').exists():games.append(json.loads((folder/'game.json').read_text()))
        elif (folder/'start.json').exists():
            r=json.loads((folder/'start.json').read_text());turns=sorted((folder/'turns').glob('*.json'))
            active.append({'game_id':r['game_id'],'last_saved_ply':json.loads(turns[-1].read_text())['ply'] if turns else len(r['scenario']['opening_moves'])})
    groups={}
    for name,rows in [('train',[g for g in games if g['phase']=='train']),
                      ('no_memory',[g for g in games if g['phase']=='test' and g['arm']=='no_memory']),
                      ('memory',[g for g in games if g['phase']=='test' and g['arm']=='memory'])]:
        outcomes=Counter(g['outcome'] for g in rows)
        groups[name]={'completed':len(rows),'target':15,'outcomes':dict(outcomes),
                      'score':outcomes['win']+.5*outcomes['draw'],'actual_calls_saved':sum(g['actual_calls'] for g in rows)}
    versions=sorted((OUT/'memory_versions').glob('v*.json'));latest=json.loads(versions[-1].read_text()) if versions else {'version':0,'plans':[]}
    by_id={g['game_id']:g for g in games}
    pairs=[];scores={'win':1,'draw':.5,'loss':0}
    for index in range(1,16):
        a=by_id.get(f'test_{index:02d}_no_memory');b=by_id.get(f'test_{index:02d}_memory')
        update_path=OUT/'games'/f'test_{index:02d}_memory'/'memory_update.json'
        update=json.loads(update_path.read_text()) if update_path.exists() else None
        pairs.append({'index':index,'no_memory':a['outcome'] if a else None,
                      'memory':b['outcome'] if b else None,
                      'delta':scores[b['outcome']]-scores[a['outcome']] if a and b else None,
                      'memory_version':b.get('memory_version') if b else None,
                      'memory_update':update,
                      'injected_turns':sum(bool(t.get('trace',{}).get('memory_hits')) for t in b['turns']) if b else None})
    memory_games=[g for g in games if g['phase']=='test' and g['arm']=='memory']
    return {'groups':groups,'completed_games':len(games),'target_games':45,'active':active,'pairs':pairs,
            'memory_version':latest['version'],'plans':len(latest['plans']),
            'memory_injected_turns':sum(bool(t.get('trace',{}).get('memory_hits')) for g in memory_games for t in g['turns']),
            'memory_updates_pending':[g['game_id'] for g in memory_games if not (OUT/'games'/g['game_id']/'memory_update.json').exists()],
            'completed':(OUT/'complete.json').exists(),'games':games,
            'error_records':len(list((OUT/'games').glob('*/errors/*.json')))}


def paired_section(s):
    rows=[]
    for p in s['pairs']:
        cells=[]
        for arm in ['no_memory','memory']:
            outcome=p[arm]
            cells.append(f'<td><a href="/online/game?game=test_{p["index"]:02d}_{arm}">{outcome} ↗</a></td>' if outcome else '<td>尚未完成</td>')
        delta=p['delta'];comparison='待配对' if delta is None else '改善' if delta>0 else '回退' if delta<0 else '相同'
        update=p['memory_update'];written=f'v{update["after"]:03d} / +{update["plans_added"]}条' if update else '等待写入' if p['memory'] else '—'
        rows.append(f'<tr><td>{p["index"]:02d}</td>'+''.join(cells)+f'<td>{comparison}</td><td>{p["memory_version"] if p["memory_version"] is not None else "—"}</td><td>{p["injected_turns"] if p["injected_turns"] is not None else "—"}</td><td>{written}</td></tr>')
    return '<section><h2>逐对结果与实际记忆注入</h2><p>已完成记忆组累计注入 '+str(s['memory_injected_turns'])+' 手；待总结写入：'+html.escape('、'.join(s['memory_updates_pending']) or '无')+'。</p><div class="scroll"><table><thead><tr><th>配置</th><th>无Memory</th><th>在线Memory</th><th>胜负变化</th><th>读入版本</th><th>注入手数</th><th>赛后写入版本／新增经验</th></tr></thead><tbody>'+''.join(rows)+'</tbody></table></div><p class="note">只有两盘均完成才比较胜负；零文字注入仍可能发生候选补充；需同时核对两条路径。每盘结束总结后写入新版本，后续启动的盘读取更新；在途盘保持开局前版本。</p></section>'


def page():
    s=status();rows=[]
    for name,label in [('train','训练（独立采集后汇总）'),('no_memory','测试：无Memory'),('memory','测试：有Memory，继续写入')]:
        r=s['groups'][name];o=r['outcomes'];rows.append(f'<tr><th>{label}</th><td>{r["completed"]}/15</td><td>{o.get("win",0)}</td><td>{o.get("draw",0)}</td><td>{o.get("loss",0)}</td><td>{r["score"]} / {r["completed"]}</td></tr>')
    games=[]
    for g in s['games']:
        games.append(f'<tr><td><a href="/online/game?game={g["game_id"]}">{g["game_id"]} 棋盘回放 ↗</a></td><td>{g["outcome"]}</td><td>{g["total_moves"]}</td><td>{g["scenario"]["opponent_nodes"]}</td><td>{g.get("memory_version")}</td><td>{g["actual_calls"]}</td></tr>')
    progress='已完成 · <a href="/memory">查看全部118条Memory ↗</a> · <a href="/reports/memory_sol61_8x_20261212/REPORT.md">完整报告 ↗</a> · <a href="/reports/memory_sol61_8x_20261212/postmortem.html">第15对回退复盘 ↗</a>' if s['completed'] else '运行中，页面每20秒刷新'
    document = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="20"><title>6.1-sol记忆 · 完整对局</title><style>body{background:#f3f6fa;color:#21334b;font:14px/1.8 system-ui;margin:0}main{max-width:1180px;margin:auto;padding:25px}section{padding:24px;background:white;border:1px solid #dce5ee;border-radius:12px;margin:20px 0}table{width:100%;border-collapse:collapse}th,td{text-align:left;border-bottom:1px solid #e1e8ef;padding:12px}.scroll{overflow:auto}a{color:#176b96}.note{color:#63778e;font-size:12px}pre{white-space:pre-wrap}h1{font-size:29px}</style><main><a href="/">← 实验首页</a><h1>6.1-sol经验总结＋8倍搜索 · 完整对局</h1><p>'''+progress+f''' · 完成{s['completed_games']}/45盘 · 记忆版本v{s['memory_version']:03d} · {s['plans']}条新计划</p><section><h2>实际对局胜负</h2><div class="scroll"><table><thead><tr><th>组别</th><th>完成</th><th>胜</th><th>和</th><th>负</th><th>得分／已完成盘数</th></tr></thead><tbody>'''+''.join(rows)+'''</tbody></table></div><p class="note">这是完整对局结果，不再是棋题评价差。运行错误不计作输棋；未完成样本不参与胜率。最终比较同15个开局／执子／对手预算配置。</p></section>
<section><h2>本轮设置</h2><p>先15盘新训练，再15盘有Memory与15盘无Memory测试。DeepSeek Flash使用可靠的普通JSON决策，2400 token回答上限；5候选、3步基础验证＋每候选112额外节点（合计上限128，为基础16的8倍），12步目标受预算约束。Skill关闭。8倍指本地搜索上限，不是模型内部推理时长。</p><p>15盘训练独立采集后，由gpt-6.1-sol逐盘总结写入15个版本；测试时3个记忆对局并行，每盘只读取开局前版本，完成并总结后新版本才供后续排队对局使用。旧519条与373条经验均保留，本轮新库从空开始。对手为固定Rapfi三档节点预算128/512/2048，训练与测试使用不同官方开局编号。</p><p class="note">这是异步在线学习轨迹，后期对局可能受先前测试经历影响，不能称为冻结记忆的独立留出成绩。开启内部思考的网关试运行反复耗尽预算无答案，已单独归档并排除，正式样本两组统一关闭；部分中断请求用量不可恢复，最终成本不声称完全精确。</p></section><section><h2>正在进行／等待恢复</h2><pre>'''+html.escape(json.dumps(s['active'],ensure_ascii=False,indent=2))+'''</pre></section><section><h2>已完成对局轨迹</h2><div class="scroll"><table><thead><tr><th>对局</th><th>结果</th><th>总手数</th><th>对手节点</th><th>读入记忆版本</th><th>模型请求</th></tr></thead><tbody>'''+''.join(games)+'''</tbody></table></div></section></main></html>'''

    return document.replace('<section><h2>本轮设置', paired_section(s)+'<section><h2>本轮设置', 1)


def game_page(game_id):
    import re
    if not re.fullmatch(r'(train|test)_\d{2}_(memory|no_memory)',game_id):raise ValueError('Invalid game')
    folder=OUT/'games'/game_id
    if (folder/'game.json').exists():game=json.loads((folder/'game.json').read_text())
    else:
        start=json.loads((folder/'start.json').read_text());turns=[json.loads(p.read_text()) for p in sorted((folder/'turns').glob('*.json'))]
        game={**start,'moves':start['scenario']['opening_moves']+[r['move'] for r in turns],'turns':turns,'outcome':'running'}
    summary=json.loads((folder/'memory_update.json').read_text()) if (folder/'memory_update.json').exists() else None
    reflection=None
    if (folder/'sol61_summary_response.json').exists():
        raw=json.loads((folder/'sol61_summary_response.json').read_text())
        reflection=''.join(c.get('text','') for o in raw['output'] if o.get('type')=='message' for c in o.get('content',[]) if c.get('type')=='output_text')
    data=json.dumps({'game':game,'reflection':reflection,'update':summary},ensure_ascii=False).replace('</','<\\/')
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>完整对局回放</title><style>body{font:14px/1.8 system-ui;background:#f3f6fa;color:#21334b;margin:0}main{max-width:1250px;margin:auto;padding:22px}.layout{display:grid;grid-template-columns:450px 1fr;gap:24px}canvas{background:#eed6ad;width:100%;border-radius:10px}section{padding:20px;background:white;border:1px solid #dce5ed;border-radius:10px;margin:15px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.8 monospace;max-height:450px;overflow:auto}button,input{padding:8px}a{color:#176b96}@media(max-width:850px){.layout{grid-template-columns:1fr}}input[type=range]{width:65%}</style><main><a href="/online">← 在线实验进度</a><h1 id="title"></h1><p id="meta"></p><div class="layout"><div><canvas id="board" width="650" height="650"></canvas><p><button id="prev">上一手</button><input id="step" type="range" min="0"><button id="next">下一手</button></p><b id="position"></b></div><div><section><h2>本手真实决策</h2><pre id="answer"></pre></section><section><h2>记忆与实际搜索</h2><pre id="memory"></pre></section></div></div><section><h2>6.1-sol赛后总结与记忆写入</h2><pre id="reflection"></pre></section></main><script id="data" type="application/json">'''+data+'''</script><script>
const d=JSON.parse(document.getElementById('data').textContent),g=d.game,$=id=>document.getElementById(id);$('title').textContent=g.game_id;$('meta').textContent='结果：'+g.outcome+' · 代理执'+(g.scenario.agent_side===1?'黑':'白')+' · 对手节点预算'+g.scenario.opponent_nodes+' · 开局前记忆版本'+g.memory_version;$('step').max=g.moves.length;const requestedStep=new URLSearchParams(location.search).get('step');$('step').value=requestedStep!==null?Math.max(0,Math.min(g.moves.length,Number(requestedStep)||0)):g.moves.length;$('reflection').textContent=d.reflection||'尚未赛后总结；无Memory对照不会写入。';
function draw(){const n=+$('step').value,c=$('board').getContext('2d'),o=59,s=38;c.clearRect(0,0,650,650);c.lineWidth=1;for(let i=0;i<15;i++){let p=o+s*i;c.strokeStyle='#a58a62';c.beginPath();c.moveTo(o,p);c.lineTo(o+14*s,p);c.moveTo(p,o);c.lineTo(p,o+14*s);c.stroke();c.fillStyle='#40536b';c.font='14px system-ui';c.textAlign='center';c.fillText(String.fromCharCode(65+i),p,30);c.fillText(i+1,29,p+4)}for(let i=0;i<n;i++){let m=g.moves[i],x=o+(m.charCodeAt(0)-65)*s,y=o+(parseInt(m.slice(1))-1)*s;c.beginPath();c.arc(x,y,15,0,Math.PI*2);c.fillStyle=i%2?'#fff':'#25364c';c.fill();c.stroke();c.fillStyle=i%2?'#25364c':'#fff';c.font='11px system-ui';c.fillText(i+1,x,y+4)}let t=g.turns.find(t=>t.ply===n);$('position').textContent=n+'/'+g.moves.length+'手 · '+(g.moves[n-1]||'空盘');$('answer').textContent=t?(t.actor==='agent'?JSON.stringify({move:t.move,reason:t.trace.rationale,fast_path:t.trace.fast_path},null,2):'对手Rapfi落点：'+t.move):'官方固定开局';$('memory').textContent=t?.actor==='agent'?JSON.stringify({memory_hits:t.trace.memory_hits,plans:t.trace.memory_plan_evidence,simulation_budget:t.trace.simulation_budget,diagnostics:t.memory_diagnostics},null,2):'该手没有代理记忆查询';}
$('step').oninput=draw;$('prev').onclick=()=>{$('step').value=Math.max(0,+$('step').value-1);draw()};$('next').onclick=()=>{$('step').value=Math.min(g.moves.length,+$('step').value+1);draw()};draw();</script></html>'''


if __name__=='__main__':
    data=status();(OUT/'progress.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n');(OUT/'完整对局进度.html').write_text(page());print(json.dumps({k:v for k,v in data.items() if k!='games'},ensure_ascii=False))
