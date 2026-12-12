"""Paired analysis of frozen initial/final results; never calls a model."""
from __future__ import annotations

import json
import math
import random
from collections import Counter
from pathlib import Path

from benchmarks.memory.compare30 import OUTPUT, digest, dump_new


def mcnemar_exact(gains, losses):
    discordant = gains + losses
    if not discordant:
        return 1.0
    tail = sum(math.comb(discordant, i) for i in range(min(gains, losses) + 1)) / (2 ** discordant)
    return min(1.0, 2 * tail)


def wilson_interval(correct, total):
    if not total:
        return None
    z = 1.959963984540054
    proportion = correct / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    half = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total)) / denominator
    return [max(0.0, center - half), min(1.0, center + half)]


def paired_bootstrap(differences, samples=20000):
    if not differences:
        return None
    rng = random.Random(20261210)
    n = len(differences)
    values = sorted(sum(rng.choice(differences) for _ in range(n)) / n for _ in range(samples))
    return [values[int(.025 * samples)], values[int(.975 * samples)]]


def summarize(rows):
    completed = [row for row in rows if row["error"] is None]
    model_rows = [row for row in completed if row["trace"]["api_calls"]]
    kinds = Counter(row.get("memory_diagnostics", {}).get("retrieval_kind") or
                    ("geometric_case" if row["trace"]["memory_hits"] else "none") for row in completed)
    return {
        "assigned": len(rows), "completed": len(completed),
        "correct": sum(row["exact_hit"] for row in completed),
        "accuracy_completed": sum(row["exact_hit"] for row in completed) / len(completed) if completed else None,
        "accuracy_wilson_95pct_interval": wilson_interval(sum(row["exact_hit"] for row in completed), len(completed)),
        "errors": [{"puzzle_id": row["puzzle_id"], "kind": row.get("error_kind"), "error": row["error"]}
                   for row in rows if row["error"] is not None],
        "model_questions": len(model_rows), "model_raw_correct": sum(row["model_raw_hit"] for row in model_rows),
        "fast_path_questions": len(completed) - len(model_rows),
        "memory_hit_questions": sum(bool(row["trace"]["memory_hits"]) for row in completed),
        "memory_retrieval_kinds": dict(kinds),
        "safety_retry_questions": sum(row["trace"]["safety_retried"] for row in completed),
        "forcing_guard_questions": sum(bool(row["trace"].get("forcing_guard_move")) for row in completed),
        "prompt_tokens": sum(row["client_usage"]["prompt_tokens"] for row in rows),
        "completion_tokens": sum(row["client_usage"]["completion_tokens"] for row in rows),
        "wire_attempts": sum(row["wire_attempts"] for row in rows),
        "elapsed_ms": sum(row["elapsed_ms"] for row in rows),
    }


def compare(initial, final):
    indexed = {row["puzzle_id"]: row for row in initial}
    pairs = [(indexed[row["puzzle_id"]], row) for row in final
             if row["error"] is None and indexed[row["puzzle_id"]]["error"] is None]
    gains = [b["puzzle_id"] for a, b in pairs if not a["exact_hit"] and b["exact_hit"]]
    losses = [b["puzzle_id"] for a, b in pairs if a["exact_hit"] and not b["exact_hit"]]
    differences = [int(b["exact_hit"]) - int(a["exact_hit"]) for a, b in pairs]
    return {
        "paired_completed": len(pairs), "gains": gains, "losses": losses,
        "both_correct": sum(a["exact_hit"] and b["exact_hit"] for a, b in pairs),
        "both_wrong": sum(not a["exact_hit"] and not b["exact_hit"] for a, b in pairs),
        "net_correct_gain": len(gains) - len(losses),
        "paired_accuracy_delta": sum(differences) / len(pairs) if pairs else None,
        "mcnemar_exact_two_sided_p": mcnemar_exact(len(gains), len(losses)),
        "paired_bootstrap_95pct_interval": paired_bootstrap(differences),
    }


