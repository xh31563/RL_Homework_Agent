"""Live, paired DeepSeek-mb ablation: raw board + self-review vs Rapfi evidence.

Both arms share each actual candidate proposal and receive one final model call.
No tactical scanner/focus candidates, Memory, Skill or safety override enters the
no-tool prompt. Puzzle answers are used for scoring only. Author: AI-assisted
tool-planning experiment, 2026-12-12.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
MODEL = "deepseek-v4.1-flash-mb"
ARMS = ("no_tools", "rapfi_tools")
SYSTEM = (
    "You play 15x15 freestyle Gomoku. Black X=1 moves first, White O=-1 second. "
    "A1 is top left; columns A..O, rows 1..15. Five OR MORE contiguous stones "
    "horizontally, vertically or diagonally win. There are no forbidden moves. "
    "Respect the given objective before a generic positional preference. "
    "Read the board carefully, consider the opponent's strongest reply, and return "
    "only the requested JSON. Keep your explanation concise."
)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def status(out, **values):
    path = out / "status.json"
    temporary = out / (".status-" + str(time.time_ns()) + ".tmp")
    temporary.write_text(json.dumps({"updated": now(), **values}) + "\n")
    temporary.replace(path)


def board_prompt(board, objective):
    from src.common.board_utils import board_text, label
    legal = [label((x, y)) for x in range(15) for y in range(15) if board.is_legal((x, y))]
    return (f"Side to move: {'Black X' if board.now_playing == 1 else 'White O'}\n"
            f"Objective: {objective}\n"
            f"History, alternating Black/White: {[label(p) for p in board.moves]}\n"
            f"Board:\n{board_text(board, highlight_last=False)}\n"
            f"All legal moves: {legal}\n"), legal


def proposal_prompt(board, objective):
    base, legal = board_prompt(board, objective)
    schema = {"type": "object", "properties": {
        "candidates": {"type": "array", "items": {"type": "string", "enum": legal},
                       "minItems": min(2, len(legal)), "maxItems": min(3, len(legal)),
                       "uniqueItems": True}, "analysis": {"type": "string"}},
        "required": ["candidates", "analysis"]}
    user = base + "Propose 2 or 3 distinct legal candidate moves. Explain your plan briefly."
    return user, schema


def final_prompt(board, objective, proposal, evidence):
    base, _ = board_prompt(board, objective)
    options = proposal["candidates"]
    schema = {"type": "object", "properties": {
        "final_move": {"type": "string", "enum": options},
        "rationale": {"type": "string"}}, "required": ["final_move", "rationale"]}
    # This entire instruction, including evidence interpretation, is identical.
    # Only the evidence block changes between paired arms.
    user = (base + f"Your shared initial proposal: {json.dumps(proposal, ensure_ascii=False)}\n"
            + "Candidate evidence:\n" + json.dumps(evidence, ensure_ascii=False, sort_keys=True)
            + "\nReview your initial reasoning and choose exactly one of the proposed candidates. "
            "If search evidence is present, root_score is from your ORIGINAL side (higher is "
            "better); principal_variation starts with your candidate and then the opponent. "
            "Local terminal checks outrank heuristic scores. Different scoring systems have "
            "different scales. A finite principal variation is not a forced-win proof. "
            "Check that the chosen move satisfies the objective, not just a high generic score. "
            "Explain the decisive reason briefly.")
    return user, schema


def normalize_proposal(response, board):
    from src.common.board_utils import label, xy
    raw = response.get("candidates")
    if not isinstance(raw, list):
        raise ValueError("Proposal has no candidate list")
    options = [label(xy(move)) for move in raw]
    if not 1 <= len(options) <= 3 or len(set(options)) != len(options):
        raise ValueError("Invalid candidate count or duplicates")
    if any(not board.is_legal(xy(move)) for move in options):
        raise ValueError("Model proposed an illegal candidate")
    return {"candidates": options, "analysis": str(response.get("analysis", ""))}


def normalize_final(response, options):
    from src.common.board_utils import label, xy
    move = label(xy(response.get("final_move")))
    if move not in options:
        raise ValueError("Final move is outside shared analyzed candidates")
    return move


class Transport:
    def __init__(self, out):
        self.out = out
        self.slots = threading.Semaphore(2)
        self.cache_lock = threading.Lock()

    def request(self, user, schema, request_id):
        from src.core.llm_client import extract_json_object
        from benchmarks.memory.online_sol import key
        payload = {"model": MODEL,
                   "messages": [{"role": "system", "content": SYSTEM},
                                {"role": "user", "content": user + "\nJSON contract: "
                                 + json.dumps(schema, ensure_ascii=False)}],
                   "temperature": 0, "thinking": {"type": "disabled"},
                   "max_tokens": 1600, "response_format": {"type": "json_object"},
                   "stream": False}
        target = self.out / "calls" / (request_id + ".json")
        if target.exists():
            raise RuntimeError("Request ID already exists; never silently replay final decisions")
        attempts = []
        started = time.perf_counter()
        for attempt in range(1, 5):
            try:
                with self.slots:
                    event = self.out / "events" / (request_id + f"_{attempt}.json")
                    write_new(event, {"started": now(), "attempt": attempt, "request_id": request_id})
                    req = Request("https://llm-center.modelbest.co/v1/chat/completions",
                                  data=json.dumps(payload).encode(),
                                  headers={"Authorization": "Bearer " + key(),
                                           "Content-Type": "application/json"})
                    with urlopen(req, timeout=120) as stream:
                        raw = json.load(stream)
                record = {"request_id": request_id, "request": payload,
                          "request_sha256": digest(payload), "reported_model": raw.get("model"),
                          "response_content": raw["choices"][0]["message"].get("content") or "",
                          "usage": raw.get("usage", {}),
                          "finish_reason": raw["choices"][0].get("finish_reason"),
                          "prior_attempts": attempts,
                          "elapsed_ms": round((time.perf_counter() - started) * 1000)}
                write_new(target, record)
                if record["reported_model"] != MODEL:
                    raise RuntimeError("Provider returned a different model")
                return extract_json_object(record["response_content"]), request_id
            except HTTPError as exc:
                attempts.append({"attempt": attempt, "http_status": exc.code})
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (URLError, TimeoutError, OSError) as exc:
                attempts.append({"attempt": attempt, "error_type": type(exc).__name__})
            if attempt < 4:
                time.sleep(min(10, 2 ** attempt))
        write_new(target, {"request_id": request_id, "request_sha256": digest(payload),
                           "failed": True, "attempts": attempts})
        raise RuntimeError("Provider/transport failure; see request attempt metadata")

    def proposal(self, board, objective):
        user, schema = proposal_prompt(board, objective)
        cache_id = digest([SYSTEM, user, schema])
        path = self.out / "proposals" / (cache_id + ".json")
        with self.cache_lock:
            if path.exists():
                return json.loads(path.read_text())
            response, request_id = self.request(user, schema, "proposal_" + cache_id[:24])
            result = {"proposal": normalize_proposal(response, board), "call_id": request_id,
                      "input_sha256": cache_id}
            write_new(path, result)
            return result


def analyzer(protocol):
    from benchmarks.memory.gomocup_external import Rapfi
    from src.tools.analysis import RapfiCandidateAnalyzer
    engine = protocol["advisor"]
    return RapfiCandidateAnalyzer(Rapfi(engine["binary"], engine["config"]),
                                  nodes=engine["nodes"], depth=engine["depth"], timeout=15)


def evidence_for(board, options, tool):
    table = tool(board, options)
    keys = ("immediate_win", "opp_immediate_wins", "creates_unstoppable_open_four",
            "creates_rush_four", "creates_open_three", "creates_fork", "external_search")
    compact = {move: {key: entry[key] for key in keys if key in entry}
               for move, entry in table.items()}
    return compact, {"full_table": table, "budget": tool.last_budget,
                     "engine_records": tool.last_records}


def prepare(out):
    if (out / "protocol.json").exists():
        raise RuntimeError("Experiment already prepared")
    questions = json.loads((ROOT / "reports/memory_initial_final_30_20261210/questions.json").read_text())
    write_new(out / "questions.json", questions)
    original = json.loads((ROOT / "reports/memory_calibrated_four_way_20261212/schedule.json").read_text())
    opening = original[1]["opening_moves"]
    schedule = [{"id": f"color_{side}_{arm}", "agent_side": side, "arm": arm,
                 "opening_moves": opening} for side in (1, -1) for arm in ARMS]
    write_new(out / "schedule.json", schedule)
    snapshot = out / "snapshot"
    for source in (ROOT / "src", ROOT / "benchmarks/tool_planning"):
        shutil.copytree(source, snapshot / source.relative_to(ROOT),
                        ignore=shutil.ignore_patterns("__pycache__"))
    adapter = ROOT / "benchmarks/memory/gomocup_external.py"
    (snapshot / adapter.relative_to(ROOT).parent).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(adapter, snapshot / adapter.relative_to(ROOT))
    manifest = {str(p.relative_to(snapshot)): sha(p) for p in snapshot.rglob("*.py")}
    write_new(out / "source_manifest.json", manifest)
    judge = ROOT / "reports/gomocup_memory_30_20261210/judge"
    protocol = {"created": now(), "model": MODEL, "thinking": "disabled", "temperature": 0,
                "max_tokens": 1600, "network_concurrency": 2,
                "arms": list(ARMS), "puzzles": 30, "repetitions_per_arm": 2,
                "games": 4, "game_repetitions_per_color_arm": 1,
                "shared_proposal": "one actual model proposal per identical position/objective; cached",
                "no_tools": "raw board, history, all legal empty points; self-review; no program tactical facts",
                "rapfi_tools": "same candidates and final instructions, plus conditional Rapfi evidence",
                "calls_per_decision": "one shared proposal + one separate final call per arm/repetition",
                "memory": False, "skills": False, "safety_gate": False, "fast_path": False,
                "puzzle_scope": "known 30 diagnostic positions, not unseen holdout",
                "candidate_policy": "model-only 1..3; no answer-derived supplements; final restricted to shared candidates",
                "advisor": {"binary": str(judge / "pbrain-rapfi"), "config": str(judge / "config.toml"),
                            "nodes": 10000, "depth": 4, "threads": 1},
                "engine_hashes": {p.name: sha(p) for p in judge.iterdir()
                                  if p.name in ("pbrain-rapfi", "config.toml", "model260809.bin")},
                "opponent": {"engine": "same Rapfi as advisor; not an independent judge",
                             "fixed_depth": 1, "nodes": 0, "threads": 1,
                             "selection": "previously calibrated, no tuning on this run"},
                "terminal_rule": "five-or-more or full board; errors are incomplete, not losses",
                "input_hashes": {name: sha(out / name) for name in ("questions.json", "schedule.json", "source_manifest.json")}}
    write_new(out / "protocol.json", protocol)
    status(out, stage="prepared", puzzle_positions=30, puzzle_final_decisions=120, games=4)
    print(json.dumps({"prepared": str(out), "model": MODEL, "puzzles": 30,
                      "final_puzzle_decisions": 120, "games": 4}), flush=True)


def puzzle_case(out, question, index, transport, protocol):
    from src.tools.analysis import load_position
    folder = out / "puzzles" / question["puzzle_id"]
    if (folder / "result.json").exists():
        return json.loads((folder / "result.json").read_text())
    try:
        board = load_position(question["moves"])
        if board.now_playing != question["side_to_move"]:
            raise ValueError("Puzzle side mismatch")
        objective = question.get("objective") or "Choose the strongest move to win the game."
        proposal = transport.proposal(board, objective)
        evidence, diagnostics = evidence_for(board, proposal["proposal"]["candidates"], analyzer(protocol))
        write_new(folder / "tool_evidence.json", diagnostics)
        rows = []
        for repetition in range(2):
            order = ARMS if (index + repetition) % 2 == 0 else tuple(reversed(ARMS))
            for arm in order:
                user, schema = final_prompt(board, objective, proposal["proposal"],
                                            evidence if arm == "rapfi_tools" else None)
                response, call_id = transport.request(user, schema,
                    f"puzzle_{question['puzzle_id']}_{arm}_r{repetition + 1}")
                move = normalize_final(response, proposal["proposal"]["candidates"])
                row = {"arm": arm, "repetition": repetition + 1, "move": move,
                       "exact_hit": move in question["best_moves"],
                       "acceptable_hit": move in question["best_moves"] + question.get("acceptable_moves", []),
                       "rationale": str(response.get("rationale", "")), "call_id": call_id}
                write_new(folder / f"{arm}_r{repetition + 1}.json", row)
                rows.append(row)
        result = {"puzzle_id": question["puzzle_id"], "category": question["category"],
                  "status": "complete", "proposal": proposal,
                  "answer_in_candidates": bool(set(question["best_moves"]) & set(proposal["proposal"]["candidates"])),
                  "best_moves": question["best_moves"], "rows": rows}
    except Exception as exc:
        result = {"puzzle_id": question["puzzle_id"], "status": "failed", "error_type": type(exc).__name__,
                  "error": str(exc)[:200]}
    write_new(folder / "result.json", result)
    return result


def opponent_move(board, protocol):
    from benchmarks.memory.gomocup_external import Rapfi
    from src.common.board_utils import label, xy
    from src.tools.analysis import history_of
    # Enumerate immediate wins with the exact rule, no engine-depth fiction.
    for x in range(15):
        for y in range(15):
            if board.is_legal((x, y)) and board._check_win_at(x, y, board.now_playing):
                return label((x, y)), {"status": "immediate_win_verified_locally"}
    config = protocol["advisor"]
    record = Rapfi(config["binary"], config["config"]).analyze(
        history_of(board), nodes=0, multipv=1, timeout=15, require_evaluation=True,
        max_depth=1, start_depth=1)
    line = record["lines"][0]
    if line.get("depth", 0) < 1 or line.get("totalnodes", 0) < 1:
        raise RuntimeError("Opponent returned an invalid depth/node search")
    if not board.is_legal(xy(record["best_move"])):
        raise RuntimeError("Opponent returned an illegal move")
    return record["best_move"], {"status": "searched", "record": record}


def play_game(out, scenario, transport, protocol):
    from src.common.board_utils import board_text, xy
    from src.tools.analysis import history_of, load_position
    folder = out / "games" / scenario["id"]
    if (folder / "result.json").exists():
        return json.loads((folder / "result.json").read_text())
    folder.mkdir(parents=True, exist_ok=True)
    board = load_position(scenario["opening_moves"])
    turns = []
    tool = analyzer(protocol)
    try:
        with (folder / "boards.txt").open("x") as log:
            # Include every opening step, not just the final opening board.
            for ply in range(len(board.moves) + 1):
                prefix = load_position(scenario["opening_moves"][:ply])
                log.write(f"OPENING PLY {ply}\n{board_text(prefix)}\n\n")
            while not board.is_ended():
                ply = len(board.moves) + 1
                if board.now_playing == scenario["agent_side"]:
                    objective = "Choose the strongest move to win this complete game."
                    proposal = transport.proposal(board, objective)
                    evidence, diagnostics = (evidence_for(board, proposal["proposal"]["candidates"], tool)
                                             if scenario["arm"] == "rapfi_tools" else (None, None))
                    user, schema = final_prompt(board, objective, proposal["proposal"], evidence)
                    response, call_id = transport.request(user, schema, f"game_{scenario['id']}_ply{ply}")
                    move = normalize_final(response, proposal["proposal"]["candidates"])
                    turn = {"actor": "agent", "proposal": proposal, "tool": diagnostics,
                            "call_id": call_id, "rationale": response.get("rationale", "")}
                else:
                    move, record = opponent_move(board, protocol)
                    turn = {"actor": "opponent", "engine": record}
                turn.update({"ply": ply, "side": board.now_playing, "move": move})
                board.play_stone(xy(move))
                turns.append(turn)
                write_new(folder / "turns" / f"{ply:03d}.json", turn)
                log.write(f"PLY {ply} {turn['actor']} {move}\n{board_text(board)}\n\n")
                log.flush()
                (folder / "progress.json").write_text(json.dumps({"updated": now(), "ply": ply, "move": move}))
            log.write(f"TERMINAL winner={board.winner} total_moves={len(board.moves)}\n")
        result = {"game_id": scenario["id"], "scenario": scenario, "status": "complete",
                  "winner": board.winner, "moves": history_of(board), "total_moves": len(board.moves),
                  "agent_turns": sum(t["actor"] == "agent" for t in turns),
                  "outcome": "draw" if board.winner == 0 else "win" if board.winner == scenario["agent_side"] else "loss"}
    except Exception as exc:
        result = {"game_id": scenario["id"], "scenario": scenario, "status": "failed",
                  "moves": history_of(board), "error_type": type(exc).__name__, "error": str(exc)[:200]}
        write_new(folder / "failed_tool_records.json", tool.last_records)
    write_new(folder / "result.json", result)
    return result


def paired_counts(rows):
    pairs = []
    for question in rows:
        if question["status"] != "complete":
            continue
        for repetition in (1, 2):
            pair = {r["arm"]: r for r in question["rows"] if r["repetition"] == repetition}
            pairs.append({"puzzle_id": question["puzzle_id"], "repetition": repetition,
                          "no_tools": pair["no_tools"]["exact_hit"],
                          "rapfi_tools": pair["rapfi_tools"]["exact_hit"],
                          "same_move": pair["no_tools"]["move"] == pair["rapfi_tools"]["move"]})
    gains = sum(not p["no_tools"] and p["rapfi_tools"] for p in pairs)
    losses = sum(p["no_tools"] and not p["rapfi_tools"] for p in pairs)
    # Descriptive only: repetitions within the same puzzle are correlated.
    discordant = gains + losses
    pvalue = min(1.0, 2 * sum(math.comb(discordant, i) for i in range(min(gains, losses) + 1))
                 / 2 ** discordant) if discordant else 1.0
    return {"paired_decisions": len(pairs), "tool_gains": gains, "tool_losses": losses,
            "changed_moves": sum(not p["same_move"] for p in pairs),
            "descriptive_mcnemar_p_not_cluster_adjusted": pvalue, "pairs": pairs}


def summarize(out):
    puzzles = [json.loads(p.read_text()) for p in sorted((out / "puzzles").glob("*/result.json"))]
    games = [json.loads(p.read_text()) for p in sorted((out / "games").glob("*/result.json"))]
    calls = [json.loads(p.read_text()) for p in (out / "calls").glob("*.json")]
    completed = [p for p in puzzles if p["status"] == "complete"]
    report = {"model": MODEL, "unique_puzzles_completed": len(completed),
              "unique_puzzles_failed": len(puzzles) - len(completed),
              "proposal_answer_coverage": sum(p["answer_in_candidates"] for p in completed),
              "puzzle_arms": {}, "paired": paired_counts(puzzles), "full_games": {},
              "calls": {"successful": sum(not c.get("failed") for c in calls),
                        "http_attempts": len(list((out / "events").glob("*.json"))),
                        "failed_logical_requests": sum(bool(c.get("failed")) for c in calls),
                        "retry_attempts": sum(len(c.get("prior_attempts", [])) for c in calls),
                        "prompt_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls),
                        "completion_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls),
                        "reported_models": sorted({c["reported_model"] for c in calls if "reported_model" in c})}}
    for arm in ARMS:
        decisions = [r for p in completed for r in p["rows"] if r["arm"] == arm]
        report["puzzle_arms"][arm] = {"correct": sum(r["exact_hit"] for r in decisions),
                                             "decisions": len(decisions),
            "by_category": {category: {"correct": sum(r["exact_hit"] for p in completed
                if p["category"] == category for r in p["rows"] if r["arm"] == arm),
                "decisions": sum(1 for p in completed if p["category"] == category
                                 for r in p["rows"] if r["arm"] == arm)}
                            for category in sorted({p["category"] for p in completed})},
            "repeat_disagreements": sum(len({r["move"] for r in p["rows"] if r["arm"] == arm}) > 1
                                         for p in completed)}
        group = [g for g in games if g["scenario"]["arm"] == arm]
        report["full_games"][arm] = {"completed": sum(g["status"] == "complete" for g in group),
            "failed": sum(g["status"] != "complete" for g in group),
            "outcomes": dict(Counter(g["outcome"] for g in group if g["status"] == "complete")),
            "games": group}
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def run(out, stage):
    protocol = json.loads((out / "protocol.json").read_text())
    for name, expected in protocol["input_hashes"].items():
        if sha(out / name) != expected:
            raise RuntimeError("Frozen input hash mismatch")
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        if sha(out / "snapshot" / name) != expected:
            raise RuntimeError("Frozen source hash mismatch")
    for name, expected in protocol["engine_hashes"].items():
        if sha(Path(protocol["advisor"]["binary"]).parent / name) != expected:
            raise RuntimeError("Frozen engine asset hash mismatch")
    sys.path.insert(0, str(out / "snapshot"))
    transport = Transport(out)
    if stage in ("all", "puzzles"):
        questions = json.loads((out / "questions.json").read_text())["puzzles"]
        status(out, stage="running_puzzles", total_positions=len(questions), completed_positions=0)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(puzzle_case, out, q, i, transport, protocol) for i, q in enumerate(questions)]
            for count, future in enumerate(as_completed(futures), 1):
                row = future.result()
                status(out, stage="running_puzzles", completed_positions=count, total_positions=len(questions))
                print(json.dumps({"puzzle": row["puzzle_id"], "status": row["status"],
                                  "completed_positions": count}), flush=True)
    if stage in ("all", "games"):
        schedule = json.loads((out / "schedule.json").read_text())
        status(out, stage="running_games", total_games=4, completed_games=0)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(play_game, out, s, transport, protocol) for s in schedule]
            for count, future in enumerate(as_completed(futures), 1):
                row = future.result()
                status(out, stage="running_games", completed_games=count, total_games=4)
                print(json.dumps({"game": row["game_id"], "status": row["status"],
                                  "outcome": row.get("outcome"), "plies": len(row["moves"])}), flush=True)
    report = summarize(out)
    status(out, stage="complete", puzzles=report["unique_puzzles_completed"],
           failed_puzzles=report["unique_puzzles_failed"],
           games=sum(g["completed"] for g in report["full_games"].values()))
    print(json.dumps({key: report[key] for key in ("model", "unique_puzzles_completed", "puzzle_arms", "calls")}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "summarize"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stage", choices=("all", "puzzles", "games"), default="all")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.mode == "prepare":
        prepare(out)
    elif args.mode == "run":
        run(out, args.stage)
    else:
        print(json.dumps(summarize(out), ensure_ascii=False))


if __name__ == "__main__":
    main()
