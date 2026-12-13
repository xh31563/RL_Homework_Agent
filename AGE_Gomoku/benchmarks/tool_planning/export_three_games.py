"""Export the three already-audited historical groups to a standalone viewer."""
import argparse
import json
from pathlib import Path
from collections import Counter
from benchmarks.tool_planning.audit_a_mcp import replay

HTML = """<!doctype html><html lang="zh"><meta charset="utf-8"><title>三组各30盘 · 原版棋局</title>
<style>body{font:16px system-ui;max-width:1150px;margin:24px auto;padding:16px;color:#202530;background:#f7f6f2}h1{font-size:26px}p{line-height:1.6}select,button{font:inherit;padding:7px;margin:4px}main{display:flex;gap:24px;flex-wrap:wrap}svg{width:min(94vw,590px);height:auto;background:#e7c88e;border-radius:10px}aside{flex:1;min-width:260px}pre{white-space:pre-wrap;word-break:break-word;font:14px/1.6 system-ui;background:white;padding:16px;border-radius:8px}input{width:95%}.tag{background:white;padding:12px;border-radius:8px}</style>
<h1>原版：A、单工具、A＋工具，每组30盘</h1>
<p>这是修改前已完成批次的棋谱，不是新修改版结果。对手为 Rapfi depth1；未完成表示模型输出错误中断，不能算负棋。黑棋先行，开局前缀用灰色编号。</p>
<div><select id="arm"></select><select id="game"></select></div>
<main><section><svg id="board" viewBox="0 0 640 640" role="img" aria-label="五子棋棋盘"></svg>
<div><button id="home">开局</button><button id="prev">上一步</button><button id="next">下一步</button><button id="end">最后</button><span id="ply"></span></div><input id="slider" type="range" min="0"></section>
<aside><p class="tag" id="summary"></p><p class="tag" id="status"></p><h3>当前手信息</h3><pre id="reason"></pre></aside></main>
<script id="data" type="application/json">__DATA__</script>
<script>
const data=JSON.parse(document.getElementById('data').textContent), $=id=>document.getElementById(id);
let current,step=0;const names={a:'A',tool_only:'单工具',a_tool:'A＋工具'};
function options(node,items){node.replaceChildren(...items.map(([value,label])=>{const e=document.createElement('option');e.value=value;e.textContent=label;return e}));}
function selectArm(){const group=$('arm').value;options($('game'),data.filter(g=>g.arm===group).map(g=>[g.id,g.id+' · '+g.outcome_label+' · '+(g.agent_side===1?'执黑':'执白')]));
const games=data.filter(g=>g.arm===group),count=k=>games.filter(g=>g.outcome===k).length;$('summary').textContent=names[group]+'：'+count('win')+'胜 / '+count('draw')+'和 / '+count('loss')+'负 / '+count('incomplete')+'未完成';selectGame();}
function selectGame(){current=data.find(g=>g.arm===$('arm').value&&g.id===$('game').value);step=current.moves.length;$('slider').max=step;render();}
function svg(tag,attrs){const e=document.createElementNS('http://www.w3.org/2000/svg',tag);Object.entries(attrs).forEach(([k,v])=>e.setAttribute(k,v));return e;}
function text(x,y,s,fill='#353535',size=14){const t=svg('text',{x,y,fill,'font-size':size,'text-anchor':'middle','dominant-baseline':'central'});t.textContent=s;return t;}
function render(){const b=$('board');b.replaceChildren();for(let i=0;i<15;i++){const p=40+i*40;b.append(svg('line',{x1:40,y1:p,x2:600,y2:p,stroke:'#8d7146'}),svg('line',{x1:p,y1:40,x2:p,y2:600,stroke:'#8d7146'}),text(p,20,String.fromCharCode(65+i)),text(20,p,i+1));}
current.moves.slice(0,step).forEach((m,i)=>{const x=40+(m.charCodeAt(0)-65)*40,y=40+(+m.slice(1)-1)*40,black=i%2===0;b.append(svg('circle',{cx:x,cy:y,r:17,fill:black?'#202124':'#fff',stroke:i===step-1?'#db493e':'#666','stroke-width':i===step-1?3:1}),text(x,y,i+1,i<current.opening_length?'#a0a0a0':black?'white':'#222',11));});
$('slider').value=step;$('ply').textContent=step+' / '+current.moves.length+' 手';
$('status').textContent=current.id+' · '+current.outcome_label+' · Agent '+(current.agent_side===1?'执黑':'执白')+(current.error?' · '+current.error:'');
const turn=current.turns.find(t=>t.ply===step);
$('reason').textContent=step===0?'空棋盘':step<=current.opening_length?'固定开局前缀。':turn?JSON.stringify(turn,null,2):'暂无记录';}
options($('arm'),Object.entries(names));$('arm').onchange=selectArm;$('game').onchange=selectGame;$('slider').oninput=e=>{step=+e.target.value;render()};
$('home').onclick=()=>{step=current.opening_length;render()};$('prev').onclick=()=>{step=Math.max(0,step-1);render()};$('next').onclick=()=>{step=Math.min(current.moves.length,step+1);render()};$('end').onclick=()=>{step=current.moves.length;render()};selectArm();
</script></html>"""


