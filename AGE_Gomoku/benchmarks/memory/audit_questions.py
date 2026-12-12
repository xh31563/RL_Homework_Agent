"""Independent set/line implementation for source and tactical-rubric auditing.

Does not change the benchmark or engine. Distinguishes rule consistency from
globally optimal Gomoku play. No independent expert labels are claimed.
"""
from __future__ import annotations

import gzip
import hashlib
import html
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/question_audit_20261210"
DIRS = ((1, 0), (0, 1), (1, 1), (1, -1))
CELLS = frozenset(range(225))
WINDOWS = tuple(frozenset((y + i * dy) * 15 + x + i * dx for i in range(5))
                for dx, dy in DIRS for x in range(15) for y in range(15)
                if 0 <= x + 4 * dx < 15 and 0 <= y + 4 * dy < 15)


def pos(move):
    return (int(move[1:]) - 1) * 15 + ord(move[0]) - 65


def label(p):
    return chr(65 + p % 15) + str(p // 15 + 1)


@lru_cache(maxsize=200000)
def gaps(own, other, number):
    result = set()
    for window in WINDOWS:
        if window & other:
            continue
        empty = window - own
        if len(empty) == number:
            result.update(empty)
    return frozenset(result)


@lru_cache(maxsize=100000)
def vcf(own, other, budget):
    wins = gaps(own, other, 1)
    if wins:
        return tuple((p, 1) for p in sorted(wins))
    if budget <= 0:
        return ()
    counter = gaps(other, own, 1)
    if len(counter) >= 2:
        return ()
    candidates = gaps(own, other, 2)
    if counter:
        candidates &= counter
    results = []
    for move in sorted(candidates):
        after = own | {move}
        threats = gaps(after, other, 1)
        if len(threats) >= 2:
            results.append((move, 3))
        elif len(threats) == 1:
            continuation = vcf(after, other | threats, budget - 1)
            if continuation:
                results.append((move, 2 + min(length for _, length in continuation)))
    return tuple(results)


def axis_points(p, axis, radius):
    x, y = p % 15, p // 15
    dx, dy = axis
    return [((y + k * dy) * 15 + x + k * dx) for k in range(-radius, radius + 1)
            if 0 <= x + k * dx < 15 and 0 <= y + k * dy < 15]


def run_length(own, p, axis):
    x, y = p % 15, p // 15
    dx, dy = axis
    total = 1
    for sign in (-1, 1):
        k = 1
        while 0 <= x + sign * k * dx < 15 and 0 <= y + sign * k * dy < 15:
            q = (y + sign * k * dy) * 15 + x + sign * k * dx
            if q not in own:
                break
            total += 1
            k += 1
    return total


def axis_wins(own, other, p, axis):
    return {q for q in axis_points(p, axis, 4) if q not in own | other
            and run_length(own, q, axis) >= 5}


@lru_cache(maxsize=100000)
def pattern(own, other, move):
    """Direct coordinate scans, separately implemented from project analyzers."""
    after = own | {move}
    if any(run_length(after, move, axis) >= 5 for axis in DIRS):
        return (), (), frozenset(), True
    threes, fours, winning = [], [], set()
    for axis in DIRS:
        wins = axis_wins(after, other, move, axis)
        if wins:
            fours.append(axis)
            winning.update(wins)
            continue
        for q in axis_points(move, axis, 4):
            if q in after | other or run_length(after, q, axis) >= 5:
                continue
            if len(axis_wins(after | {q}, other, q, axis)) >= 2:
                threes.append(axis)
                break
    return tuple(threes), tuple(fours), frozenset(winning), False


def is_fork(own, other, move):
    threes, fours, wins, immediate = pattern(own, other, move)
    return not immediate and (len(threes) >= 2 or len(wins) >= 2 or bool(threes and fours))


def answer_set(q, own, other, options):
    category = q["category"]
    if category == "forcing_four":
        proved = dict(vcf(own, other, 3))
        shortest = min(proved.values())
        return sorted(label(p) for p, length in proved.items() if length == shortest and p in options)
    if category == "urgent_defense":
        budget = (q["proof_plies"] - 1) // 2
        return sorted(label(p) for p in options if not vcf(other, own | {p}, budget))
    forks = [p for p in CELLS - own - other if is_fork(other, own, p)] if category == "tempo_counterplay" else []
    accepted = []
    for p in options:
        threes, _, _, _ = pattern(own, other, p)
        if category == "diagonal_pressure" and not (len(threes) == 1 and threes[0] in ((1, 1), (1, -1))):
            continue
        if category == "double_three" and len(threes) < 2:
            continue
        if category == "tempo_counterplay" and not threes:
            continue
        if vcf(other, own | {p}, 2):
            continue
        if category == "tempo_counterplay" and any(r != p and is_fork(other, own | {p}, r) for r in forks):
            continue
        accepted.append(label(p))
    return sorted(accepted)


def main():
    if (OUT / "audit.json").exists():
        raise RuntimeError("A completed audit already exists")
    OUT.mkdir(exist_ok=True, parents=True)
    source = ROOT / "benchmarks/puzzles/puzzles_v4.json"
    suite = json.loads(source.read_text())["puzzles"]
    selected = {q["puzzle_id"] for q in json.loads((ROOT / "reports/memory_initial_final_30_20261210/questions.json").read_text())["puzzles"]}
    from benchmarks.puzzles.puzzle_runner import replay_board, board_candidates
    from src.core.perception import build_board_context
    from src.skills.loader import SkillLibrary
    from src.skills.router import SkillRouter
    from src.core.engine import GomokuHarnessEngine
    from src.common.board_utils import FastBoard
    from src.core.llm_client import LLMClient
    from src.core.tools import check_skill_candidates
    router = SkillRouter(SkillLibrary(str(ROOT / "src/skills/library_tactical_v3")))
    engine = GomokuHarnessEngine(LLMClient(mock_mode=True))
    archives, archive_audits = {}, []
    for filename in sorted({q["source"]["archive"] for q in suite}):
        raw = (ROOT / "benchmarks/puzzles/sources" / filename).read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        expected = {q["source"]["archive_sha256"] for q in suite if q["source"]["archive"] == filename}
        archives[filename] = gzip.decompress(raw).decode().splitlines()
        archive_audits.append({"archive": filename, "sha256": sha, "matches_expected": expected == {sha},
                               "lines": len(archives[filename])})
    rows = []
    for q in suite:
        s = q["source"]
        sgf = archives[s["archive"]][s["record_line"] - 1]
        source_moves = [x.upper() + str(ord(y) - 96) for _, x, y in re.findall(r";([BW])\[([a-o])([a-o])\]", sgf)]
        prefix_ok = source_moves[:len(q["moves"])] == q["moves"]
        next_ok = source_moves[len(q["moves"])] == s["played_move"]
        id_ok = "GN[" + s["game_id"] + "]" in sgf
        board = FastBoard.from_chessboard(replay_board(q["moves"]))
        options = board_candidates(board)
        black, white = frozenset(map(pos, q["moves"][::2])), frozenset(map(pos, q["moves"][1::2]))
        own, other = (black, white) if board.now_playing == 1 else (white, black)
        independent = answer_set(q, own, other, frozenset(map(pos, options)))
        all_board_answers = answer_set(q, own, other, CELLS - own - other)
        ctx = build_board_context(board, options)
        skill = router.route(ctx, objective=q.get("objective") or "")
        _, shortlist = check_skill_candidates(board, ctx.candidates, skill.candidate_checks) if skill.candidate_checks else ({}, [])
        first = ctx.focus_candidates[0]
        facts = {move: {"open_three_axes": pattern(own, other, pos(move))[0],
                        "fork": is_fork(own, other, pos(move)),
                        "opponent_vcf_first_moves_within_5plies": [label(p) for p, _ in vcf(other, own | {pos(move)}, 2)]}
                 for move in q["best_moves"]}
        row = {**q, "used_in_30": q["puzzle_id"] in selected, "source_sgf": sgf,
               "source_checks": {"prefix_matches": prefix_ok, "next_move_matches": next_ok, "game_id_matches": id_ok,
                                 "rules_freestyle": "XR[FREESTYLE]" in sgf, "license_CC0": "CP[CC0-1.0]" in sgf,
                                 "side_matches": q["side_to_move"] == board.now_playing},
               "independent_answers": independent, "answer_set_matches": independent == sorted(q["best_moves"]),
               "answers_outside_engine_candidates": sorted(set(all_board_answers) - set(independent)),
               "candidate_count": len(options), "all_empty_cells": len(CELLS - own - other),
               "first_focus": first, "focus_first_correct": first in q["best_moves"],
               "first_answer_rank_recomputed": next((i for i, move in enumerate(ctx.focus_candidates, 1) if move in q["best_moves"]), None),
               "fast_path": engine._try_fast_path(board, ctx),
               "skill_checks": skill.candidate_checks, "skill_shortlist": shortlist,
               "shortlist_all_answers": bool(shortlist) and set(shortlist) <= set(q["best_moves"]),
               "answer_facts": facts}
        rows.append(row)
        print(json.dumps({"id": q["puzzle_id"], "source_valid": all(row["source_checks"].values()),
                          "independent_answers_match": row["answer_set_matches"],
                          "outside_candidate_answers": len(row["answers_outside_engine_candidates"])}, ensure_ascii=False), flush=True)
    summary = {"archives": archive_audits, "total": len(rows),
               "all_source_checks_pass": all(all(r["source_checks"].values()) for r in rows),
               "independent_answer_matches": sum(r["answer_set_matches"] for r in rows),
               "answer_mismatches": [r["puzzle_id"] for r in rows if not r["answer_set_matches"]],
               "outside_candidate_answer_questions": [r["puzzle_id"] for r in rows if r["answers_outside_engine_candidates"]],
               "groups": {}}
    for name, subset in [("all50", rows), ("tested30", [r for r in rows if r["used_in_30"]])]:
        summary["groups"][name] = {"count": len(subset), "difficulty_labels": dict(Counter(r["difficulty"] for r in subset)),
                                  "focus_first_correct": sum(r["focus_first_correct"] for r in subset),
                                  "shortlist_nonempty": sum(bool(r["skill_shortlist"]) for r in subset),
                                  "shortlist_all_answers": sum(r["shortlist_all_answers"] for r in subset),
                                  "fast_path": sum(bool(r["fast_path"]) for r in subset),
                                  "by_category": dict(Counter(r["category"] for r in subset))}
    (OUT / "audit.json").write_text(json.dumps({"summary": summary, "questions": rows}, ensure_ascii=False, indent=2)+"\n")
    (OUT / "sources.txt").write_text("\n\n".join(r["puzzle_id"]+"\n"+r["source_sgf"] for r in rows))
    make_browser(rows, summary)
    print(json.dumps(summary, ensure_ascii=False))


def make_browser(rows, summary):
    payload = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    page = r'''<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>五子棋50题人工审查</title><style>body{font:16px system-ui;margin:24px auto;max-width:1200px;padding:16px;color:#233041;background:#f4f6fa}main{display:grid;grid-template-columns:minmax(400px,650px) 1fr;gap:28px}canvas{width:100%;background:#eacb95;border-radius:8px}select,button,input{font:inherit;padding:7px;margin:4px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:14px;border-radius:8px}details{margin:10px 0}.note{color:#864416}@media(max-width:800px){main{display:block}}</style>
<h1>五子棋题目人工审查 · 50题</h1><p class="note">棋盘来自公开实战；答案是项目脚本的战术目标匹配，不等于专业引擎全局最优。绿圈只表示按该目标接受的落点。</p>
<label>范围 <select id="scope"><option value="all">全部50题</option><option value="used">本次30题</option></select></label><select id="pick"></select>
<main><section><canvas id="board" width="650" height="650"></canvas><div><button id="prev">上一步</button><input id="step" type="range" min="0"><button id="next">下一步</button><span id="turn"></span></div><label><input type="checkbox" id="answers">显示答案</label><label><input type="checkbox" id="numbers" checked>显示手数</label></section>
<section><h2 id="title"></h2><pre id="meta"></pre><details><summary>答案、独立复核与Skill候选</summary><pre id="facts"></pre></details><details><summary>来源棋谱与完整JSON</summary><pre id="source"></pre><pre id="raw"></pre></details></section></main>
<script>const data=DATA;const $=x=>document.getElementById(x);let q;function options(){let xs=data.filter(x=>$('scope').value==='all'||x.used_in_30);$('pick').replaceChildren(...xs.map(x=>{let o=document.createElement('option');o.value=x.puzzle_id;o.textContent=x.puzzle_id+' · '+x.difficulty;return o}));load()}function load(){q=data.find(x=>x.puzzle_id===$('pick').value);$('step').max=q.moves.length;$('step').value=q.moves.length;$('title').textContent=q.puzzle_id;$('meta').textContent='分类：'+q.category+'\n划分：'+q.split+'\n标注难度：'+q.difficulty+'（并非棋力评级）\n目标：'+(q.objective||q.description)+'\n来源棋局：'+q.source.game_id+'\n归档：'+q.source.archive+' 第'+q.source.record_line+'行\n截取回合：'+q.source.played_ply+'\n当前执子：'+(q.side_to_move===1?'黑':'白')+'\n邻接候选：'+q.candidate_count+' / 全部空点 '+q.all_empty_cells+'\n来源核验：'+Object.values(q.source_checks).every(Boolean)+'\n独立答案一致：'+q.answer_set_matches;$('facts').textContent=JSON.stringify({answers:q.best_moves,independent:q.independent_answers,outside_candidates:q.answers_outside_engine_candidates,answer_facts:q.answer_facts,focus_first:q.first_focus,skill_checks:q.skill_checks,skill_shortlist:q.skill_shortlist},null,2);$('source').textContent=q.source_sgf;$('raw').textContent=JSON.stringify(q,null,2);draw()}function draw(){let c=$('board').getContext('2d');c.clearRect(0,0,650,650);let g=38,p=59;for(let i=0;i<15;i++){c.strokeStyle='#786244';c.beginPath();c.moveTo(p+i*g,p);c.lineTo(p+i*g,p+14*g);c.moveTo(p,p+i*g);c.lineTo(p+14*g,p+i*g);c.stroke();c.fillStyle='#26323f';c.font='14px system-ui';c.textAlign='center';c.fillText(String.fromCharCode(65+i),p+i*g,32);c.fillText(i+1,30,p+i*g+5)}let n=+$('step').value;for(let i=0;i<n;i++){let m=q.moves[i],x=p+(m.charCodeAt(0)-65)*g,y=p+(parseInt(m.slice(1))-1)*g;c.fillStyle=i%2?'#fff':'#20262e';c.beginPath();c.arc(x,y,15,0,Math.PI*2);c.fill();c.strokeStyle='#657080';c.stroke();if($('numbers').checked){c.fillStyle=i%2?'#26323f':'white';c.font='11px system-ui';c.fillText(i+1,x,y+4)}}if($('answers').checked&&n===q.moves.length){for(let m of q.best_moves){c.strokeStyle='#16815e';c.lineWidth=3;c.beginPath();c.arc(p+(m.charCodeAt(0)-65)*g,p+(parseInt(m.slice(1))-1)*g,16,0,Math.PI*2);c.stroke()}c.lineWidth=1}$('turn').textContent=n+'/'+q.moves.length} $('scope').onchange=options;$('pick').onchange=load;for(let id of ['step','answers','numbers'])$(id).oninput=draw;$('prev').onclick=()=>{$('step').value=Math.max(0,+$('step').value-1);draw()};$('next').onclick=()=>{$('step').value=Math.min(q.moves.length,+$('step').value+1);draw()};options();</script></html>'''.replace("DATA", payload)
    (OUT / "题目检查器.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
