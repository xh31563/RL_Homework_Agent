"""Summarize measured experience scaling without altering any historical run."""
from __future__ import annotations

import hashlib
import json
from collections import Counter

from benchmarks.memory.prepare import EXPERIMENT

STAGES = (
    (11, "s05_balanced_memory"), (25, "s06_scale25"),
    (50, "s07_scale50"), (100, "s08_scale100"),
    (100, "s09_scale100_repeat"), (11, "s10_base45_repeat"),
)


def main():
    scales = json.loads((EXPERIMENT / "experience_scaling/coverage_audit.json").read_text())["scales"]
    by_size = {scale["source_games"]: scale for scale in scales}
    output = []
    production = None
    for size, stage in STAGES:
        folder = EXPERIMENT / "runs" / stage
        result = json.loads((folder / "result.json").read_text())
        if result.get("summary", {}).get("completed") != 5:
            raise RuntimeError("A required scale experiment is incomplete: " + stage)
        files = json.loads((folder / "source_manifest.json").read_text())
        runtime = {name: digest for name, digest in files.items() if name.startswith("src/")}
        if production is None:
            production = runtime
        if runtime != production:
            raise RuntimeError("Runtime changed during the data-only experiment")
        if result["memory_sha256"] != by_size[size]["memory_sha256"]:
            raise RuntimeError("Run used a different memory than the audited scale")
        kinds = Counter(row.get("memory_diagnostics", {}).get("retrieval_kind", "none") for row in result["rows"])
        output.append({"stage": stage, "source_games": size, "cases": by_size[size]["memory_cases"],
                       "summary": result["summary"], "retrieval_kinds": dict(kinds),
                       "comparison": result.get("comparison"),
                       "decisions": [{"puzzle_id": row["puzzle_id"], "final_move": row["final_move"],
                                      "model_move": row["trace"]["model_selected_move"], "correct": row["exact_hit"],
                                      "memory_kind": row.get("memory_diagnostics", {}).get("retrieval_kind", "none")}
                                     for row in result["rows"]]})
    payload = {"method": "fixed engine, skills, five development questions and independent source ordering; only cumulative training data changed",
               "runtime_files_identical": True, "runtime_files": len(production),
               "runs": output, "coverage": scales}
    folder = EXPERIMENT / "experience_scaling"
    path = folder / "review.json"
    if path.exists():
        raise RuntimeError("Review already exists; do not overwrite an earlier scientific record")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# 经验规模实验与复盘", "",
             "所有组的46个运行时代码/技能文件哈希一致，固定模型、五道开发题、工具开关与阈值。", "",
             "| 阶段 | 来源棋局 | 经验条数 | 最终正确 | 模型原始正确 | 条件经验覆盖 | 几何案例命中 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for item in output:
        s = item["summary"]
        lines.append("| {stage} | {games} | {cases} | {correct}/5 | {raw}/5 | {conditional}/5 | {geometry}/5 |".format(
            stage=item["stage"], games=item["source_games"], cases=item["cases"], correct=s["correct"],
            raw=s["model_raw_correct"], conditional=item["retrieval_kinds"].get("conditional_lesson", 0),
            geometry=item["retrieval_kinds"].get("geometric_case", 0)))
    lines += ["", "## 解释边界", "",
              "- 原有45条案例逐字段保留；25/50/100盘来源及案例集合严格嵌套。",
              "- 新来源按固定哈希选取，不以这五题的成绩挑选；每轮失败与回退不删除。",
              "- 新来源排除全部v2/v3/v4题库棋局；继承旧库两盘与旧版holdout的交叉已披露，当前v4评估边界无交叉。",
              "- 条件经验是明确标注的一般原则，不是旧坐标迁移成功；几何案例命中单独统计。",
              "- 条件原则模板有限，规模增长可能只增加支持次数；更多经验不自动生成更细的适用条件或新战术概念。",
              "- 反复五题是开发诊断，不证明未见棋局上的泛化；未调用最终holdout。",
              "- 各配置重复次数少，不能据此把单题波动或单轮满分写成稳定提升。",
              "", "详细调用、来源和源码见 `../runs/` 与各 `games_*/` 目录。"]
    (folder / "REVIEW.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:6 + len(output)]))


if __name__ == "__main__":
    main()
