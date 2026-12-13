"""Read-only-on-raw-files progress and independent terminal-game audit."""
from collections import Counter
import json
from pathlib import Path

from benchmarks.tool_planning.hard50_run import ARMS
from benchmarks.tool_planning.audit_a_mcp import replay


def progress(out):
    groups = {arm: {"scheduled": 30, "completed": 0, "win": 0, "draw": 0, "loss": 0,
                    "incomplete_with_error": 0, "active": 0, "not_started": 30,
                    "agent_turns": 0, "skill_injected_turns": 0, "memory_injected_turns": 0,
                    "format_correction_turns": 0} for arm in ARMS}
    total_turns, errors, games = 0, [], []
    for folder in sorted((out / "games").glob("*")):
        if not folder.is_dir():
            continue
        arm = folder.name[4:]
        if arm not in groups:
            continue
        g = groups[arm]
        g["not_started"] -= 1
        turns = []
        for path in sorted((folder / "turns").glob("*.json")):
            try:
                turns.append(json.loads(path.read_text()))
            except json.JSONDecodeError:
                pass
        total_turns += len(turns)
        for t in turns:
            if t["actor"] == "agent":
                g["agent_turns"] += 1
                g["skill_injected_turns"] += bool(t.get("skill_ids"))
                g["memory_injected_turns"] += bool(t.get("memory_hits"))
                g["format_correction_turns"] += bool(t.get("format_correction_source_calls"))
        result_path = folder / "game.json"
        if result_path.exists():
            result = json.loads(result_path.read_text())
            _, winner = replay(result["moves"])
            assert result["winner"] == winner
            assert winner != 0 or len(result["moves"]) == 225
            outcome = "win" if winner == result["scenario"]["agent_side"] else "loss" if winner else "draw"
            assert outcome == result["outcome"] and result["arm"] == arm
            prefix = list(result["scenario"]["opening"]["moves"])
            for turn in turns:
                assert turn["prefix"] == prefix
                assert turn["move"] in turn["allowed_options"]
                prefix.append(turn["move"])
            assert prefix == result["moves"]
            g["completed"] += 1
            g[outcome] += 1
            games.append({"game": folder.name, "arm": arm, "outcome": outcome,
                          "winner": winner, "plies": len(prefix), "scenario": result["scenario"]["scenario_id"]})
        elif list((folder / "errors").glob("*.json")):
            g["incomplete_with_error"] += 1
            errors.extend({"game": folder.name, **json.loads(p.read_text())} for p in (folder / "errors").glob("*.json"))
        else:
            g["active"] += 1
    for g in groups.values():
        points = g["win"] + .5 * g["draw"]
        g["points"] = points
        g["score_rate_completed"] = points / g["completed"] if g["completed"] else None
        g["points_divided_by_scheduled30"] = points / 30
    return {"groups": groups, "completed_games": len(games), "saved_turns": total_turns,
            "errors": errors, "games": games,
            "model_call_files": len(list((out / "calls").glob("*.json"))),
            "actual_mcp_calls": len(list((out / "mcp_calls").glob("*/response.json")))}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    report = progress(a.out.resolve())
    temp = a.out / ".progress.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    temp.replace(a.out / "progress.json")
    print(json.dumps({k: v for k, v in report.items() if k != "games"}, ensure_ascii=False))
