"""Model-blind selection of 50 difficult real Gomocup positions, no task labels."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path

from benchmarks.memory.gomocup_external import ROOT, OUT as PRIOR, Rapfi, canon, sha, source_games, write_new
from benchmarks.memory.audit_questions import gaps, pos, vcf
from src.common.board_utils import FastBoard, xy, candidates
from src.core.perception import build_board_context

SEED = "gomocup-hard-eight-arms-20261213-v1"
OBJECTIVE = "Choose the strongest legal move for winning this freestyle Gomoku game. Compare attack and defense; no prescribed tactical shape is required."


def rank(text):
    return hashlib.sha256((SEED + ":" + text).encode()).hexdigest()


def exclusions():
    protected, members = set(), set()
    files = list((ROOT / "benchmarks/puzzles").glob("puzzles*.json"))
    files += [PRIOR / "questions.json"]
    for path in files:
        data = json.loads(path.read_text())
        for q in data.get("puzzles", data.get("questions", [])):
            protected.add(canon(q["moves"]))
            member = q.get("source", {}).get("archive_member")
            if member:
                members.add(member)
    for path in (ROOT / "reports/memory_iteration_20261210/training_games.json",
                 ROOT / "reports/memory_iteration_20261210/experience_scaling/games_100/training_games.json"):
        for game in json.loads(path.read_text())["records"]:
            for ply in range(1, len(game["moves"]) + 1):
                protected.add(canon(game["moves"][:ply]))
    # Also exclude every training stage in the current, training-only memories.
    whole = json.loads((ROOT / "reports/memory_calibrated_four_way_20261212/whole_frozen.json").read_text())
    return protected, members, len(whole["episodes"])


def main(out, reuse_screening=None):
    out.mkdir(parents=True, exist_ok=True)
    policy = {"seed": SEED, "source": "official Gomocup 2026 Freestyle15 PSQ archive",
        "archive_url": "https://gomocup.org/static/tournaments/2026/results/gomocup2026results.zip",
        "archive_sha256": sha(PRIOR / "sources/gomocup2026results.zip"),
        "positions": 50, "selection_before_any_model_calls": True,
        "filters": "18..54 stones; legal nonterminal full source game; no either-side one-ply win or own VCF<=7; no prior test game or training-prefix D4 overlap; one position per game; at most five per official opening",
        "revision_before_model_calls": "v1 cap2 per12openings made50impossible; revised to cap5, reusing only engine screens; all original attempts retained",
        "screen": {"nodes": 100000, "multipv": 3, "depth": 10, "start_depth": 1,
                   "min_completed_common_depth": 6, "abs_top_score_max": 1800},
        "hard_proxy": "screen top1 must not be first A heuristic focus; 25 narrow-choice gap>=150 and 25 contested 30<=gap<150",
        "difficulty_limit": "engine/heuristic disagreement proxy, not calibrated human or LLM difficulty",
        "allowed_options": "course radius1; no silent course-domain changes",
        "scoring": "post-hoc stronger continuation search, regret<=100; sensitivity 50/200; not prescribed shapes or a fixed standard move list"}
    path = out / "selection_policy.json"
    if not path.exists():
        write_new(path, policy)
    else:
        assert json.loads(path.read_text()) == policy
    if (out / "questions.json").exists():
        raise RuntimeError("Question set already frozen")
    protected, old_members, _ = exclusions()
    games = sorted(source_games(), key=lambda x: rank(x[1]["archive_member"]))
    rejected, seen, openings = Counter(), set(), Counter()
    buckets = {"narrow": [], "contested": []}
    judge = Rapfi()
    screened = 0

    def screen(item):
        moves, source = item
        if source["archive_member"] in old_members:
            return None, "prior_test_game"
        board = FastBoard()
        histories = []
        for m in moves:
            if board.is_ended():
                return None, "postterminal_source"
            board.play_stone(xy(m))
            if 18 <= len(board.moves) <= 54 and not board.is_ended():
                histories.append(moves[:len(board.moves)])
        histories.sort(key=lambda h: rank(source["archive_member"] + ":" + str(len(h))))
        for h in histories:
            key = canon(h)
            if key in protected:
                continue
            black, white = frozenset(map(pos, h[::2])), frozenset(map(pos, h[1::2]))
            own, opp = (black, white) if len(h) % 2 == 0 else (white, black)
            if gaps(own, opp, 1) or gaps(opp, own, 1) or vcf(own, opp, 3):
                continue
            b = FastBoard.from_move_labels(h)
            options = candidates(b, radius=1)
            context = build_board_context(b, allowed_options=options)
            cid = rank(source["archive_member"] + ":" + str(len(h)))[:20]
            cache = out / "screening" / (cid + ".json")
            if not cache.exists() and reuse_screening is not None and (reuse_screening / cache.name).exists():
                record = json.loads((reuse_screening / cache.name).read_text())
                assert record["moves"] == h and record["source"] == source
                write_new(cache, record)
            if cache.exists():
                record = json.loads(cache.read_text())
            else:
                try:
                    ref = judge.analyze(h, nodes=100000, multipv=3, max_depth=10, start_depth=1)
                    record = {"moves": h, "source": source, "reference": ref,
                              "heuristic_focus": context.focus_candidates}
                except Exception as exc:
                    record = {"moves": h, "source": source, "error_type": type(exc).__name__}
                write_new(cache, record)
            if "error_type" in record:
                return None, "screen_error_" + record["error_type"]
            ref = record["reference"]
            if len(ref["lines"]) != 3 or (ref.get("complete_multipv_depth") or 0) < 6:
                return None, "shallow"
            if any(x.get("totalnodes", 0) <= 0 for x in ref["lines"]):
                return None, "zero_nodes"
            score = ref["lines"][0]["eval"]
            gap = score - max(x["eval"] for x in ref["lines"][1:])
            if abs(score) > 1800 or gap < 30:
                return None, "decided_or_tied"
            if ref["best_move"] not in options:
                return None, "best_outside_course_domain"
            if ref["best_move"] == context.focus_candidates[0]:
                return None, "heuristic_first_agrees"
            return {**record, "selection_id": cid, "stratum": "narrow" if gap >= 150 else "contested",
                    "screen_gap": gap, "objective": OBJECTIVE, "allowed_options": options}, None
        return None, "trivial_or_protected"

    # Ordered batches make selection reproducible despite parallel engine calls.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for start in range(0, len(games), 12):
            for record, reason in pool.map(screen, games[start:start + 12]):
                screened += 1
                if reason:
                    rejected[reason] += 1
                    continue
                key, opening = canon(record["moves"]), record["source"]["opening_id"]
                bucket = buckets[record["stratum"]]
                if key in seen or openings[opening] >= 5 or len(bucket) >= 25:
                    rejected["duplicate_opening_cap_or_full_stratum"] += 1
                    continue
                seen.add(key)
                openings[opening] += 1
                bucket.append(record)
                print(json.dumps({"selected": sum(len(x) for x in buckets.values()), "screened": screened,
                    "strata": {k: len(v) for k, v in buckets.items()}, "ply": len(record["moves"]),
                    "gap": record["screen_gap"]}), flush=True)
            if all(len(x) == 25 for x in buckets.values()):
                break
            if screened >= 1800:
                raise RuntimeError("Screen budget exhausted; preserve all attempts and report before changing policy")
    assert all(len(x) == 25 for x in buckets.values())
    questions = []
    for i in range(25):
        for group in buckets:
            q = buckets[group][i]
            q["puzzle_id"] = f"gc26_hard_{len(questions) + 1:02d}"
            questions.append(q)
    write_new(out / "questions.json", {"policy": policy, "questions": questions,
        "screened": screened, "rejections": dict(rejected), "opening_counts": dict(openings)})
    print(json.dumps({"frozen": 50, "sha256": sha(out / "questions.json"), "screened": screened}), flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reuse-screening", type=Path)
    args = parser.parse_args()
    main(args.out.resolve(), args.reuse_screening.resolve() if args.reuse_screening else None)