def main():
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    if digest((OUTPUT / "questions.json").read_bytes()) != protocol["questions_sha256"]:
        raise RuntimeError("Questions changed during evaluation")
    arms = {}
    for arm in ("initial", "final"):
        rows = []
        for pid in protocol["puzzle_ids"]:
            path = OUTPUT / "results" / arm / (pid + ".json")
            if not path.exists():
                raise RuntimeError("Missing assigned result: " + arm + " " + pid)
            rows.append(json.loads(path.read_text()))
        if digest((OUTPUT / protocol["arms"][arm]["memory"]).read_bytes()) != protocol["arms"][arm]["memory_sha256"]:
            raise RuntimeError("Frozen memory changed")
        if any(call["reported_model"] != protocol["model"] for row in rows for call in row["calls"]):
            raise RuntimeError("Unexpected model in recorded responses")
        arms[arm] = rows
    report = {"protocol": protocol, "groups": {}}
    for split in ("all", "holdout", "regression"):
        grouped = {name: [row for row in rows if split == "all" or row["split"] == split]
                   for name, rows in arms.items()}
        report["groups"][split] = {name: summarize(rows) for name, rows in grouped.items()}
        report["groups"][split]["paired"] = compare(grouped["initial"], grouped["final"])
    report["by_category"] = {}
    for category in sorted({row["category"] for row in arms["initial"]}):
        grouped = {name: [row for row in rows if row["category"] == category] for name, rows in arms.items()}
        report["by_category"][category] = {name: summarize(rows) for name, rows in grouped.items()}
        report["by_category"][category]["paired"] = compare(grouped["initial"], grouped["final"])
    report["per_question"] = []
    final_by_id = {row["puzzle_id"]: row for row in arms["final"]}
    for a in arms["initial"]:
        b = final_by_id[a["puzzle_id"]]
        report["per_question"].append({"puzzle_id": a["puzzle_id"], "split": a["split"], "category": a["category"],
                                        "initial": {k: a.get(k) for k in ("final_move", "exact_hit", "model_raw_hit", "error")},
                                        "final": {k: b.get(k) for k in ("final_move", "exact_hit", "model_raw_hit", "error")},
                                        "initial_memory_hits": a.get("trace", {}).get("memory_hits", []),
                                        "final_memory_hits": b.get("trace", {}).get("memory_hits", []),
                                        "final_memory_kind": b.get("memory_diagnostics", {}).get("retrieval_kind", "none")})
    dump_new(OUTPUT / "summary.json", report)
    lines = ["# 初始版与最终版：固定30题真实模型配对比较", "",
             "模型 `deepseek-v4.1-flash-mb`。初始版是增强前源码与22条经验；最终版是当前源码与519条经验。技能、工具预算和API设置相同。", "",
             "28道未用于本轮Memory迭代调参的v4留出题为主要结果，另随机选择2道回归题，分开报告。两版经验库均不含这些来源棋局或完整棋盘D4重复。共享技能库是项目既有版本；不声称题库从未被原项目其他实验评测。", "",
             "| 分组 | 初始版 | 最终版 | 新增正确 | 新增错误 | 净变化 |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for split, title in (("holdout", "主要留出题"), ("regression", "回归题"), ("all", "合计")):
        group = report["groups"][split]
        a, b, paired = group["initial"], group["final"], group["paired"]
        lines.append(f"| {title} | {a['correct']}/{a['completed']} | {b['correct']}/{b['completed']} | {len(paired['gains'])} | {len(paired['losses'])} | {paired['net_correct_gain']:+d}题 |")
    lines += ["", "## 分题型", "", "| 题型 | 初始版 | 最终版 | 净变化 |", "| --- | ---: | ---: | ---: |"]
    for category, group in report["by_category"].items():
        a, b, paired = group["initial"], group["final"], group["paired"]
        lines.append(f"| {category} | {a['correct']}/{a['completed']} | {b['correct']}/{b['completed']} | {paired['net_correct_gain']:+d}题 |")
    primary = report["groups"]["holdout"]
    paired = primary["paired"]
    ci = paired["paired_bootstrap_95pct_interval"]
    lines += ["", "## 配对证据与解释边界", "",
              f"- 主要结果共同完成：{paired['paired_completed']}/28；McNemar双侧精确p值：{paired['mcnemar_exact_two_sided_p']:.6f}。",
              f"- 配对正确率差的95% bootstrap区间：[{ci[0]*100:.1f}, {ci[1]*100:.1f}]个百分点。" if ci else "- 没有完整配对结果可估计区间。",
              "- 新增正确：" + (", ".join(paired["gains"]) or "无") + "。",
              "- 新增错误：" + (", ".join(paired["losses"]) or "无") + "。",
              "- 这比较的是代码增强加经验增长的整体效果，不能单独归因于某一项机制。",
              "- 扩大题目数量能降低五题选择造成的敏感性；每题每版只运行一次，仍不能直接估计重复生成的方差。",
              "- 若所有配对结果一致，非参数bootstrap区间会退化成零；这不证明两版在总体上等效。每版准确率的Wilson区间另存于JSON。",
              "- 回归题可能有本地强制胜证明，成绩不并入主要28题结论。模型原始选择、工具改判和最终执行均单独记录。",
              "- API错误与算法答错分别统计；分母为成功完成数，assigned为原定题数，详见JSON。",
              "- 完成本轮后，这28道留出题已经被查看；后续若据此改进，不能再称为从未使用的最终留出集。",
              "", "## 模型原始决策、记忆与成本", "",
              "| 项目（主要28题） | 初始版 | 最终版 |", "| --- | ---: | ---: |"]
    for key, title in (("model_raw_correct", "模型原始正确数"), ("memory_hit_questions", "有记忆提示的题数"),
                       ("safety_retry_questions", "安全纠正题数"), ("forcing_guard_questions", "强制胜工具改判题数"),
                       ("prompt_tokens", "实际输入Token"), ("completion_tokens", "实际输出Token"),
                       ("wire_attempts", "请求尝试数（含重试）")):
        lines.append(f"| {title} | {primary['initial'][key]} | {primary['final'][key]} |")
    lines += ["", "全部逐题请求/回复位于 `results/initial/` 与 `results/final/`；源码和经验快照在 `snapshots/`、`memories/`；固定选择与设置在 `protocol.json`。"]
    (OUTPUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({split: report["groups"][split] for split in ("all", "holdout", "regression")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
