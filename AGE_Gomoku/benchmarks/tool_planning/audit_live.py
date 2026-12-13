"""Read-only audit/export of the live tool ablation; never calls a model."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from benchmarks.tool_planning.compare_live import ARMS, MODEL, sha, summarize, write_new
from src.common.board_utils import label, xy
from src.core.llm_client import extract_json_object
from src.tools.analysis import load_position


def without_evidence(user):
    prefix, body = user.split("Candidate evidence:\n", 1)
    _, suffix = body.split("\nReview your initial reasoning", 1)
    return prefix + "Candidate evidence:\n[REMOVED]\nReview your initial reasoning" + suffix


def audit_evidence(moves, diagnostic, counts, measurements):
    for move, facts in diagnostic["full_table"].items():
        entry = facts["external_search"]
        counts[entry["status"]] += 1
        if entry["status"] == "searched":
            measurements.append(entry)
            record = diagnostic["engine_records"][move]
            line = record["lines"][0]
            assert entry["root_score"] == -line["eval"]
            assert entry["principal_variation"] == [move] + line["bestline"]
            assert line["depth"] >= 1 and line["totalnodes"] >= 1
            assert line["depth"] == entry["completed_depth_after_candidate"]
            assert line["totalnodes"] == entry["nodes_used"]
            assert entry["opponent_best_reply"] == record["best_move"]
        board = load_position(moves + entry["principal_variation"])
        if entry["status"] != "searched":
            assert board.is_ended() and board.winner == entry["terminal_winner"]
            assert entry["nodes_used"] == 0


def audit(out):
    report = summarize(out)
    questions = {q["puzzle_id"]: q for q in json.loads((out / "questions.json").read_text())["puzzles"]}
    calls = {p.stem: json.loads(p.read_text()) for p in (out / "calls").glob("*.json")}
    for call in calls.values():
        if call.get("failed"):
            continue
        assert call["reported_model"] == MODEL and call["request"]["model"] == MODEL
        assert call["request"]["thinking"] == {"type": "disabled"}
        assert call["request"]["temperature"] == 0
        assert "Authorization" not in call["request"]
    paired_prompts = repeated_prompts = 0
    evidence_counts = Counter()
    measurements = []
    export_rows = []
    for path in sorted((out / "puzzles").glob("*/result.json")):
        result = json.loads(path.read_text())
        if result["status"] != "complete":
            export_rows.append(result)
            continue
        q = questions[result["puzzle_id"]]
        assert result["best_moves"] == q["best_moves"]
        proposal = result["proposal"]["proposal"]
        board = load_position(q["moves"])
        assert all(board.is_legal(xy(move)) for move in proposal["candidates"])
        raw_proposal = calls[result["proposal"]["call_id"]]
        assert [label(xy(m)) for m in extract_json_object(raw_proposal["response_content"])["candidates"]] == proposal["candidates"]
        for repetition in (1, 2):
            pair = {r["arm"]: r for r in result["rows"] if r["repetition"] == repetition}
            prompts = {}
            for arm, row in pair.items():
                call = calls[row["call_id"]]
                move = extract_json_object(call["response_content"])["final_move"].strip().upper()
                assert row["move"] == move and move in proposal["candidates"]
                assert row["exact_hit"] == (move in q["best_moves"])
                prompts[arm] = call["request"]["messages"][1]["content"]
            assert "Candidate evidence:\nnull\n" in prompts["no_tools"]
            assert without_evidence(prompts["no_tools"]) == without_evidence(prompts["rapfi_tools"])
            paired_prompts += 1
        for arm in ARMS:
            requests = [calls[r["call_id"]]["request"] for r in result["rows"] if r["arm"] == arm]
            assert requests[0] == requests[1]
            repeated_prompts += 1
        diagnostic = json.loads((path.parent / "tool_evidence.json").read_text())
        audit_evidence(q["moves"], diagnostic, evidence_counts, measurements)
        export_rows.append({"puzzle_id": q["puzzle_id"], "category": q["category"],
                            "best_moves": q["best_moves"], "proposal": proposal,
                            "answer_in_candidates": result["answer_in_candidates"],
                            "rows": result["rows"],
                            "external_search": {m: f["external_search"]
                                                for m, f in diagnostic["full_table"].items()}})
    games = []
    for path in sorted((out / "games").glob("*/result.json")):
        result = json.loads(path.read_text())
        final_board = load_position(result["moves"])
        if result["status"] == "complete":
            assert final_board.is_ended() and final_board.winner == result["winner"]
        for turn_path in sorted((path.parent / "turns").glob("*.json")):
            turn = json.loads(turn_path.read_text())
            assert turn["move"] == result["moves"][turn["ply"] - 1]
            if turn["actor"] == "agent":
                call = calls[turn["call_id"]]
                assert extract_json_object(call["response_content"])["final_move"].strip().upper() == turn["move"]
                if result["scenario"]["arm"] == "no_tools":
                    assert turn["tool"] is None
                else:
                    audit_evidence(result["moves"][:turn["ply"] - 1], turn["tool"], evidence_counts, measurements)
        games.append(result)
    report["audit"] = {"paired_prompts_identical_except_evidence": paired_prompts,
                       "repeated_final_requests_exactly_identical": repeated_prompts,
                       "raw_model_move_equals_recorded_move": True,
                       "all_complete_games_replayed_to_terminal": True,
                       "evidence_status_counts": dict(evidence_counts),
                       "searched_depth_histogram": dict(Counter(e["completed_depth_after_candidate"] for e in measurements)),
                       "reported_search_nodes_total": sum(e["nodes_used"] for e in measurements),
                       "partial_game_prefixes_and_completed_turns_also_audited": True,
                       "actual_model_names_verified": True}
    report["per_question"] = export_rows
    report["games"] = games
    report["provenance"] = {"protocol_sha256": sha(out / "protocol.json"),
                            "analysis_script_sha256": sha(Path(__file__)),
                            "raw_directory": "AGE_Gomoku/reports/" + out.name,
                            "scope": "known diagnostic positions and one known opening; not unseen validation"}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    result = audit(args.out.resolve())
    if args.export:
        write_new(args.export, result)
    print(json.dumps({"audit": result["audit"], "puzzle_arms": result["puzzle_arms"],
                      "full_games": result["full_games"], "calls": result["calls"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
