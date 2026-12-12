"""Render exact-prompt control divergence without new model requests."""
import html
import json
from benchmarks.memory.opponent_calibration import MAIN
from benchmarks.memory.four_way import dump


def main():
    records={};columns=[]
    for arm in ['none','local']:
        g=json.loads((MAIN/'games'/f'four_01_{arm}'/'game.json').read_text())
        t=next(t for t in g['turns'] if t['ply']==15)
        records[arm]={'outcome':g['outcome'],'total_moves':g['total_moves'],'turn':t}
        title='无记忆' if arm=='none' else '仅局部'
        columns.append('<section><h2>'+title+'：'+t['move']+'（'+g['outcome']+'）</h2><p>完整候选：'
            +html.escape(', '.join(t['trace']['proposed_moves']))+'</p><p>'+html.escape(t['trace']['rationale'])
            +'</p><a href="/calibrated-four/game?game=four_01_'+arm+'&step=15">跳转第15手棋盘</a>'
            +'<details><summary>完整模拟表</summary><pre>'
            +html.escape(json.dumps(t['trace']['simulation_table'],ensure_ascii=False,indent=2))+'</pre></details></section>')
    a=records['none']['turn'];b=records['local']['turn']
    checks={'same_candidates':a['trace']['proposed_moves']==b['trace']['proposed_moves'],
            'same_simulation':a['trace']['simulation_table']==b['trace']['simulation_table'],
            'same_first_user_prompt':a['calls'][0]['user']==b['calls'][0]['user'],
            'same_final_user_prompt':a['calls'][-1]['user']==b['calls'][-1]['user'],
            'same_final_system_prompt':a['calls'][-1]['system']==b['calls'][-1]['system']}
    assert all(checks.values())
    if not (MAIN/'config01_comparison.json').exists():dump(MAIN/'config01_comparison.json',{'checks':checks,'records':records})
    notes=['无记忆负、仅局部胜。但仅局部全盘零文字注入、零候选补充，不能把这次终局差异归因于记忆内容。',
           '前14手棋序相同，第15手首次分歧：无记忆L9、仅局部J11。两组该手候选、模拟表、首次提议、最终系统与用户提示逐字相同，独立最终请求却给出了不同回答。温度0不保证服务输出完全确定。',
           '下列回答保留原文；独立模型调用差异能够传导到整盘结果。本轮没有同盘重复实验，不能估计这种波动的概率。']
    page='''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>第1对零命中差异</title><style>body{font:14px/1.9 system-ui;background:#f3f6fa;color:#21334b}main{max-width:1250px;margin:auto;padding:22px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px}section{background:white;padding:22px;margin:15px 0;border-radius:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:500px;overflow:auto}a{color:#176b96}@media(max-width:800px){.grid{grid-template-columns:1fr}}</style><main><a href="/calibrated-four">返回四组结果</a><h1>第1对：仅局部获胜，但全盘零记忆参与</h1><section>'''
    page+=''.join('<p>'+html.escape(n)+'</p>' for n in notes)+'</section><div class="grid">'+''.join(columns)+'</div></main>'
    (MAIN/'config01_comparison.html').write_text(page)


if __name__=='__main__':main()
