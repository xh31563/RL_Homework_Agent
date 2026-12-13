"""240 actual games: same15 openings x two colors x eight configurations.

Frozen memories; no training on these games. Errors stay incomplete, not losses.
Terminal games require actual five-or-more or full board, never a search score.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from benchmarks.memory.gomocup_external import ROOT, Rapfi, source_games, canon, write_new, sha
from benchmarks.tool_planning.hard50_run import ARMS, config, OBJECTIVE


def rank(text):
    # Keep source ordering identical without importing selection's current src
    # runtime before the game has installed the original-A snapshot path.
    return hashlib.sha256(("gomocup-hard-eight-arms-20261213-v1:" + text).encode()).hexdigest()


def prepare(out, assets):
    if (out / "protocol.json").exists():
        raise RuntimeError("Game schedule already frozen")
    out.mkdir(parents=True, exist_ok=True)
    source_protocol = json.loads((assets / "protocol.json").read_text())
    for folder in ("a_snapshot", "tools_snapshot", "skill_frozen"):
        shutil.copytree(assets / folder, out / folder, ignore=shutil.ignore_patterns("__pycache__"))
    # Full games reach terminal tactics absent from the nontrivial question
    # cohort: freeze the current, explicitly verified tactical adapter too.
    shutil.copyfile(ROOT / "src/tools/gomocup_server.py", out / "tools_snapshot/src/tools/gomocup_server.py")
    for name in ("local_frozen.json", "whole_frozen.json", "empty_cases.json"):
        shutil.copyfile(assets / name, out / name)
    protected = set()
    for p in sorted((ROOT / "reports/memory_sol61_8x_20261212/games").glob("train_*_memory/game.json")):
        g = json.loads(p.read_text())
        protected.update(canon(g["moves"][:n]) for n in range(1, len(g["moves"]) + 1))
    questions = json.loads((assets / "questions.json").read_text())["questions"]
    excluded_games = {q["source"]["archive_member"] for q in questions}
    selected, seen, counts = [], set(), Counter()
    judge = Rapfi(source_protocol["advisor"]["binary"], source_protocol["advisor"]["config"])
    for moves, source in sorted(source_games(), key=lambda x: rank("full-game:" + x[1]["archive_member"])):
        if source["archive_member"] in excluded_games or counts[source["opening_id"]] >= 2:
            continue
        for ply in (8, 10, 12):
            if len(moves) <= ply:
                continue
            history = moves[:ply]
            key = canon(history)
            if key in seen or key in protected:
                continue
            from src.common.board_utils import FastBoard
            from src.core.tools import scan_threats
            board = FastBoard.from_move_labels(history)
            if board.is_ended():
                continue
            threats = scan_threats(board)
            if threats.my_win_moves or threats.opp_win_moves:
                continue
            screen_id = str(len(selected) + 1) + "_" + str(source["opening_id"])
            reference = judge.analyze(history, nodes=100000, multipv=3, max_depth=8, start_depth=1)
            write_new(out / "opening_screen" / (screen_id + "_" + str(time.time_ns()) + ".json"),
                {"moves": history, "source": source, "reference": reference})
            if (reference.get("complete_multipv_depth") or 0) < 5 or abs(reference["lines"][0]["eval"]) > 400:
                continue
            selected.append({"opening_id": f"new_open_{len(selected)+1:02d}", "moves": history,
                "source": source, "screen_eval": reference["lines"][0]["eval"], "reference": reference})
            seen.add(key)
            counts[source["opening_id"]] += 1
            break
        if len(selected) == 15:
            break
    if len(selected) != 15:
        raise RuntimeError("Could not select15 balanced distinct legal openings")
    schedule = []
    for index, opening in enumerate(selected, 1):
        for side in (1, -1):
            schedule.append({"scenario_id": f"s{2*index-(1 if side==1 else 0):02d}", "opening": opening,
                             "agent_side": side})
    write_new(out / "schedule.json", schedule)
    runner = out / "runner_snapshot"
    runner.mkdir()
    for name in ("eight_games.py", "hard50_run.py", "hard50_select.py", "compare_a_mcp.py"):
        shutil.copyfile(Path(__file__).with_name(name), runner / name)
    manifest = {str(p.relative_to(out)): sha(p) for folder in (out / "a_snapshot", out / "tools_snapshot", out / "skill_frozen", runner)
                for p in folder.rglob("*") if p.is_file() and p.suffix in (".py", ".md")}
    write_new(out / "source_manifest.json", manifest)
    p = {**source_protocol, "scope": "actual full games, 15 balanced source prefixes x color swap x8; no hypothetical score as terminal result",
        "max_tokens": 2400,
        "games_per_arm": 30, "total_games": 240, "training": False, "memory_update": False,
        "opponent": {"engine": "same Rapfi classical source", "nodes": 0, "depth": 1, "start_depth": 1,
            "selection_basis": "previous independent training-only calibration validated depth1; no test outcomes choose difficulty",
            "limits": "weak depth-limited opponent, shares advisor engine family; not tournament strength or independent engine"},
        "model_worker_limit": 8, "network_connection_slots": 2,
        "scoring": "win1 draw0.5 loss0, divided by completed games; also report full scheduled denominator and incomplete separately",
        "proposal_sharing": "exact board, A profile, system/user/schema within this run; independent final calls",
        "opening_scope": "15 D4-distinct 8..12-stone prefixes from official games, max2 per original opening; not official curated15 independent opening families",
        "source_question_batch": str(assets),
        "input_hashes": {name: sha(out / name) for name in ("schedule.json", "source_manifest.json", "local_frozen.json", "whole_frozen.json", "empty_cases.json")}}
    p.pop("unique_questions", None)
    p.pop("repetitions", None)
    p.pop("expected_new_requests", None)
    write_new(out / "protocol.json", p)
    print(json.dumps({"prepared_games": 240, "per_arm": 30, "openings": 15}), flush=True)


def setup(out):
    p = json.loads((out / "protocol.json").read_text())
    for name, expected in p["input_hashes"].items():
        assert sha(out / name) == expected, name
    for name, expected in json.loads((out / "source_manifest.json").read_text()).items():
        assert sha(out / name) == expected, name
    for name, expected in p["engine_hashes"].items():
        assert sha(Path(p["advisor"]["binary"]).parent / name) == expected
    if "src.core.engine" in sys.modules:
        raise RuntimeError("Start each game in a fresh process")
    return p


def get_hint(out, history, options):
    """Current plugin runtime in isolated process, independent of original A src."""
    request_path = out / "hints_input" / (str(os.getpid()) + "_" + str(time.time_ns()) + ".json")
    write_new(request_path, {"moves": history, "options": options})
    result = subprocess.run([sys.executable, "-m", "benchmarks.tool_planning.eight_games", "hint",
        "--out", str(out), "--input", str(request_path)], cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Isolated plugin retrieval failed")
    hint = json.loads(result.stdout)
    write_new(request_path.with_name(request_path.stem + "_result.json"), hint)
    return hint


def hint_worker(out, path):
    from src.common.board_utils import FastBoard
    from src.core.perception import build_board_context
    from src.skills.loader import SkillLibrary
    from src.skills.router import SkillRouter
    from src.memory.episodes import CombinedMemoryStore, LocalSummaryStore, WholeGameMemoryStore
    request = json.loads(path.read_text())
    board = FastBoard.from_move_labels(request["moves"])
    ctx = build_board_context(board, allowed_options=request["options"])
    skill = SkillRouter(SkillLibrary(str(out / "skill_frozen")), mode="dynamic", max_skills=2).route(ctx, objective=OBJECTIVE)
    memory = CombinedMemoryStore(LocalSummaryStore(out / "empty_cases.json", out / "local_frozen.json"),
                                 WholeGameMemoryStore(out / "whole_frozen.json"))
    hint = memory.retrieve_verified(ctx)
    print(json.dumps({"skill": skill.to_dict(), "memory": hint.to_dict(), "memory_diagnostics": memory.last_diagnostics}, ensure_ascii=False))


def game(out, arm, scenario_id):
    protocol = setup(out)
    sys.path.insert(0, str(out / "a_snapshot"))
    from src.common.board_utils import FastBoard, xy, label, candidates
    from src.core.tools import _top_tactical_moves, scan_threats
    from benchmarks.tool_planning.hard50_run import build_initial, build_review, Advisor
    from benchmarks.tool_planning.compare_a_mcp import SharedTransport, digest
    from benchmarks.memory.audit_questions import gaps, pos, label as cell_label
    scenario = next(s for s in json.loads((out / "schedule.json").read_text()) if s["scenario_id"] == scenario_id)
    folder = out / "games" / (scenario_id + "_" + arm)
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "game.json").exists():
        return
    transport = SharedTransport(out, max_tokens=protocol["max_tokens"])
    original_request = transport.request

    def limited_request(system, user, schema, request_id):
        slot = None
        slots = out / "network_slots"
        slots.mkdir(exist_ok=True)
        while slot is None:
            for i in range(protocol["network_connection_slots"]):
                f = (slots / str(i)).open("a")
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    slot = f
                    break
                except BlockingIOError:
                    f.close()
            if slot is None:
                time.sleep(.1)
        try:
            return original_request(system, user, schema, request_id)
        finally:
            fcntl.flock(slot, fcntl.LOCK_UN)
            slot.close()
    transport.request = limited_request
    original_call = transport.call

    def locked_call(system, user, schema, request_id):
        proposal_key = digest([system, user, schema])
        lockdir = out / "proposal_locks"
        lockdir.mkdir(exist_ok=True)
        with (lockdir / proposal_key).open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            return original_call(system, user, schema, request_id)
    transport.call = locked_call
    advisor = Advisor(out, protocol)
    original_analyze = advisor.analyze

    def locked_advice(moves, initial, options):
        key = digest({"moves": moves, "candidates": initial, "options": options})
        locks = out / "advisor_locks"
        locks.mkdir(exist_ok=True)
        with (locks / key).open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            return original_analyze(moves, initial, options)
    advisor.analyze = locked_advice
    board = FastBoard.from_move_labels(scenario["opening"]["moves"])
    turns = []
    for path in sorted((folder / "turns").glob("*.json")):
        turn = json.loads(path.read_text())
        assert turn["prefix"] == [label(p) for p in board.moves]
        board.play_stone(xy(turn["move"]))
        turns.append(turn)
    cfg = config(arm)
    judge = Rapfi(protocol["advisor"]["binary"], protocol["advisor"]["config"])
    try:
        while not board.is_ended():
            history = [label(p) for p in board.moves]
            options = candidates(board, radius=1)
            ply = len(history) + 1
            turn = {"ply": ply, "prefix": history, "side": board.now_playing, "allowed_options": options}
            if board.now_playing == scenario["agent_side"]:
                q = {"moves": history, "allowed_options": options}
                system, user, schema = build_initial(q, cfg["a"])
                proposal_id = scenario_id + "_" + arm + "_p" + str(ply) + "_proposal"
                initial, shared = transport.call(system, user, schema, proposal_id)
                proposal = initial["parsed"]
                proposed = proposal.get("candidates")
                def valid_proposal(proposed):
                    return isinstance(proposed, list) and 1 <= len(proposed) <= 3 and all(isinstance(m, str) for m in proposed) and len(set(proposed)) == len(proposed) and set(proposed) <= set(options)
                corrections = []
                if not valid_proposal(proposed):
                    corrections.append(initial["request_id"])
                    correction_user = user + "\nYour previous proposal violated the coordinate contract: " + json.dumps(proposal, ensure_ascii=False) + "\nReturn only distinct moves from the allowed options above. This is your single format-correction attempt."
                    initial, shared = transport.call(system, correction_user, schema, proposal_id + "_correction")
                    proposal = initial["parsed"]
                    proposed = proposal.get("candidates")
                if not valid_proposal(proposed):
                    raise RuntimeError("Invalid model proposal")
                packet, mcp = advisor.analyze(history, proposed, options) if cfg["tool"] else (None, None)
                review, final_schema, pool, local = build_review(q, cfg["a"], proposal, packet)
                evidence = get_hint(out, history, options) if cfg["skill"] or cfg["memory"] else None
                if cfg["skill"]:
                    review += "\nRetrieved tactical Skill cards (guidance, not a forced move):\n" + evidence["skill"]["prompt_text"]
                if cfg["memory"]:
                    review += "\nFrozen cross-game Memory (historical evidence, not a current proof):\n" + evidence["memory"]["prompt_text"]
                final = transport.request(system, review, final_schema, scenario_id + "_" + arm + "_p" + str(ply) + "_final")
                move = str(final["parsed"].get("final_move", "")).strip().upper()
                if move not in final_schema["properties"]["final_move"]["enum"]:
                    corrections.append(final["request_id"])
                    correction_review = review + "\nYour previous response violated final_move choices: " + json.dumps(final["parsed"], ensure_ascii=False) + "\nChoose exactly one move from the final_move JSON enum. This is your single format-correction attempt."
                    final = transport.request(system, correction_review, final_schema, scenario_id + "_" + arm + "_p" + str(ply) + "_final_correction")
                    move = str(final["parsed"].get("final_move", "")).strip().upper()
                if move not in final_schema["properties"]["final_move"]["enum"]:
                    raise RuntimeError("Final model move violates schema; no automatic correction")
                turn.update(actor="agent", proposal_call=initial["request_id"], shared_proposal=shared,
                    final_call=final["request_id"], review_candidates=pool, local_simulation=local,
                    skill_ids=evidence["skill"]["selected_ids"] if cfg["skill"] else [],
                    memory_hits=evidence["memory"]["matched_case_ids"] if cfg["memory"] else [],
                    mcp_record=mcp, format_correction_source_calls=corrections, rationale=final["parsed"].get("rationale", ""))
            else:
                # Exact one-ply wins are legitimate zero-node terminal facts;
                # other moves must come from an effective depth1 engine search.
                black, white = frozenset(map(pos, history[::2])), frozenset(map(pos, history[1::2]))
                own, opp = (black, white) if len(history) % 2 == 0 else (white, black)
                wins = sorted(cell_label(p) for p in gaps(own, opp, 1) if cell_label(p) in options)
                blocks = sorted(cell_label(p) for p in gaps(opp, own, 1) if cell_label(p) in options)
                if wins:
                    move = wins[0]
                    ref = {"status": "immediate_win_verified_locally", "move": move}
                elif blocks:
                    move = blocks[0]
                    ref = {"status": "immediate_threat_response_verified_locally", "move": move,
                           "all_opponent_win_points": blocks,
                           "forced_loss_in_one_next_turn": len(blocks) > 1}
                else:
                    ref = judge.analyze(history, nodes=0, multipv=32, max_depth=1, start_depth=1)
                    eligible = [line for line in ref["lines"] if line.get("bestline") and line["bestline"][0] in options]
                    if not eligible:
                        raise RuntimeError("Opponent found no course-legal root alternative")
                    line = max(eligible, key=lambda item: item["eval"])
                    if line.get("depth", 0) <= 0 or line.get("totalnodes", 0) <= 0:
                        raise RuntimeError("Opponent did not complete an effective search")
                    move = line["bestline"][0]
                    ref["selected_course_move"] = move
                    ref["policy"] = "highest scored caller-legal root line among up to32 depth1 alternatives"
                turn.update(actor="opponent", reference=ref)
            assert move in options and board.is_legal(xy(move))
            board.play_stone(xy(move))
            turn["move"] = move
            write_new(folder / "turns" / f"{ply:03d}.json", turn)
            turns.append(turn)
            temp = folder / ".status.tmp"
            temp.write_text(json.dumps({"stage": "running", "plies": len(board.moves), "latest": move}))
            temp.replace(folder / "status.json")
        outcome = "win" if board.winner == scenario["agent_side"] else "loss" if board.winner else "draw"
        write_new(folder / "game.json", {"status": "complete", "arm": arm, "scenario": scenario,
            "moves": [label(p) for p in board.moves], "winner": board.winner, "outcome": outcome,
            "agent_turns": sum(t["actor"] == "agent" for t in turns), "total_plies": len(board.moves)})
        print(json.dumps({"scenario": scenario_id, "arm": arm, "outcome": outcome}), flush=True)
    except Exception as exc:
        write_new(folder / "errors" / (str(time.time_ns()) + ".json"), {"error_type": type(exc).__name__, "error": str(exc)[:150], "plies": len(board.moves)})
        print(json.dumps({"scenario": scenario_id, "arm": arm, "incomplete": type(exc).__name__}), flush=True)


def run(out):
    protocol = json.loads((out / "protocol.json").read_text())
    schedule = json.loads((out / "schedule.json").read_text())
    tasks = []
    for i, scenario in enumerate(schedule):
        arms = ARMS[i % 8:] + ARMS[:i % 8]
        for arm in arms:
            if not (out / "games" / (scenario["scenario_id"] + "_" + arm) / "game.json").exists():
                tasks.append((scenario["scenario_id"], arm))
    def launch(task):
        scenario, arm = task
        log = out / "worker_logs" / (scenario + "_" + arm + ".log")
        log.parent.mkdir(exist_ok=True)
        with log.open("a") as stream:
            proc = subprocess.run([sys.executable, "-u", "-m", "benchmarks.tool_planning.eight_games", "game",
                "--out", str(out), "--arm", arm, "--scenario", scenario], cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
        return {"scenario": scenario, "arm": arm, "exit_code": proc.returncode}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for n, future in enumerate(as_completed([pool.submit(launch, t) for t in tasks]), 1):
            result = future.result()
            print(json.dumps({"attempted": n, "total": len(tasks), **result}), flush=True)
    summaries = {}
    for arm in ARMS:
        complete = [json.loads(p.read_text()) for p in (out / "games").glob("*_" + arm + "/game.json")]
        # Match the explicit arm field: suffix patterns otherwise overlap a/no_a.
        complete = [g for g in complete if g["arm"] == arm]
        counts = Counter(g["outcome"] for g in complete)
        summaries[arm] = {**dict(counts), "completed": len(complete), "scheduled": 30, "incomplete": 30 - len(complete)}
    write_new(out / "summary.json", summaries)
    print(json.dumps(summaries), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("prepare", "run", "game", "hint"))
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--assets", type=Path)
    p.add_argument("--arm", choices=ARMS)
    p.add_argument("--scenario")
    p.add_argument("--input", type=Path)
    a = p.parse_args()
    out = a.out.resolve()
    if a.mode == "prepare":
        prepare(out, a.assets.resolve())
    elif a.mode == "run":
        run(out)
    elif a.mode == "hint":
        hint_worker(out, a.input)
    else:
        game(out, a.arm, a.scenario)
