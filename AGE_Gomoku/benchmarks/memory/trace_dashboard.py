"""Evidence-grounded trace comparison dashboard, using saved responses only.

No API calls. Diffs are lexical, not claims about private/internal reasoning.
Summaries distinguish an observed change from causal memory benefit.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/memory_trace_dashboard_20261210"
REPORTS = ROOT / "reports"
ASSETS = Path(__file__).with_name("dashboard_assets")
CN = {"diagonal_pressure": "斜向活三", "double_three": "双三", "tempo_counterplay": "中盘攻守",
      "urgent_defense": "紧急防守", "forcing_four": "连续冲四"}
RULES = {"missed_win": "my_win_moves", "missed_block_four": "opp_win_moves",
         "missed_block_fork": "opp_fork_points", "missed_block_open_three": "opp_open_fours",
         "missed_open_four": "my_open_fours", "missed_fork": "my_fork_points"}


def read_result(folder, arm, pid):
    recovered = folder / "recovered_results" / arm / (pid + ".json")
    path = recovered if recovered.exists() else folder / "results" / arm / (pid + ".json")
    row = json.loads(path.read_text())
    assert row.get("error") is None
    row["record_path"] = str(path.relative_to(ROOT))
    row["record_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return row


def response_parts(row):
    calls = []
    for i, call in enumerate(row["calls"]):
        try:
            body = json.loads(call["response_content"])
        except ValueError:
            from src.core.llm_client import extract_json_object
            body = extract_json_object(call["response_content"])
        calls.append({"stage": "候选提议" if i == 0 else "最终选择" if i == 1 else "安全纠正",
                      "analysis": str(body.get("analysis", "")), "rationale": str(body.get("rationale", "")),
                      "answer": body.get("final_move") or body.get("move") or "",
                      "candidates": body.get("candidates", []), "raw": call["response_content"],
                      "user_prompt": call["user"], "system_prompt": call["system"], "schema": call.get("schema"),
                      "usage": call["usage"]})
    return calls


def word_diff(left, right):
    tokenizer = r"[A-O](?:1[0-5]|[1-9])(?![A-Za-z0-9_])|[A-Za-z_]+|\d+(?:\.\d+)?|[\u4e00-\u9fff]|\s+|[\s\S]"
    a, b = re.findall(tokenizer, left), re.findall(tokenizer, right)
    aa, bb = [], []
    changes = 0
    for tag, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        x, y = html.escape("".join(a[i:j])), html.escape("".join(b[k:l]))
        if tag == "equal":
            aa.append(x); bb.append(y)
        else:
            changes += 1
            if x: aa.append('<mark class="removed">' + x + '</mark>')
            if y: bb.append('<mark class="added">' + y + '</mark>')
    return {"left": "".join(aa), "right": "".join(bb), "changes": changes, "identical": left == right}


def compact(row):
    trace = row["trace"]
    return {"answer": row["final_move"], "correct": row["exact_hit"], "raw_answer": trace["model_selected_move"],
            "proposed": trace["model_proposed_moves"], "simulated": trace["proposed_moves"],
            "memory_hits": trace["memory_hits"], "warnings": trace["memory_warnings"],
            "diagnostics": row.get("memory_diagnostics", {}), "threats": trace["threats_summary"],
            "simulation": trace["simulation_table"], "forcing_proofs": trace.get("forcing_proofs", {}),
            "safety_retry": trace["safety_retried"], "forcing_guard": trace.get("forcing_guard_move"),
            "skills": trace["active_skills"], "skill_checks": trace["skill_candidate_checks"],
            "tokens": {"input": row["client_usage"]["prompt_tokens"], "output": row["client_usage"]["completion_tokens"]},
            "elapsed_ms": row["elapsed_ms"], "record_path": row["record_path"], "record_sha256": row["record_sha256"],
            "recovered": bool(row.get("recovery")), "calls": response_parts(row)}


def objective_fact(q, move):
    from benchmarks.memory.audit_questions import pos, pattern, is_fork, vcf, CELLS, label
    own_black = frozenset(map(pos, q["moves"][::2])); own_white = frozenset(map(pos, q["moves"][1::2]))
    own, opp = (own_black, own_white) if q["side_to_move"] == 1 else (own_white, own_black)
    p = pos(move)
    axes, fours, wins, immediate = pattern(own, opp, p)
    names = {(1, 0): "横", (0, 1): "竖", (1, 1): "主斜线", (1, -1): "副斜线"}
    facts = {"move": move, "matches_rubric": move in q["best_moves"], "open_three_axes": [names[a] for a in axes],
             "rush_four_axes": [names[a] for a in fours], "immediate_win": immediate,
             "creates_fork": is_fork(own, opp, p),
             "opponent_vcf_starts": [label(m) for m, _ in vcf(opp, own | {p}, 2)]}
    return facts


def analyze(q, left, right):
    lt, rt = left["trace"], right["trace"]
    d = right.get("memory_diagnostics", {})
    kind = d.get("retrieval_kind") or ("geometric_case" if rt["memory_hits"] else "none")
    first_equal = all(left["calls"][0][k] == right["calls"][0][k] for k in ("system", "user", "schema"))
    lp, rp = set(lt["model_proposed_moves"]), set(rt["model_proposed_moves"])
    same = left["final_move"] == right["final_move"]
    summaries, causes = [], []
    summaries.append(f"初始/左侧选 {left['final_move']}（{'符合' if left['exact_hit'] else '不符合'}题目目标），最终版选 {right['final_move']}（{'符合' if right['exact_hit'] else '不符合'}目标）；" + ("最终落点相同。" if same else "最终落点不同。"))
    memory_actions = []
    if kind == "none":
        causes.append("无适用记忆")
        summaries.append("两侧本题没有有效记忆注入。" + ("首次system/user/schema完全相同；文字或落点差异不能归因于记忆。" if first_equal else "需结合请求差异判断，不能只凭答案不同归因。"))
    elif kind == "conditional_lesson":
        causes.append("条件提示与感知重合")
        entries = d.get("evidence", [])
        redundant = all(set(e.get("current_points", [])) <= set(rt["threats_summary"].get(RULES.get(e["tag"], ""), [])) for e in entries)
        summaries.append(f"本题注入{len(entries)}类固定条件原则，不是历史落点迁移。" + ("所列当前威胁点已出现在原本的Threat Summary中，新增主要是提醒及来源支持数。" if redundant else "请核对每条原则与当前威胁摘要的关系。"))
        if any(not e.get("current_points") for e in entries):
            causes.append("条件提示缺少可选点")
            summaries.append("有一条条件原则在当前候选集合过滤后没有可显示落点，仍生成提示：它不能给模型新增可选行动。")
        if same and left["exact_hit"]:
            summaries.append("左侧原本已选对；新增提示即使改变分析措辞，也没有新增一道正确题。")
    else:
        causes.append("具体建议未胜出")
        suggestions = list(dict.fromkeys(re.findall(r"CONSIDER\s+([A-O](?:1[0-5]|[1-9]))\b", "\n".join(rt["memory_warnings"]))))
        for move in suggestions:
            f = rt["simulation_table"].get(move)
            item = {"move": move, "model_proposed": move in rp, "simulated": f is not None,
                    "selected": rt["final_move"] == move, "rubric_match": move in q["best_moves"],
                    "facts": f}
            memory_actions.append(item)
            if f is None:
                summaries.append(f"历史建议 {move} 没进入本题模拟候选，最后也没有采用；目前记忆只有文字提示，没有保证建议进入候选的接入。")
            else:
                sf = rt["simulation_table"].get(rt["final_move"], {})
                summaries.append(f"历史建议 {move} 进入候选并被模拟，但score_delta={f.get('score_delta')}；最终 {rt['final_move']} 的score_delta={sf.get('score_delta')}。模型未选历史建议，见最终理由。")
            if move not in q["best_moves"]:
                summaries.append(f"{move} 不在本题合格答案集合中。当前记忆验证只查有限战术与安全，不检查本题完整目标；‘通过安全检查’不等于‘是本题好答案’。")
        if len(rt["memory_hits"]) > len(suggestions) and len(suggestions) == 1:
            summaries.append("多个历史案例重复建议同一落点，未增加行动多样性；当前未按来源/行动合并这些重复证据。")
    if lt["model_proposed_moves"] == rt["model_proposed_moves"]:
        summaries.append("模型提议的候选及顺序完全相同。")
    elif lp == rp:
        summaries.append("模型提议仅顺序变化，候选集合相同。")
    else:
        summaries.append("模型提议集合变化：移除 " + ("、".join(sorted(lp-rp)) or "无") + "；新增 " + ("、".join(sorted(rp-lp)) or "无") + "。这是轨迹关联，不是单次试验的因果证明。")
    if rt.get("forcing_proofs"):
        causes.append("已有证明优先")
        summaries.append("最终请求还收到独立连续冲四证明；模型最后遵从证明，记忆的防守提醒不是新增取胜依据。注意本题没有工具强制改判，最终是模型自行选择。")
    if not right["exact_hit"]:
        causes.append("未遵守题目目标")
        facts = objective_fact(q, right["final_move"])
        if q["category"] == "diagonal_pressure":
            summaries.append("最终落点的活三轴线：" + ("、".join(facts["open_three_axes"]) or "无") + "；题目要求恰好一条斜向活三。模型对局面评分/进攻的解释不能替代这个条件。")
        elif q["category"] == "double_three":
            summaries.append("最终落点的活三轴线数为 " + str(len(facts["open_three_axes"])) + "，题目要求至少两个方向。模型选择了冲四/较高局面分数，而不是完成双三目标。")
        if kind != "none":
            summaries.append("记忆在场但没有纠正目标偏离；当前没有把历史经验转为候选级的目标核验。")
    return {"kind": kind, "same_answer": same, "same_candidate_set": lp == rp,
            "same_candidate_order": lt["model_proposed_moves"] == rt["model_proposed_moves"],
            "first_request_identical": first_equal, "memory_actions": memory_actions,
            "causes": list(dict.fromkeys(causes)), "summary": summaries,
            "outcome": "改善" if not left["exact_hit"] and right["exact_hit"] else "回退" if left["exact_hit"] and not right["exact_hit"] else "均正确" if left["exact_hit"] else "均错误"}


def build_pair(q, a, b):
    left, right = compact(a), compact(b)
    stages = []
    for i in range(max(len(left["calls"]), len(right["calls"]))):
        x = left["calls"][i] if i < len(left["calls"]) else {}
        y = right["calls"][i] if i < len(right["calls"]) else {}
        stages.append({"stage": x.get("stage") or y.get("stage"),
                       "analysis": word_diff(x.get("analysis", ""), y.get("analysis", "")),
                       "rationale": word_diff(x.get("rationale", ""), y.get("rationale", "")),
                       "raw": word_diff(x.get("raw", ""), y.get("raw", "")),
                       "prompt": word_diff(x.get("user_prompt", ""), y.get("user_prompt", ""))})
    analysis = analyze(q, a, b)
    return {"left": left, "right": right, "stages": stages, "analysis": analysis,
            "objective_checks": {"left": objective_fact(q, a["final_move"]), "right": objective_fact(q, b["final_move"])}}


def render_dashboard(data, out=OUT):
    """Refresh presentation without overwriting the saved audit dataset."""
    template = (ASSETS / "index.html").read_text()
    css = (ASSETS / "style.css").read_text(); js = (ASSETS / "app.js").read_text()
    packed = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page = template.replace("/*__CSS__*/", css).replace("/*__JS__*/", js).replace("__DATA__", packed)
    (out / "Memory轨迹对照看板.html").write_text(page, encoding="utf-8")


def main():
    if (OUT / "trace_data.json").exists():
        raise RuntimeError("Analysis already exists; do not overwrite this review")
    OUT.mkdir(parents=True, exist_ok=True)
    ns = REPORTS / "memory_no_skill_30_20261210"
    ss = REPORTS / "memory_initial_final_30_20261210"
    original_off = REPORTS / "memory_initial_no_memory_30_20261210"
    qs = json.loads((ns / "questions.json").read_text())["puzzles"]
    audit = {q["puzzle_id"]: q for q in json.loads((REPORTS / "question_audit_20261210/audit.json").read_text())["questions"]}
    data = {"created": "2026-12-10", "model": "deepseek-v4.1-flash-mb",
            "comparisons": {"no_skill": "无Skill：初始22条记忆 vs 最终519条", "no_memory": "无Skill：最终核心无记忆 vs 最终记忆",
                            "initial_off": "无Skill：初始核心无记忆 vs 最终记忆", "skill": "带Skill：初始22条记忆 vs 最终519条"},
            "questions": [], "aggregate": {}}
    for q in qs:
        pid = q["puzzle_id"]
        a = read_result(ns, "initial_memory", pid); b = read_result(ns, "final_memory", pid)
        pairs = {"no_skill": build_pair(q, a, b),
                 "no_memory": build_pair(q, read_result(ns, "no_memory", pid), b),
                 "initial_off": build_pair(q, read_result(original_off, "initial_no_memory", pid), b),
                 "skill": build_pair(q, read_result(ss, "initial", pid), read_result(ss, "final", pid))}
        data["questions"].append({"id": pid, "category": q["category"], "category_cn": CN[q["category"]],
                                  "difficulty": q["difficulty"], "split": q["split"], "moves": q["moves"], "side": q["side_to_move"],
                                  "objective": q.get("objective") or q["description"], "answers": q["best_moves"],
                                  "source": q["source"], "outside_candidates": audit[pid]["answers_outside_engine_candidates"], "pairs": pairs})
    for key in data["comparisons"]:
        pairs = [q["pairs"][key] for q in data["questions"]]
        hit = [p for p in pairs if p["analysis"]["kind"] != "none"]
        data["aggregate"][key] = {"total": len(pairs), "left_correct": sum(p["left"]["correct"] for p in pairs),
                                   "right_correct": sum(p["right"]["correct"] for p in pairs),
                                   "memory_hit": len(hit), "memory_kinds": dict(Counter(p["analysis"]["kind"] for p in pairs)),
                                   "same_answer": sum(p["analysis"]["same_answer"] for p in pairs),
                                   "hit_same_answer": sum(p["analysis"]["same_answer"] for p in hit),
                                   "hit_same_candidate_set": sum(p["analysis"]["same_candidate_set"] for p in hit),
                                   "hit_correct": sum(p["right"]["correct"] for p in hit),
                                   "causes": dict(Counter(c for p in pairs for c in p["analysis"]["causes"]))}
    output = json.dumps(data, ensure_ascii=False, indent=2)
    (OUT / "trace_data.json").write_text(output + "\n", encoding="utf-8")
    render_dashboard(data)
    lines = ["# Memory逐题轨迹审计", "", "仅使用已保存的真实调用；无新增模型请求。分析字段为模型返回的analysis/rationale，不是内部完整思维链。", "",
             "## 核心观察", "", json.dumps(data["aggregate"], ensure_ascii=False, indent=2), "", "## 无Skill逐题总结", ""]
    for q in data["questions"]:
        p = q["pairs"]["no_skill"]
        lines += ["### " + q["id"] + " · " + q["category_cn"], "", "目标：" + q["objective"], "",
                  "\n".join("- " + text for text in p["analysis"]["summary"]), ""]
    (OUT / "逐题总结.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(data["aggregate"], ensure_ascii=False))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render-only", action="store_true", help="Refresh HTML from the existing audit JSON")
    args = parser.parse_args()
    if args.render_only:
        render_dashboard(json.loads((OUT / "trace_data.json").read_text()))
    else:
        main()
