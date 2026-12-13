"""Read-only independent short-tactic audit of the existing 30 Skill games."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import mean, median
from benchmarks.memory.audit_questions import gaps, pos, label
from benchmarks.tool_planning.audit_fixed_live import course_options


def hazard(own, opp, move, history):
    if move in gaps(own, opp, 1):
        return None
    after = own | {move}
    wins = gaps(opp, after, 1)
    if wins:
        return {"kind": "opponent_win_next", "replies": sorted(label(x) for x in wins)}
    options = {pos(x) for x in course_options(history + [label(move)])}
    for reply in sorted(gaps(opp, after, 2) & options):
        second = opp | {reply}
        ends = gaps(second, after, 1)
        if len(ends) >= 2 and not gaps(after, second, 1):
            return {"kind": "opponent_creates_two_winning_points", "reply": label(reply),
                    "win_points": sorted(label(x) for x in ends)}
    return None


def audit(source):
    records, groups = [], {}
    for arm in ("no_a", "skill_only", "memory_only"):
        counts, cards, missed_blocks, first_moves = [], Counter(), [], {}
        for folder in sorted((source / "games").glob("*_" + arm)):
            game = json.loads((folder / "game.json").read_text())
            assert game["status"] == "complete" and game["outcome"] == "loss"
            turns = [json.loads(f.read_text()) for f in sorted((folder / "turns").glob("*.json"))]
            agent = [t for t in turns if t["actor"] == "agent"]
            counts.append(len(agent))
            first_moves[folder.name[:3]] = agent[0]["move"]
            short_loss = None
            for t in agent:
                cards.update(t.get("skill_ids", []))
                h = t["prefix"]
                black, white = frozenset(map(pos, h[::2])), frozenset(map(pos, h[1::2]))
                own, opp = (black, white) if len(h) % 2 == 0 else (white, black)
                wins, enemy = gaps(own, opp, 1), gaps(opp, own, 1)
                if not wins and len(enemy) == 1 and pos(t["move"]) not in enemy:
                    missed_blocks.append({"scenario": folder.name[:3], "ply": t["ply"], "move": t["move"],
                                          "required_block": sorted(label(x) for x in enemy)})
                if arm != "skill_only" or short_loss:
                    continue
                risk = hazard(own, opp, pos(t["move"]), h)
                if risk:
                    alternatives = [m for m in t["allowed_options"] if hazard(own, opp, pos(m), h) is None]
                    if alternatives:
                        short_loss = {"scenario": folder.name[:3], "ply": t["ply"], "move": t["move"],
                                      "hazard": risk, "alternatives_avoid_this_short_loss": alternatives,
                                      "rationale": t["rationale"]}
            if arm == "skill_only":
                records.append(short_loss or {"scenario": folder.name[:3], "no_avoidable_3ply_certificate_found": True})
        groups[arm] = {"games": len(counts), "agent_turns": sum(counts), "mean_agent_moves_after_opening": mean(counts),
                       "median_agent_moves_after_opening": median(counts), "min": min(counts), "max": max(counts),
                       "card_counts": dict(cards), "missed_single_forced_blocks": missed_blocks, "first_moves": first_moves}
    assert len(records) == 30
    return {"scope": "Sufficient rule-checked short-loss certificates, not global winningness or skill causality.",
            "groups": groups, "skill_vs_no_a_same_first_move": sum(
                groups["skill_only"]["first_moves"][s] == m for s, m in groups["no_a"]["first_moves"].items()),
            "skill_games_with_avoidable_short_loss": sum("hazard" in r for r in records),
            "short_loss_types": dict(Counter(r["hazard"]["kind"] for r in records if "hazard" in r)),
            "records": records}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    result = audit(args.source)
    with args.output.open("x") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in result.items() if k not in ("groups", "records")}, ensure_ascii=False))
