"""Rebuild the iteration ledger from append-only measured results."""
from __future__ import annotations

import json

from benchmarks.memory.prepare import EXPERIMENT

LABELS = {
    "s00_no_memory": "无记忆对照",
    "s00_original_memory": "原有记忆基线",
    "s01_transfer_rendering": "修正坐标/方向及候选约束",
    "s02_current_validation": "当前棋盘验证与拒绝",
    "s03_final_decision": "最终决策重新注入记忆",
    "s04_conditional_recall": "增加条件经验检索，保留严格几何门槛",
    "s05_balanced_memory": "从同一训练来源补充攻防经验",
    "s06_scale25": "保持策略，扩充至25盘来源经验",
    "s07_scale50": "保持策略，扩充至50盘来源经验",
    "s08_scale100": "保持策略，扩充至100盘来源经验",
    "s09_scale100_repeat": "100盘经验独立重复，检查波动",
    "s10_base45_repeat": "45条经验独立重复对照",
    "s06_multiscale": "受约束的多尺度几何召回",
}


def main():
    lines = ["# Memory 逐轮迭代记录", "",
             "固定模型 `deepseek-v4.1-flash-mb`，每轮固定五道开发校准题；不代替最终留出评估。", "",
             "| 阶段 | 修改 | 完成 | 最终正确 | 模型原始正确 | 记忆命中题 | 相对前轮 | 回退题 | 输入 / 输出 Token | 请求尝试 |",
             "| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: | ---: |"]
    runs = []
    for path in sorted((EXPERIMENT / "runs").glob("*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        summary = result.get("summary")
        if not summary:
            continue
        runs.append(result)
        comparison = result.get("comparison", {})
        delta = comparison.get("delta_correct")
        change = format(delta, "+d") + " 题" if delta is not None else "基线"
        losses = ", ".join(comparison.get("losses", [])) or "无"
        lines.append("| [{stage}](runs/{stage}/result.json) | {label} | {completed}/5 | {correct}/5 | {raw}/5 | {hits} | {change} | {losses} | {prompt} / {completion} | {attempts} |".format(
            stage=result["stage"], label=LABELS.get(result["stage"], result["stage"]),
            completed=summary["completed"], correct=summary["correct"], raw=summary["model_raw_correct"],
            hits=summary["memory_hit_questions"], change=change, losses=losses,
            prompt=summary["prompt_tokens"], completion=summary["completion_tokens"], attempts=summary["wire_attempts"]))
    lines += ["", "## 解释与复现", "",
              "- 每轮目录保存源码 ZIP、源码哈希、冻结数据哈希、逐题请求/回复、真实用量及最终执行记录。",
              "- 几何棋形命中和条件原则检索是不同通道，详见各题 `memory_diagnostics.retrieval_kind`。条件原则不声称历史落点已迁移或已证明安全。",
              "- 相似度阈值未为五题下调；v4 测试题来源棋局、holdout/regression 均未参与记忆采集。扩展的新来源额外排除所有 v2/v3/v4 题库来源。继承的旧库有两盘与 v2/v3 旧 holdout 重叠，故不能声称对旧题库独立，详见扩容 manifest。",
              "- 第三步有一题从正确变错，已通知用户。两版代码交叉回放两套已保存模型回复，结果完全跟随回复而非代码版本，见 `regression_replay_s03.json`。",
              "- 用户随后授权继续，要求认真诊断零命中并修复。零命中分数与来源偏差见 `recall_root_cause.json`。",
              "- s05 的攻守题回退已保留并通知；用户明确要求先积累更多攻防经验，保留改动，最终统一复盘。按预先固定的 25/50/100 盘里程碑扩展，不按五题成绩选训练棋局。",
              "- 不将随机输出变化、零记忆命中轮次或工具纠正直接记作 memory 收益。所有新回退逐题保留并报告。",
              "- 阶段输入/输出 Token 差异含在线生成波动，不能仅凭单轮差值推断成本优化。",
              "", "真实题目决策次数：" + str(sum(len(run["rows"]) for run in runs)) +
              "；题目内请求尝试：" + str(sum(run["summary"]["wire_attempts"] for run in runs)) +
              "。另有一次连通性探测，不计入题目成绩。"]
    (EXPERIMENT / "ITERATIONS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:6] + lines[6:6 + len(runs)]))


if __name__ == "__main__":
    main()
