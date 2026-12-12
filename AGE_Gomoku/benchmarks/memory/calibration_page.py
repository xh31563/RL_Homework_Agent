"""Live read-only calibration summary, separate from formal match outcomes."""
import html
import json
from benchmarks.memory.opponent_calibration import CAL


def page():
    quality=json.loads((CAL/'quality_results.json').read_text()) if (CAL/'quality_results.json').exists() else None
    selected=json.loads((CAL/'selection.json').read_text()) if (CAL/'selection.json').exists() else None
    rows=[]
    for folder in sorted(CAL.glob('pilot_depth*')):
        depth=folder.name.replace('pilot_depth','')
        for i in range(1,4):
            g=folder/'games'/f'four_{i:02d}_none'
            if (g/'game.json').exists():
                r=json.loads((g/'game.json').read_text());state=r['outcome'];ply=r['total_moves']
            else:
                ts=sorted((g/'turns').glob('*.json'));state='运行中' if (g/'start.json').exists() else '未开始';ply=json.loads(ts[-1].read_text())['ply'] if ts else 0
            rows.append(f'<tr><td>{depth}</td><td>训练配置{i}</td><td>{state}</td><td>{ply}</td></tr>')
    return '''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="20"><title>有效搜索对手校准</title><style>body{font:15px/1.9 system-ui;background:#f3f6fa;color:#21334b}main{max-width:1150px;margin:auto;padding:25px}section{background:white;padding:24px;border-radius:12px;margin:20px 0}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:10px;border-bottom:1px solid #ddd}pre{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#176b96}</style><main><a href="/">← 实验首页</a><h1>先校准有效搜索，再冻结四组比较</h1><p><a href="/calibrated-four">正式四组结果与回放 ↗</a> · <a href="/four-way">上轮低节点实验（保留） ↗</a></p><section><h2>搜索有效性</h2><p>使用INFO MAX_DEPTH控制难度，INFO START_DEPTH=1，INFO MAX_NODE=0关闭节点截断。每次应手必须完成指定深度、给出有效评分且主变化首着与返回落点相同；未搜索的一步获胜须通过真实棋盘独立核验。校验失败保持未完成，不记作代理输棋。</p><pre>'''+html.escape(json.dumps(quality,ensure_ascii=False,indent=2))+'''</pre></section><section><h2>独立训练来源完整对局</h2><p>深度1先跑3个训练配置，无记忆、同模型和8倍工具预算。若3盘全胜则升到深度2，最多深度3；首次非全胜时冻结。若最浅档仍全负，保留有效搜索并明确难度未达到中间区间，不退回深度0或伪随机落点。校准不能保证小样本胜率稳定。</p><table><tr><th>固定深度</th><th>独立校准盘</th><th>结果</th><th>保存手数</th></tr>'''+''.join(rows)+'''</table></section><section><h2>冻结选择</h2><pre>'''+html.escape(json.dumps(selected,ensure_ascii=False,indent=2))+'''</pre><p>正式仍为7配置×4组共28盘，训练后v015记忆固定；校准盘另计，不入库，不使用正式四组成绩挑难度。搜索节点不再强制相同，对手各次搜索有足够预算完成同一固定深度；代理四组工具上限保持一致。</p></section></main>'''
