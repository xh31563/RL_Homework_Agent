"""Post-decision higher-budget engine scoring; no model calls or move changes."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
from pathlib import Path
import time

from benchmarks.memory.gomocup_external import Rapfi, write_new, sha
from benchmarks.memory.audit_questions import gaps, pos, label
from benchmarks.tool_planning.hard50_run import ARMS
from src.common.board_utils import FastBoard, xy


def score(out, q, protocol):
    path = out / "scores" / (q["puzzle_id"] + ".json")
    if path.exists():
        return json.loads(path.read_text())
    rows = {arm: json.loads((out / "results" / arm / (q["puzzle_id"] + ".json")).read_text()) for arm in ARMS}
    referee = protocol["referee"]
    judge = Rapfi(protocol["advisor"]["binary"], protocol["advisor"]["config"])
    folder = out / "judge_calls" / q["puzzle_id"]
    folder.mkdir(parents=True, exist_ok=True)
    refpath = folder / "root.json"
    if not refpath.exists():
        write_new(refpath, judge.analyze(q["moves"], nodes=referee["reference_nodes"], multipv=referee["reference_multipv"],
                                       max_depth=referee["reference_depth"], start_depth=1))
    reference = json.loads(refpath.read_text())
    options = set(q["allowed_options"])
    actions = {line["bestline"][0] for ref in (q["reference"], reference) for line in ref["lines"] if line["bestline"][0] in options}
    actions.update(r["final_move"] for r in rows.values() if r["status"] == "complete")
    values = {}
    for move in sorted(actions):
        cached = folder / (move + ".json")
        if not cached.exists():
            board = FastBoard.from_move_labels(q["moves"])
            assert move in options
            board.play_stone(xy(move))
            if board.is_ended():
                record = {"move": move, "value": 30000 if board.winner else 0, "verification": "local_terminal"}
            else:
                history = q["moves"] + [move]
                black = frozenset(map(pos, history[::2])); white = frozenset(map(pos, history[1::2]))
                own, opp = (black, white) if len(history) % 2 == 0 else (white, black)
                wins = gaps(own, opp, 1)
                if wins:
                    record = {"move": move, "value": -29999, "verification": "opponent_immediate_win_verified_locally",
                              "winning_replies": sorted(label(p) for p in wins)}
                else:
                    raw = judge.analyze(history, nodes=referee["continuation_nodes"], multipv=1,
                        max_depth=referee["continuation_depth"], start_depth=1)
                    line = raw["lines"][0]
                    if line.get("depth", 0) <= 0 or line.get("totalnodes", 0) <= 0:
                        raise RuntimeError("Referee returned no effective continuation search")
                    record = {"move": move, "value": -line["eval"], "verification": "searched", "engine": raw}
            write_new(cached, record)
        record = json.loads(cached.read_text())
        assert record["move"] == move
        values[move] = record["value"]
    best = max(values.values())
    answers = {}
    root_top = [line["bestline"][0] for line in reference["lines"]]
    for arm, row in rows.items():
        if row["status"] != "complete":
            answers[arm] = {"status": "failed", "near_optimal": False, "move": None}
            continue
        move = row["final_move"]
        regret = best - values[move]
        answers[arm] = {"status": "complete", "move": move, "value": values[move], "regret": regret,
            "near_optimal": regret <= 100, "within_50": regret <= 50, "within_200": regret <= 200,
            "root_top1": move == root_top[0], "root_top5": move in root_top}
    result = {"puzzle_id": q["puzzle_id"], "stratum": q["stratum"], "values": values,
        "best_evaluated_value": best, "answers": answers,
        "pool_scope": "shared screening/deeper root recommendations plus all8 observed legal answers; finite surrogate, not exhaustive all-option optimum"}
    write_new(path, result)
    print(json.dumps({"scored": q["puzzle_id"], "actions": len(values), "near_optimal": {a: b["near_optimal"] for a, b in answers.items()}}), flush=True)
    return result


def summarize(out, protocol):
    rows = [json.loads(p.read_text()) for p in sorted((out / "scores").glob("*.json"))]
    report = {"questions_scored": len(rows), "groups": {}}
    for arm in ARMS:
        answers = [r["answers"][arm] for r in rows]
        complete = [a for a in answers if a["status"] == "complete"]
        report["groups"][arm] = {"near_optimal": sum(a["near_optimal"] for a in answers),
            "completed": len(complete), "failed": len(answers) - len(complete),
            "within_50": sum(a.get("within_50", False) for a in answers),
            "within_200": sum(a.get("within_200", False) for a in answers),
            "mean_regret": round(sum(a["regret"] for a in complete) / len(complete), 2) if complete else None,
            "root_top1": sum(a.get("root_top1", False) for a in answers),
            "root_top5": sum(a.get("root_top5", False) for a in answers)}
    temp = out / ".scores-summary.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    temp.replace(out / "scores_summary.json")
    return report


def main(out, follow):
    protocol = json.loads((out / "protocol.json").read_text())
    assert sha(out / "questions.json") == protocol["input_hashes"]["questions.json"]
    questions = json.loads((out / "questions.json").read_text())["questions"]
    scored = {p.stem for p in (out / "scores").glob("*.json")}
    errors = set()
    while len(scored) + len(errors) < len(questions):
        ready = [q for q in questions if q["puzzle_id"] not in scored | errors
                 and all((out / "results" / a / (q["puzzle_id"] + ".json")).exists() for a in ARMS)]
        def job(q):
            try:
                score(out, q, protocol)
                return q["puzzle_id"], True
            except Exception as exc:
                write_new(out / "scoring_errors" / (q["puzzle_id"] + ".json"), {"puzzle_id": q["puzzle_id"], "error_type": type(exc).__name__})
                return q["puzzle_id"], False
        with ThreadPoolExecutor(max_workers=4) as pool:
            for pid, success in pool.map(job, ready):
                (scored if success else errors).add(pid)
        report = summarize(out, protocol)
        if not follow:
            break
        if len(scored) + len(errors) < 50:
            time.sleep(5)
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--follow", action="store_true")
    a = p.parse_args()
    main(a.out.resolve(), a.follow)
