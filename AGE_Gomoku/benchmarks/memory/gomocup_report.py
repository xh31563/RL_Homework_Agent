"""Render the frozen external experiment, including unfavorable results."""
from __future__ import annotations
import html
import json
from collections import Counter
from benchmarks.memory.gomocup_external import OUT, sha, write_new
from benchmarks.memory.trace_dashboard import word_diff

KIND={'none':'无命中','conditional_lesson':'固定条件原则','geometric_case':'历史几何案例'}


def board_svg(moves,a,b):
    elements=['<svg viewBox="0 0 420 420" role="img" aria-label="15乘15棋盘"><rect width="420" height="420" fill="#eed7b0" rx="8"/>']
    for i in range(15):
        p=42+24*i
        elements += [f'<path d="M42 {p}H378 M{p} 42V378" stroke="#b99b70" stroke-width=".7"/>',
                     f'<text x="{p}" y="24" text-anchor="middle" font-size="11">{chr(65+i)}</text>',
                     f'<text x="20" y="{p+4}" text-anchor="middle" font-size="11">{i+1}</text>']
    for i,m in enumerate(moves):
        x=42+24*(ord(m[0])-65);y=42+24*(int(m[1:])-1)
        elements.append(f'<circle cx="{x}" cy="{y}" r="10" fill="'+('#26344a' if i%2==0 else '#fff')+'" stroke="#718096" stroke-width=".5"/>')
    for m,c,r in [(a,'#bc6546',12),(b,'#008471',15)]:
        x=42+24*(ord(m[0])-65);y=42+24*(int(m[1:])-1)
        elements.append(f'<circle cx="{x}" cy="{y}" r="{r}" fill="none" stroke="{c}" stroke-width="3"/>')
    return ''.join(elements)+'</svg>'


