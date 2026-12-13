"""Read-only tool recommendation adoption audit for the original full games."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median
from benchmarks.tool_planning.audit_a_mcp import replay


def rank(entry):
    # Terminal rule facts dominate finite estimates; these tags are not engine units.
    outcome = entry["verified_immediate_outcome"]
    if outcome == "win":
        return (2, 0)
    if outcome == "loss":
        return (0, 0)
    return (1, 0 if outcome == "draw" else entry["score_for_current_player"])


def audit(source):
    result = {}
    for arm in ("tool_only", "a_tool"):
        counts, games, depth = Counter(), Counter(), Counter()
        examples, nodes, records = [], [], []
        for folder in sorted((source / "games").glob("*_" + arm)):
            final = json.loads((folder / "game.json").read_text()) if (folder / "game.json").exists() else {"outcome": "incomplete"}
            deviated = False
            for path in sorted((folder / "turns").glob("*.json")):
                turn = json.loads(path.read_text())
                if turn["actor"] != "agent":
                    continue
                counts["agent_moves"] += 1
                mid = turn["mcp_record"]["mcp_id"]
                tool_dir = source / "mcp_calls" / mid
                response = json.loads((tool_dir / "response.json").read_text())
                packet, move = response["result"], turn["move"]
                entries = packet["candidates"]
                best = max(rank(e) for e in entries.values())
                tops = [m for m, e in entries.items() if rank(e) == best]
                category = "unanalysed_move" if move not in entries else "best_or_tied" if rank(entries[move]) == best else "lower_ranked"
                counts[category] += 1
                deviated |= category != "best_or_tied"
                record = {"scenario": folder.name[:3], "outcome": final["outcome"], "ply": turn["ply"],
                          "chosen": move, "tool_top": tops, "category": category,
                          "mcp_id": mid, "rationale": turn["rationale"]}
                if move in entries and entries[move]["verified_immediate_outcome"] == "loss" and best[0] > 0:
                    counts["chose_verified_immediate_loss_with_alternative"] += 1
                    audit_paths = list((tool_dir / "server_audit").glob("advice-*.json"))
                    server = json.loads(audit_paths[0].read_text())
                    search = server["full_result"]["candidates"][move]["external_search"]
                    _, winner = replay(turn["prefix"] + search["principal_variation"])
                    assert winner == -turn["side"]
                    record["explicit_loss_evidence"] = entries[move]
                    examples.append(record)
                if any(e["verified_immediate_outcome"] == "win" for e in entries.values()):
                    counts["immediate_win_available"] += 1
                    if move not in entries or entries[move]["verified_immediate_outcome"] != "win":
                        counts["missed_verified_immediate_win"] += 1
                audit_paths = list((tool_dir / "server_audit").glob("advice-*.json"))
                server = json.loads(audit_paths[0].read_text())
                if move in server["engine_records"]:
                    line = server["engine_records"][move]["lines"][0]
                    depth[line["depth"]] += 1
                    nodes.append(line["totalnodes"])
                records.append(record)
            games[final["outcome"] + ("_with_deviation" if deviated else "_all_top")] += 1
        result[arm] = {"counts": dict(counts), "game_counts": dict(games), "selected_search_depth": dict(depth),
                       "selected_search_nodes": {"min": min(nodes), "median": median(nodes), "max": max(nodes)},
                       "verified_immediate_loss_examples": examples, "turns": records}
    return {"scope": "Adoption audit, not proof that every disagreement was wrong or caused loss. No new model requests.",
            "groups": result}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    data = audit(args.source)
    with args.output.open("x") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(json.dumps({a: d["counts"] for a, d in data["groups"].items()}, ensure_ascii=False))
