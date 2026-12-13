"""Full-game layered evidence; terminal outcomes also rank without numeric scores.

The model retains every original legal option after verification. Missing
counterlines are reported, never interpreted as proof against an alternative.
"""
import json
from copy import deepcopy

def preferred(packet):
    def rank(item):
        outcome = item.get("verified_immediate_outcome")
        if outcome == "win":
            return (2, 0)
        if outcome == "loss":
            return (0, 0)
        if outcome == "draw":
            return (1, 0)
        value = item.get("score_for_current_player")
        if not isinstance(value, (int, float)):
            raise ValueError("Searched candidate must have a numeric score")
        return (1, value)
    return max(packet["candidates"], key=lambda m: rank(packet["candidates"][m]))


def layered_prompt(row, q):
    """Separate direct rule facts from sampled results and heuristic labels."""
    from src.common.board_utils import FastBoard, board_text, xy
    board = FastBoard.from_move_labels(q["moves"])
    direct, samples, heuristics = {}, {}, {}
    for move, evidence in row["local_simulation"].items():
        child = board.clone()
        child.play_stone(xy(move))
        own, opp = [], []
        if not child.is_ended():
            for candidate in q["allowed_options"]:
                if not child.is_legal(xy(candidate)):
                    continue
                for side, bucket in [(board.now_playing, own), (-board.now_playing, opp)]:
                    probe = child.clone()
                    probe.now_playing = side
                    probe.play_stone(xy(candidate))
                    if probe.is_ended() and probe.winner == side:
                        bucket.append(candidate)
        direct[move] = {"legal": True, "immediate_win": child.is_ended() and child.winner == board.now_playing,
                       "next_one_move_wins_for_you": own, "next_one_move_wins_for_opponent": opp,
                       "scope": "Rule-checked within supplied options; not a forced multi-turn result."}
        look = evidence.get("a_lookahead", {})
        samples[move] = {"depth_plies": look.get("depth", 3), "opponent_reply": evidence.get("opp_best_reply"),
                        "followup": evidence.get("my_best_followup"),
                        "checked_opponent_replies": look.get("reply_nodes"),
                        "scope": "Selective sample, not exhaustive. No sampled danger does not prove safety."}
        heuristics[move] = {k: evidence.get(k) for k in ("creates_rush_four", "creates_open_three",
            "creates_fork", "score_before", "score_after_my_move", "score_delta", "score_after_followup")}
    encoding = "\nBoard:\n" + board_text(board)
    heuristic_summary = ""
    if row["local_simulation"]:
        encoding = "\n" + row["review_user"].split("Shared decision context:\n", 1)[1].split("\n\nObjective Threat Summary:", 1)[0]
        encoding += "\nRay anchor tags are heuristic attention cues, not proof of mandatory defense."
        heuristic_summary = row["review_user"].split("Objective Threat Summary:\n", 1)[1].split("\n\nPrioritized Focus Candidates:", 1)[0]
    user = ("15x15 freestyle Gomoku; five or more wins. Side to move: "
        + ("Black X" if board.now_playing == 1 else "White O")
        + encoding + "\nChronological moves: " + json.dumps(q["moves"])
        + "\nAllowed final choices: " + json.dumps(row["review_schema"]["properties"]["final_move"]["enum"])
        + "\nGoal: choose the strongest legal move for winning, with no prescribed tactical shape."
        + "\nInitial proposal (fallible prior, not proof): " + json.dumps(row["proposal"], ensure_ascii=False)
        + "\nEvidence level 1 - directly checked rule facts:\n" + json.dumps(direct, ensure_ascii=False)
        + "\nEvidence level 2 - bounded local search observations:\n" + json.dumps(samples, ensure_ascii=False)
        + "\nEvidence level 3 - local heuristic features and scores:\n" + json.dumps(heuristics, ensure_ascii=False)
        + "\nHeuristic position summary (labels are not mandatory-defense proofs):\n" + heuristic_summary
        + "\nHeuristic numbers are not probabilities or proof, and have no shared scale with Rapfi. "
        "A fork label, urgent-defense description, or no sampled danger cannot establish that defense is mandatory. "
        "Check whether a forcing counterattack is stronger. Do not claim a maximum unless it matches the table.")
    packet = row["tool_packet"]
    if packet:
        best = preferred(packet)
        user += ("\nExternal finite search, same original-player perspective (higher is better):\n"
            + json.dumps(packet, ensure_ascii=False)
            + f"\nHighest-priority supplied Rapfi candidate (verified terminal facts first, then estimate): {best}. This is a finite-search recommendation, not a proof. "
            "When no direct rule fact contradicts it, treat the deeper engine estimate as the default over local heuristic impressions. "
            "If choosing another move, explain the disagreement. You may optionally supply a concrete counterline "
            "starting with this recommendation then an opponent reply (2..6 alternating legal plies). "
            "A disagreement always triggers a deeper comparison, even without a valid counterline. "
            "Counterline legality is separate from move quality; a missing line is not evidence that the alternative is worse. "
            "A cooperative continuation is not proof. Additional unneeded counterline content when accepting the recommendation is ignored.")
    user += "\nReturn JSON with final_move and concise rationale. counterline is optional; omit it if unknown."
    return user



def review_schema(original, with_tool):
    schema = deepcopy(original)
    if with_tool:
        schema["properties"]["counterline"] = {"type": "array", "items": {"type": "string"}, "maxItems": 6}
    return schema


def conflict_arguments(moves, options, recommendation, response):
    """Return a comparison whenever the move differs, regardless of line format."""
    if response["final_move"] == recommendation:
        return None
    line = response.get("counterline", [])
    if not isinstance(line, list) or any(not isinstance(x, str) for x in line):
        line = []
    return dict(moves=moves, options=options, recommended=recommendation,
                alternative=response["final_move"], counterline=line)


def followup_prompt(user, response, verification):
    return (user + "\nYour provisional response:\n" + json.dumps(response, ensure_ascii=False)
            + "\nActual MCP deeper comparison (advice, not a move veto):\n"
            + json.dumps(verification, ensure_ascii=False)
            + "\nChoose again from the SAME original allowed final choices. "
              "Missing or illegal counterline only means that submitted line is not evidence. "
              "Compare the two re-evaluated scores directly; do not interpret line_validity as move quality. "
              "A deeper search can overturn its earlier recommendation and is still not a proof. "
              "Do not claim certainty from heuristic shapes. Return final_move and concise rationale only.")
