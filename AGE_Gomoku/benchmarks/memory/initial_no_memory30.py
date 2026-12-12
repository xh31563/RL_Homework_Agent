"""Live initial-code no-memory arm completing the same-core initial ablation.

Reuses the exact validated no-Skill worker and frozen shared API transport;
only the initial implementation's memory_store=None and enable_memory=False.
Author: Member C / memory evaluation.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
PRIOR = PROJECT / "reports/memory_no_skill_30_20261210"
OUTPUT = PROJECT / "reports/memory_initial_no_memory_30_20261210"
ARM = "initial_no_memory"


def dump_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def prepare():
    OUTPUT.mkdir(exist_ok=False)
    shutil.copytree(PRIOR / "snapshots/initial", OUTPUT / "snapshots/initial")
    shutil.copytree(PRIOR / "snapshots/RL26Fall_final_project", OUTPUT / "snapshots/RL26Fall_final_project")
    for filename in ("questions.json", "shared_transport.py", "runtime_support.json"):
        shutil.copyfile(PRIOR / filename, OUTPUT / filename)
    before = json.loads((PRIOR / "protocol.json").read_text())
    initial = before["arms"]["initial_memory"]
    protocol = {**before, "created_at": datetime.now(timezone.utc).isoformat(),
                "objective": "Initial core with memory disabled, on the identical 30 no-Skill questions",
                "arms": {ARM: {"snapshot_arm": "initial", "memory_arm": None, "memory_cases": 0,
                                "engine_sha256": initial["engine_sha256"], "memory_sha256": None}},
                "primary_comparison": "same initial core: no memory vs original 22-case memory",
                "secondary_comparison": "previous final-core no-memory arm; code version contrast",
                "schedule": "same fixed question order; at most three live tasks",
                "enable_memory": False, "memory_store": None}
    dump_new(OUTPUT / "protocol.json", protocol)
    (OUTPUT / "results" / ARM).mkdir(parents=True)
    print(json.dumps({"prepared": True, "arm": ARM, "questions": 30, "skills": False,
                      "memory": False, "engine_sha256": initial["engine_sha256"], "model": before["model"]}))


def worker(pid):
    import importlib.util
    spec = importlib.util.spec_from_file_location("initial_arm_worker", Path(__file__).with_name("no_skill30.py"))
    no_skill30 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(no_skill30)
    no_skill30.OUTPUT = OUTPUT
    no_skill30.worker(ARM, pid)


def launch(pid):
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "worker", "--puzzle-id", pid],
                            capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    if result.returncode:
        return {"puzzle_id": pid, "worker_exit": result.returncode}
    return json.loads(result.stdout.strip().splitlines()[-1])


def run():
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    tasks = [pid for pid in protocol["puzzle_ids"] if not (OUTPUT / "results" / ARM / (pid + ".json")).exists()]
    failures = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for future in as_completed([pool.submit(launch, pid) for pid in tasks]):
            result = future.result()
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if result.get("worker_exit"):
                failures.append(result)
    print(json.dumps({"scheduled": len(tasks), "worker_failures": failures}))
    return 2 if failures else 0


def analyze():
    from benchmarks.memory.analyze30 import summarize, compare
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    rows, old_rows = [], []
    for pid in protocol["puzzle_ids"]:
        row = json.loads((OUTPUT / "results" / ARM / (pid + ".json")).read_text())
        assert row["memory_cases"] == 0
        if not row["error"]:
            assert not row["trace"]["memory_hits"] and not row["trace"]["memory_warnings"]
            assert not row["trace"]["active_skills"] and not row["trace"]["skill_candidate_checks"]
        rows.append(row)
        old_path = PRIOR / "recovered_results/initial_memory" / (pid + ".json")
        if not old_path.exists():
            old_path = PRIOR / "results/initial_memory" / (pid + ".json")
        old = json.loads(old_path.read_text())
        assert old["engine_sha256"] == row["engine_sha256"]
        old_rows.append(old)
    report = {"protocol": protocol, "groups": {}}
    for split in ("all", "holdout", "regression"):
        current = [r for r in rows if split == "all" or r["split"] == split]
        before = [r for r in old_rows if split == "all" or r["split"] == split]
        report["groups"][split] = {"initial_no_memory": summarize(current),
                                   "initial_with_22_memory": summarize(before),
                                   "memory_effect": compare(current, before)}
    report["by_category"] = {cat: summarize([r for r in rows if r["category"] == cat])
                             for cat in sorted({r["category"] for r in rows})}
    report["per_question"] = [{"puzzle_id": row["puzzle_id"], "split": row["split"], "category": row["category"],
                                "no_memory": {k: row.get(k) for k in ("final_move", "exact_hit", "model_raw_hit", "error")},
                                "with_22_memory": {k: old.get(k) for k in ("final_move", "exact_hit", "model_raw_hit", "error")},
                                "first_request_identical": bool(row["calls"] and old["calls"]) and
                                    all(row["calls"][0][k] == old["calls"][0][k] for k in ("system", "user", "schema"))}
                               for row, old in zip(rows, old_rows)]
    dump_new(OUTPUT / "summary.json", report)
    lines = ["# 初始版关闭Memory：同30题真实测试", "",
             "使用增强前原始引擎，memory_store=None、enable_memory=False；Skill同时关闭。与前次初始记忆组的引擎哈希完全一致，只关闭记忆；模型、题目、通用工具参数与API设置固定。", "",
             "| 分组 | 初始版无记忆（本轮新测） | 初始版22条记忆（前轮） |",
             "| --- | ---: | ---: |"]
    for split, label in [("holdout", "主要28题"), ("regression", "回归2题"), ("all", "合计30题")]:
        g = report["groups"][split]
        a, b = g["initial_no_memory"], g["initial_with_22_memory"]
        lines.append(f"| {label} | {a['correct']}/{a['completed']} | {b['correct']}/{b['completed']} |")
    p = report["groups"]["all"]["memory_effect"]
    identical_first_inputs = sum(row["first_request_identical"] for row in report["per_question"])
    lines += ["", "有记忆相对无记忆新增正确：" + (", ".join(p["gains"]) or "无") + "。",
              "有记忆相对无记忆新增错误：" + (", ".join(p["losses"]) or "无") + "。",
              f"与前次初始记忆组的首次system/user/schema完全相同：{identical_first_inputs}/30题；前次22条记忆在这30题均未命中。",
              "", "本次是重新执行30道题的真实模型请求，不以之前最终核心无记忆的成绩代替。每题仅执行一次，API错误单列，在线输出波动仍然存在。题目已用于诊断，不称为未见留出。",
              "", "逐题调用在results/initial_no_memory/，冻结源码在snapshots/initial/，协议在protocol.json，完整统计在summary.json。"]
    (OUTPUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(report["groups"], ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "worker", "analyze"))
    parser.add_argument("--puzzle-id")
    args = parser.parse_args()
    if args.mode == "prepare":
        prepare()
    elif args.mode == "run":
        return run()
    elif args.mode == "worker":
        worker(args.puzzle_id)
    else:
        analyze()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