def export(source, destination, all_arms=False):
    schedule = json.loads((source / "schedule.json").read_text())
    games = []
    arms = ("no_a", "tool_only", "skill_only", "memory_only", "a", "a_tool", "a_skill", "a_memory") if all_arms else ("a", "tool_only", "a_tool")
    for arm in arms:
        for scenario in schedule:
            folder = source / "games" / (scenario["scenario_id"] + "_" + arm)
            rawturns = [json.loads(p.read_text()) for p in sorted((folder / "turns").glob("*.json"))]
            moves = list(scenario["opening"]["moves"])
            for t in rawturns:
                assert t["prefix"] == moves
                moves.append(t["move"])
            _, winner = replay(moves)
            full = json.loads((folder / "game.json").read_text()) if (folder / "game.json").exists() else None
            if full:
                assert full["moves"] == moves and full["winner"] == winner
            outcome = full["outcome"] if full else "incomplete"
            errors = [json.loads(p.read_text()) for p in (folder / "errors").glob("*.json")]
            assert full or errors
            turns = [{k:v for k,v in t.items() if k in ("ply","move","actor","side","rationale","review_candidates")} for t in rawturns]
            games.append(dict(id=scenario["scenario_id"],arm=arm,agent_side=scenario["agent_side"],
                moves=moves,opening_length=len(scenario["opening"]["moves"]),turns=turns,outcome=outcome,
                outcome_label={"win":"胜","draw":"和","loss":"负","incomplete":"未完成"}[outcome],
                error=errors[-1].get("error","") if errors else ""))
    packed=json.dumps(games,ensure_ascii=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    destination.parent.mkdir(parents=True,exist_ok=True)
    page = HTML
    if all_arms:
        page = page.replace("三组各30盘", "八组各30盘")
        page = page.replace("原版：A、单工具、A＋工具，每组30盘", "原版：八组各30盘，共240个场景")
        page = page.replace("const names={a:'A',tool_only:'单工具',a_tool:'A＋工具'};",
            "const names={no_a:'无 A',tool_only:'单工具',skill_only:'单 Skill',memory_only:'单 Memory',a:'有 A',a_tool:'A＋工具',a_skill:'A＋Skill',a_memory:'A＋Memory'};")
    destination.write_text(page.replace("__DATA__",packed))
    print(json.dumps({a:dict(Counter(g["outcome"] for g in games if g["arm"]==a)) for a in arms}))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",required=True,type=Path);parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--all-arms", action="store_true")
    a=parser.parse_args();export(a.source,a.output,a.all_arms)