def main():
    qs=json.loads((OUT/'questions.json').read_text())['questions']
    s=json.loads((OUT/'summary.json').read_text());d=json.loads((OUT/'summary_deep.json').read_text());f=json.loads((OUT/'followup_summary.json').read_text())
    primary={r['puzzle_id']:r for r in s['rows']};deep={r['puzzle_id']:r for r in d['rows']}
    notes={r['puzzle_id']:r for r in f['memory']};checks={r['puzzle_id']:r for r in f['changed_answer_checks']}
    out=['# Gomocup独立30题：无Skill的Memory配对评测','',
         '已完成：30个新局面、60次决策、120次真实模型请求，无失败/重试。仅切换Memory，未改模型、核心或记忆内容。',
         '', '## 结果','',
         '| 指标 | 无Memory | 有Memory |','| --- | --- | --- |',
         f"| 预设主指标：评价损失≤100 | {s['arms']['no_memory']['near_optimal']}/30 | {s['arms']['memory']['near_optimal']}/30 |",
         f"| 严格阈值≤50 | {s['arms']['no_memory']['within_50']}/30 | {s['arms']['memory']['within_50']}/30 |",
         f"| 宽松阈值≤200 | {s['arms']['no_memory']['within_200']}/30 | {s['arms']['memory']['within_200']}/30 |",
         f"| 外部搜索top1一致 | {s['arms']['no_memory']['reference_top1']}/30 | {s['arms']['memory']['reference_top1']}/30 |",
         f"| 4倍评判预算复核，损失≤100 | {d['arms']['no_memory']['near_optimal']}/30 | {d['arms']['memory']['near_optimal']}/30 |",'',
         '主指标的合格含义：在固定外部搜索预算下，所选行动的续局评价距本次评估候选中的最高值≤100个引擎分。它不是专家标准答案、全局最优证明或完整对局胜率。top1一致率会偏好唯一引擎下法，因此列为次指标。',
         '',f"两组{s['same_move']}/30题落点相同。主指标一进一退，精确配对检验p={s['paired_exact_two_sided_p']}。不能据此声称Memory改善棋力。",'',
         '事后4倍预算得到22/30→23/30，唯一新增合格仍是无记忆命中的第30题。主指标的“接近最优”只相对本次评估的候选；例如第5题加深搜索后所有评估候选都可能败势，损失很小不代表局面可赢。精确配对p值仅作描述，未按共享开局校正，不用于宣称显著性。','',
         '## 选题与难度','',
         '从Gomocup 2026官网结果压缩包中仅读取Freestyle15_1和Freestyle15_2；共12,984个PSQ文件，7个重复坐标记录解析时排除。校验合法棋序及非终局，排除一步胜、对手一步胜和本方7步内连续冲四胜；没有关闭被测引擎的通用工具。',
         '按固定哈希顺序筛查141个局面，外部Rapfi搜索分层：窄选择攻防、多候选攻防、接近均势中盘各10题。30盘不同来源、旋转翻转全盘去重、与既有经验来源和旧题位置隔离；12个官方开局均有覆盖。同开局并非独立样本，因此不把30题当成30个完全独立开局。选题不看Memory命中，也不看模型结果。',
         '所选局面为12–40手。这里的难度是外部搜索的行动差距分层，不是人类棋力等级；实测主指标基线21/30，已避开原题库接近满分的天花板。',
         '', '| 分层 | 无Memory合格 | 有Memory合格 |','| --- | --- | --- |']
    for k,v in s['strata'].items():out.append(f"| {k} | {v['no_memory']}/10 | {v['memory']}/10 |")
    out += ['', '## 为什么仍没有可靠增益','',
            '最终19题注入记忆：16题为固定条件原则、3题为历史几何案例；11题无命中。19道命中题有16道落点未变。',
            '3道几何案例的建议都进入模型候选，但最终均未采用：第5题F9、第8题G11、第17题H3。第5题的记忆候选占了名额，E9从原候选中消失，最终改选D10；这是需要保留复盘的候选挤占现象。',
            '第14题和第23题在条件提示下更偏防守，存在行为变化，不能说Memory绝对没有影响。但一次生成和有限搜索不能证明稳定收益，且条件提示来自手写原则与已有扫描事实。',
            '预设主指标唯一改善第30题没有记忆命中，首次请求完全相同；其落点改变不能算作检索经验的贡献。第3、9、27题也无命中却改变回答，说明temperature=0仍存在返回波动。',
            '第5题在初次评判中E9损失87、D10损失103，形成一题回退；加深续局搜索后E9和D10均被搜索判为败势，分别-29977、-29979。该边界回退不能视为稳定棋力退化。',
            '', '## 运行与评判边界','',
            '被测模型deepseek-v4.1-flash-mb，temperature=0，thinking关闭，每次最多1200输出tokens。两组共用最终核心，Skill路由、提示、专项检查和候选补入均关闭；通用感知、深度2模拟、连续冲四证明、安全门保留。允许全棋盘合法空点，避免原候选半径限制。记忆为冻结519条，测试中不写入。',
            '外部Rapfi为公开参赛引擎源码的本机ARM64编译版，commit 1387d11312190ec66665d361ff07a7c70221b78a，使用独立classical model260809，非NNUE、非2026比赛原二进制。每次评判独立进程、单线程、空置换表；来源、模型、二进制及配置哈希保留。',
            '选题用15万节点、3候选；预设评分用100万节点找参考候选，然后对参考候选及两版落点逐个用60万节点评估对方续局，得分统一取反为原执子方视角。相同落点共享同一评分。评分后发现有限搜索不稳定，另外完整运行4倍预算作为事后敏感性检查，保留两个结果，不覆盖原评分。没有新增模型题目或选择有利评分替代主指标。',
            '有限引擎分值尤其在发现长杀时会跳变；原始均值含杀棋哨兵数值，不适合作为线性收益。报告主要看合格数、阈值敏感性、落点和证据；不能将引擎WINRATE字段当作本项目真实胜率。',
            '', '## 运行修复留痕','',
            '本机缺CMake，下载超时后直接按官方CMake核心源文件列表用Clang编译；参数与构建脚本保留。NNUE下载未成功，事前固定为已取得的2026传统评估模型。',
            '选题阶段适配了Rapfi的±M杀棋输出；早期筛查缓存有14条负杀棋分支使用32000基值，其中最终题目包含3条，之后统一30000。只影响绝对负杀棋哨兵，不改变这些局面的分层或是否选入；不修改历史缓存。正式评分全部使用修正解析器。',
            '首轮60个子进程因脚本启动缺项目import路径，在API调用之前退出；改为模块启动后正常运行，原日志保留。科学输入与核心未变化；修复记录见runner_repair.json。',
            '', '## 逐题结果','',
            '| 题号 | 分层 | 无Memory落点/损失 | 有Memory落点/损失 | 记忆 | 4倍预算损失（无/有） |',
            '| --- | --- | --- | --- | --- | --- |']
    cards=[]
    for q in qs:
        pid=q['puzzle_id'];r=primary[pid];rd=deep[pid];a=r['answers']['no_memory'];b=r['answers']['memory'];da=rd['answers']['no_memory'];db=rd['answers']['memory'];n=notes[pid]
        out.append(f"| {pid} | {q['stratum_cn']} | {a['move']} / {a['regret']} | {b['move']} / {b['regret']} | {KIND[n['kind']]} | {da['regret']} / {db['regret']} |")
        left=json.loads((OUT/'results/no_memory'/(pid+'.json')).read_text());right=json.loads((OUT/'results/memory'/(pid+'.json')).read_text())
        title=f"{pid} · {q['stratum_cn']} · {KIND[n['kind']]}"
        summary=f"无Memory {a['move']}（损失{a['regret']}），有Memory {b['move']}（损失{b['regret']}）；"+('落点相同。' if r['same_move'] else '落点不同。')
        if n['kind']=='none':summary+='本题没有记忆注入，答案差异不能归因于实际检索内容。'
        elif n['suggestions']:summary+='历史建议'+ '/'.join(n['suggestions'])+'进入候选但未被最终采用。'
        else:summary+='注入固定条件原则，当前威胁坐标与通用感知重合。'
        summary+=f"4倍外部预算后的损失为{da['regret']} / {db['regret']}，原评判保留。"
        if pid in checks:summary+=f"仅比较两落点的加深评分差（有−无）为{checks[pid]['memory_minus_no_memory']}。"
        diff=word_diff(left['calls'][-1]['response_content'],right['calls'][-1]['response_content'])
        firstdiff=word_diff(left['calls'][0]['response_content'],right['calls'][0]['response_content'])
        esc=html.escape
        def pane(d):return '<div class="pair"><pre>'+d['left']+'</pre><pre>'+d['right']+'</pre></div>'
        cards.append(f'<article id="{pid}"><h2>{esc(title)}</h2><div class="context">'+board_svg(q['moves'],a['move'],b['move'])+f'<div><p>已落{len(q["moves"])}手 · 当前执'+('黑' if len(q['moves'])%2==0 else '白')+f'</p><h3>无Memory {a["move"]} → 有Memory {b["move"]}</h3><p>{esc(summary)}</p><p class="source">{esc(q["source"]["archive_member"])}<br>{esc(" / ".join(q["source"]["players"]))}</p><p>橙圈：无Memory；绿圈：有Memory</p></div></div><p class="hint">'+esc('\n'.join(n['warnings']) or '无记忆注入')+'</p><details><summary>候选分析返回差异</summary>'+pane(firstdiff)+'</details><details open><summary>最终回答返回差异</summary>'+pane(diff)+'</details><details><summary>外部候选评分与4倍预算复核</summary><pre>'+esc(json.dumps({'primary':r,'deeper':rd},ensure_ascii=False,indent=2))+'</pre></details></article>')
    out += ['', '## 文件入口','',
            '- [30题可视化结果](./Gomocup30题结果.html)：棋盘、两份真实返回、差异高亮、外部评分。',
            '- [预设协议](./protocol.json)、[冻结题目](./questions.json)、[主结果](./summary.json)、[加深结果](./summary_deep.json)、[机制审计](./followup_summary.json)。',
            '- [官方来源](https://gomocup.org/results/gomocup-result-2026/)，[源码](https://github.com/dotb1ue/rapfi)，报告下sources/与judge/保留可复核证据。','',
            '结论：新来源已经降低了原Skill题库的耦合和满分天花板，但当前Memory仍未显示可靠增益。不能继续靠换题保证成功，也不能把这轮结果外推为所有记忆机制都没有价值。']
    (OUT/'REPORT.md').write_text('\n'.join(out)+'\n')
    metrics=f'<div class="metrics"><div>主指标：无 / 有<strong>{s["arms"]["no_memory"]["near_optimal"]} / {s["arms"]["memory"]["near_optimal"]}</strong>各30题，损失≤100</div><div>最终落点相同<strong>{s["same_move"]} / 30</strong>有差异不等于有收益</div><div>记忆注入<strong>19 / 30</strong>16条原则 · 3道案例</div><div>4倍评判预算<strong>{d["arms"]["no_memory"]["near_optimal"]} / {d["arms"]["memory"]["near_optimal"]}</strong>事后敏感性检查</div></div>'
    page='''<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Gomocup · Memory独立30题</title><style>
body{margin:0;background:#f2f5f9;color:#21334b;font:14px/1.8 system-ui,-apple-system,"PingFang SC",sans-serif}main{max-width:1180px;margin:auto;padding:30px}h1{font-size:32px}h2{font-size:19px}.intro,article{background:white;border:1px solid #dce5ed;padding:25px;border-radius:12px;margin:20px 0}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.metrics div{background:#eaf3f4;padding:18px;border-radius:8px;font-size:12px}.metrics strong{display:block;font-size:28px}.context{display:grid;grid-template-columns:260px 1fr;gap:28px}svg{width:260px;height:260px}.source{color:#60748d;font-size:12px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:14px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f7f9fc;border:1px solid #e5ebf2;padding:15px;font:12px/1.9 ui-monospace,monospace;max-height:450px;overflow:auto}.removed{background:#ffe0cc}.added{background:#c7eedc}.hint{padding:12px;background:#edf7f3;white-space:pre-wrap;font-size:12px}summary{cursor:pointer;padding:8px 0;font-weight:600}a{color:#206f9b}nav{display:flex;flex-wrap:wrap;gap:10px;margin:15px 0}nav a{padding:3px 8px;background:#e9eef5;border-radius:4px}@media(max-width:700px){main{padding:15px}.metrics{grid-template-columns:1fr 1fr}.context,.pair{grid-template-columns:1fr}article{padding:17px}h1{font-size:25px}}
</style><main><p>GOMOCUP 2026 · 真实棋谱 · 无Skill · 冻结经验</p><h1>Memory 独立30题结果</h1>'''+metrics+'<section class="intro"><b>没有显示可靠收益。</b><p>预设主指标21/30 → 21/30，一进一退。唯一新增合格题没有记忆命中。外部引擎是有限搜索评判，不是全局正确答案；4倍预算结果一起保留。</p><p>棋盘、候选分析、最终回答与逐题评分均来自保存记录。高亮是模型公开返回的文字差异，不是内部完整思维链，也不是因果证据。</p><a href="REPORT.md">完整报告与限制</a> · <a href="questions.json">题目及来源</a> · <a href="protocol.json">预设协议</a><nav>'+''.join(f'<a href="#{q["puzzle_id"]}">{i+1:02d}</a>' for i,q in enumerate(qs))+'</nav></section>'+''.join(cards)+'</main></html>'
    (OUT/'Gomocup30题结果.html').write_text(page)
    # Presentation is reproducible; scientific inputs/results stay append-only.
    (OUT/'report_manifest.json').write_text(json.dumps({'report_sha256':sha(OUT/'REPORT.md'),'html_sha256':sha(OUT/'Gomocup30题结果.html'),'primary_summary_sha256':sha(OUT/'summary.json'),'deep_summary_sha256':sha(OUT/'summary_deep.json')},indent=2)+'\n')


if __name__=='__main__':main()
