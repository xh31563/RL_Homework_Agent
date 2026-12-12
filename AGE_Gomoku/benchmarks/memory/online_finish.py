"""Final full-game results, not tactical-puzzle grades; requires45 completed games."""
import json
import statistics
from collections import Counter
from pathlib import Path

from benchmarks.memory.online_sol import OUT,dump,sha
from benchmarks.memory.online_report import status


def main():
    state=status()
    if not state['completed'] or state['completed_games']!=45:raise RuntimeError('45games not completed yet')
    games={g['game_id']:g for g in state['games']};pairs=[]
    score={'win':1,'draw':.5,'loss':0}
    for i in range(1,16):
        a=games[f'test_{i:02d}_no_memory'];b=games[f'test_{i:02d}_memory']
        assert a['scenario']==b['scenario']
        pairs.append({'scenario':a['scenario'],'no_memory':a['outcome'],'memory':b['outcome'],
                      'score_delta':score[b['outcome']]-score[a['outcome']],
                      'no_memory_moves':a['total_moves'],'memory_moves':b['total_moves'],
                      'memory_start_version':b['memory_version'],
                      'actual_memory_hit_turns':sum(bool(t.get('trace',{}).get('memory_hits')) for t in b['turns'])})
    versions=[json.loads(p.read_text()) for p in sorted((OUT/'memory_versions').glob('v*.json'))]
    from benchmarks.memory.online_recall_audit import audit
    recall=audit()
    search={}
    for arm in ['no_memory','memory']:
        turns=[t for g in games.values() if g['phase']=='test' and g['arm']==arm
               for t in g['turns'] if t['actor']=='agent']
        extensions=[f['extended_continuation'] for t in turns
                    for f in t['trace'].get('simulation_table',{}).values()
                    if f.get('extended_continuation')]
        search[arm]={'agent_turns':len(turns),
                     'fast_path_turns':sum(bool(t['trace'].get('fast_path')) for t in turns),
                     'candidate_checks':len(extensions),
                     'completed_depth_histogram':dict(Counter(f['completed_total_plies'] for f in extensions)),
                     'budget_exhausted_checks':sum(bool(f['budget_exhausted']) for f in extensions)}
    result={'status':'complete','groups':state['groups'],'pairs':pairs,'total_complete_games':45,
            'memory_final_version':versions[-1]['version'],'memory_final_plans':len(versions[-1]['plans']),
            'summarizer_models':dict(Counter(s['summarizer_model'] for s in versions[-1]['summaries'])),
            'paired_gains':sum(p['score_delta']>0 for p in pairs),'paired_regressions':sum(p['score_delta']<0 for p in pairs),
            'paired_ties':sum(p['score_delta']==0 for p in pairs),'known_formal_calls':sum(g['actual_calls'] for g in games.values()),
            'retrieval_audit':{k:v for k,v in recall.items() if k!='games'},
            'actual_search':search,
            'actual_memory_injected_turns':sum(p['actual_memory_hit_turns'] for p in pairs),
            'zero_injection_pairs':sum(p['actual_memory_hit_turns']==0 for p in pairs),
            'known_formal_prompt_tokens':sum(g['prompt_tokens'] for g in games.values()),
            'known_formal_completion_tokens':sum(g['completion_tokens'] for g in games.values()),
            'cost_limits':'additional failed/interrupted requests may have unknown usage; do not treat unrecorded as zero',
            'interpretation':'asynchronous online learning, not frozen heldout independent test;15paired configurations only'}
    dump(OUT/'final_results.json',result)
    lines=['# 6.1-sol经验总结＋8倍搜索：15盘训练、30盘完整对局','',
           '已完成全部45盘。结果来自合法15×15自由五子棋完整终局，不是棋题评价差。',
           '', '| 阶段 | 完成 | 胜 | 和 | 负 | 得分 |','| --- | ---: | ---: | ---: | ---: | ---: |']
    for key,label in [('train','新训练'),('no_memory','测试无Memory'),('memory','测试在线Memory')]:
        r=result['groups'][key];o=r['outcomes'];lines.append(f"| {label} | {r['completed']} | {o.get('win',0)} | {o.get('draw',0)} | {o.get('loss',0)} | {r['score']}/15 |")
    lines+=['',f"配对：改善{result['paired_gains']}组、回退{result['paired_regressions']}组、相同{result['paired_ties']}组。",
            f"实际注入记忆共{result['actual_memory_injected_turns']}手；{result['zero_injection_pairs']}/15盘全盘零注入。零文字注入盘仍可能发生候选补充，需同时检查两条路径；详见复盘。",
            f"检索审计：{recall['query_turns']}次非快速通道查询，{recall['threshold_pass_turns']}次有经验通过相似度门槛，{recall['legal_positive_pass_turns']}次有可用正向经验落点；详见[逐手检索审计](./{recall['report_path']})。",
            '', '## 关键协议','',
            '学生模型deepseek-v4.1-flash-mb；Skill关闭；5候选、基础3步分支模拟加112额外节点/候选，总搜索节点上限128，相对基础16为8倍。目标12步实际受预算约束，不能等同完整12步证明。',
            '训练15盘来自不同于测试的官方开局编号，独立采集后由真实gpt-6.1-sol总结。Memory测试15盘，无Memory对照15盘，开局/颜色/对手档位逐一配对；两组工具和模型设置一致。',
            '对手Rapfi固定classical版本、128/512/2048节点三档。对局直到真实五连或满盘，模型请求错误不算输棋。',
            'Memory测试采用3worker异步在线更新：每盘读开始前版本，每盘结束后6.1-sol总结并写入新版本，供后续排队对局使用。在途对局不读未来版本；无Memory测试从不入库。',
            f"最终经验版本v{result['memory_final_version']:03d}，新计划{result['memory_final_plans']}条，{len(versions[-1]['summaries'])}份总结。整盘胜负不等同单步质量，真实应手与反事实模拟分开标记。",'',
            '## 必须保留的边界','',
            '模型内部thinking在复杂棋盘反复耗尽预算无JSON答案，已完整归档到preflight目录。正式样本两组统一关闭内部thinking，2400token回答上限；推理强化通过可审计的8倍本地搜索提供，不宣称内部推理时间增8倍。',
            '初始并发触发429，改用全局2连接、退避重试和逐手检查点恢复。正式成功决策请求与额外失败/中断用量分开，一部分中断请求无法恢复账单，不报告假精确总成本。',
            '这是允许测试继续学习的在线协议。不能将后期收益全部归因于最初15盘训练，也不能将测试期已经历的棋局称为未见样本。15个配置样本量有限，不能据此估计可靠绝对Elo。',
            '15个测试配置使用6个原始官方开局，包含对称变换复用，并非15个独立原始开局；训练同样使用另外6个原始开局。配置间存在相关性。无记忆对照胜率很低，存在难度导致的地板效应，零增益不能证明记忆在其他对手强度下无效。',
            '', '## 实际搜索完成深度','',
            '下表统计每个候选的最后一次完整迭代深度（包含本手），搜索为选择性分支，不能解释为完整穷举。',
            '', '| 配置 | 代理决策手数 | 快速通道手数 | 候选完成深度：次数 |',
            '| --- | ---: | ---: | --- |',
            *[f"| {arm} | {r['agent_turns']} | {r['fast_path_turns']} | "+'，'.join(f'{d}步：{n}' for d,n in sorted(r['completed_depth_histogram'].items()))+' |' for arm,r in search.items()],
            '', '## 逐对配置','', '| 配置 | 对手节点 | 无Memory | 在线Memory | 读入版本 | 命中手数 |', '| --- | ---: | --- | --- | ---: | ---: |']
    for i,p in enumerate(pairs,1):lines.append(f"| {i:02d} | {p['scenario']['opponent_nodes']} | {p['no_memory']} | {p['memory']} | {p['memory_start_version']} | {p['actual_memory_hit_turns']} |")
    lines+=['', '[网页结果与逐手回放](http://127.0.0.1:8876/online) · [全部结果JSON](./final_results.json) · [初始协议](./protocol.json) · [实际设置与修复说明](./README.md)']
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='pairs'},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
