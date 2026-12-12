"""Analyze no-Skill memory ablation, retaining post-decision recovery provenance."""
import json
from pathlib import Path

from benchmarks.memory.no_skill30 import OUTPUT, PREVIOUS, ARMS, dump
from benchmarks.memory.analyze30 import summarize, compare


def main():
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    arms = {}
    recovered = []
    for arm in ARMS:
        rows = []
        for pid in protocol["puzzle_ids"]:
            path = OUTPUT / "results" / arm / (pid + ".json")
            recovery = OUTPUT / "recovered_results" / arm / (pid + ".json")
            if recovery.exists():
                row = json.loads(recovery.read_text())
                recovered.append({"arm": arm, "puzzle_id": pid, "method": row["recovery"]})
            else:
                row = json.loads(path.read_text())
            if row["error"] is None:
                assert not row["trace"]["active_skills"]
                assert not row["trace"]["skill_candidate_checks"]
                assert not row["trace"]["skill_checked_candidates"]
                assert all("Skill checks found" not in call["user"] and "Relevant Tactical Skills" not in call["user"]
                           for call in row["calls"])
            rows.append(row)
        arms[arm] = rows
    assert protocol["arms"]["no_memory"]["engine_sha256"] == protocol["arms"]["final_memory"]["engine_sha256"]
    report = {"protocol": protocol, "recovered_bookkeeping": recovered, "groups": {}}
    for split in ["all", "holdout", "regression"]:
        subset = {arm: [r for r in rows if split == "all" or r["split"] == split] for arm, rows in arms.items()}
        group = {arm: summarize(rows) for arm, rows in subset.items()}
        group["final_vs_no_memory"] = compare(subset["no_memory"], subset["final_memory"])
        group["initial_vs_no_memory"] = compare(subset["no_memory"], subset["initial_memory"])
        group["final_vs_initial"] = compare(subset["initial_memory"], subset["final_memory"])
        report["groups"][split] = group
    report["by_category"] = {}
    for category in sorted({r["category"] for r in arms["no_memory"]}):
        subset = {arm: [r for r in rows if r["category"] == category] for arm, rows in arms.items()}
        report["by_category"][category] = {arm: summarize(rows) for arm, rows in subset.items()}
        report["by_category"][category]["final_vs_no_memory"] = compare(subset["no_memory"], subset["final_memory"])
    prior = json.loads((PREVIOUS / "summary.json").read_text())
    report["skill_enabled_previous"] = {"initial": prior["groups"]["all"]["initial"],
                                          "final": prior["groups"]["all"]["final"]}
    report["per_question"] = []
    for i, pid in enumerate(protocol["puzzle_ids"]):
        report["per_question"].append({"puzzle_id": pid, "split": arms["no_memory"][i]["split"],
                                        "category": arms["no_memory"][i]["category"],
                                        "arms": {arm: {k: rows[i].get(k) for k in ("final_move", "exact_hit", "model_raw_hit", "error", "memory_diagnostics")}
                                                 for arm, rows in arms.items()}})
    dump(OUTPUT / "summary.json", report)
    lines = ["# 关闭Skill后，Memory是否有用", "",
             "同一组30题，固定deepseek-v4.1-flash-mb。关闭Skill路由、卡片文字、专项候选核查及候选补入；通用感知、两次模型调用、本地推演、安全门、有限连续冲四证明保持开启。", "",
             "主比较：最终核心无记忆 vs 同一最终核心+519条记忆，只切换memory。初始22条记忆使用增强前核心，作为历史系统对照，不能单独隔离旧memory的影响。", "",
             "| 分组 | 无记忆（最终核心） | 初始记忆22条（原核心） | 最终记忆519条（最终核心） | 最终比无记忆净变化 |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for split, name in [("holdout", "主要28题"), ("regression", "回归2题"), ("all", "总计30题")]:
        g = report["groups"][split]
        cells = [f"{g[a]['correct']}/{g[a]['completed']}" for a in ARMS]
        lines.append("| " + name + " | " + " | ".join(cells) + f" | {g['final_vs_no_memory']['net_correct_gain']:+d}题 |")
    lines += ["", "## 分题型", "", "| 题型 | 无记忆 | 初始记忆 | 最终记忆 |", "| --- | ---: | ---: | ---: |"]
    for category, g in report["by_category"].items():
        cells = [f"{g[a]['correct']}/{g[a]['completed']}" for a in ARMS]
        lines.append("| " + category + " | " + " | ".join(cells) + " |")
    g = report["groups"]["all"]
    p = g["final_vs_no_memory"]
    lines += ["", "## 最终记忆的配对收益", "",
              "- 无记忆错→最终记忆对：" + (", ".join(p["gains"]) or "无") + "。",
              "- 无记忆对→最终记忆错：" + (", ".join(p["losses"]) or "无") + "。",
              f"- McNemar双侧精确p={p['mcnemar_exact_two_sided_p']:.6f}；配对bootstrap95%区间={p['paired_bootstrap_95pct_interval']}。",
              "- 每题每组一次，差异仍含在线生成波动。该30题已做过Skill对照，本次是诊断消融，不再声称全新留出。",
              "", "## Skill开启时的前次结果", "",
              f"- 初始版：{prior['groups']['all']['initial']['correct']}/30；最终版：{prior['groups']['all']['final']['correct']}/30。",
              "- 开启Skill不仅增加提示，还为部分题目提供符合目标的程序候选与事实；关闭后的难度与工具信息量有实质差异。",
              "", "## 测量与审计", "",
              "- 三组所有成功记录都断言active_skills、skill_candidate_checks、skill_checked_candidates为空，两个同核心组的engine哈希一致。",
              f"- {len(recovered)}个记录在模型已完成后被过严的候选一致性断言拦截；原始记录保留，通过保存回复逐次核对system/user/schema离线恢复，未新增API调用或重做题目。",
              "- 通用引擎在模型只提两个候选时补足第三个候选，是原有通用机制，不属于Skill；恢复仅纠正测量，不改决策。",
              "- 真实Token、调用次数和耗时均取原始在线测量，离线重放的估算值被丢弃。",
              "- 所有逐题请求、模型回复、原始异常记录、恢复记录、冻结源码和经验库均留存。"]
    (OUTPUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"groups": report["groups"], "recoveries": len(recovered)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
