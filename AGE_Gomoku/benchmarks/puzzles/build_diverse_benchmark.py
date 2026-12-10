"""Build a diverse Skill suite from the original public game archives."""
from __future__ import annotations

import json
from collections import Counter

from benchmarks.puzzles.build_match_benchmark import ROOT, SOURCE, canonical_position, source_positions
from benchmarks.puzzles.build_skill_benchmark import LEVEL, encode, selection_key
from benchmarks.puzzles.puzzle_runner import (
    board_candidates, classify_move_fork, coord_to_xy, find_fork_points,
    replay_board,
)
from src.core.forcing import forcing_lines, point
from src.core.perception import build_board_context
from src.skills.router import SkillRouter

OBJECTIVES = {
    "urgent_defense": "Prevent the opponent's short forced win by consecutive fours.",
    "diagonal_pressure": "Create exactly one open three on a diagonal and prevent any opponent consecutive-four win within five plies.",
    "double_three": "Create two open threes in different directions and prevent any opponent consecutive-four win within five plies.",
    "tempo_counterplay": "Stop every opponent fork threat, create your own open three, and prevent any opponent consecutive-four win within five plies.",
}
QUOTAS = {"urgent_defense": 8, "diagonal_pressure": 12, "double_three": 12, "tempo_counterplay": 12}
DIAGONALS = ((1, 1), (1, -1))


def fork_info(matrix, move, side):
    return classify_move_fork(matrix, *coord_to_xy(move), side)


def single_diagonal_three(pattern):
    return len(pattern["open_three_dirs"]) == 1 and pattern["open_three_dirs"][0] in DIAGONALS


def answers(matrix, options, side, own, opponent, category, opponent_forks=()):
    """Enumerate rubric-matching responses using the independent matrix analyzer."""
    good = []
    for move in options:
        own_pattern = fork_info(matrix, move, side)
        if category == "double_three" and not own_pattern["is_3_3_fork"]:
            continue
        if category == "diagonal_pressure" and not single_diagonal_three(own_pattern):
            continue
        if category == "tempo_counterplay" and not own_pattern["open_three_dirs"]:
            continue
        if forcing_lines(opponent, own | point(move), 2):
            continue
        x, y = coord_to_xy(move)
        matrix[x][y] = side
        try:
            if category == "tempo_counterplay" and any(
                m != move and fork_info(matrix, m, -side)["is_any_fork"] for m in opponent_forks
            ):
                continue
            good.append(move)
        finally:
            matrix[x][y] = 0
    return sorted(good)


def new_candidates(ignore_games):
    for moves, labels, source, ply, own, opponent, played in source_positions():
        if source["game_id"] in ignore_games:
            continue
        prefix, recorded = labels[:ply], labels[ply]
        board = replay_board(prefix)
        options, side = board_candidates(board), board.now_playing
        if recorded not in options:
            continue
        matrix = board.get_state()
        own_pattern = fork_info(matrix, recorded, side)
        if not own_pattern["open_three_dirs"]:
            continue
        if forcing_lines(own, opponent, 3) or forcing_lines(opponent, own, 3):
            continue
        opponent_forks = ()
        if own_pattern["is_3_3_fork"]:
            category = "double_three"
        elif own_pattern["open_three_dirs"] and (opponent_forks := find_fork_points(matrix, -side)):
            category = "tempo_counterplay"
        elif single_diagonal_three(own_pattern):
            category = "diagonal_pressure"
        else:
            continue
        if not answers(matrix, [recorded], side, own, opponent, category, opponent_forks):
            continue
        best = answers(matrix, options, side, own, opponent, category, opponent_forks)
        if not 1 <= len(best) <= 5:
            continue
        ctx = build_board_context(board, allowed_options=options, radius=2)
        if not ctx.focus_candidates:
            continue
        rank = next((i for i, move in enumerate(ctx.focus_candidates, 1) if move in best), None)
        yield {
            "category": category,
            "difficulty": "easy" if rank == 1 else "medium" if rank is not None else "hard",
            "heuristic_first": ctx.focus_candidates[0],
            "first_answer_focus_rank": rank,
            "moves": prefix,
            "side_to_move": side,
            "best_moves": best,
            "acceptable_moves": [],
            "description": OBJECTIVES[category],
            "objective": OBJECTIVES[category],
            "explanation": "Enumerated every legal model candidate under the listed tactical objective.",
            "source": {**source, "played_ply": ply + 1, "played_move": recorded},
        }, canonical_position(moves[:ply])


def matrix_key(moves):
    sgf = [("BW"[idx % 2], move[0].lower(), chr(96 + int(move[1:]))) for idx, move in enumerate(moves)]
    return canonical_position(sgf)


def challenging_defenses(ignore_games, excluded_positions):
    """Find verified defense cases that also foil the simple first-move baseline."""
    router = SkillRouter(mode="dynamic")
    for moves, labels, source, ply, own, opponent, played in source_positions():
        if source["game_id"] in ignore_games:
            continue
        threat = forcing_lines(opponent, own, 3)
        if not threat or forcing_lines(own, opponent, 3):
            continue
        plies = min(map(len, threat.values()))
        budget = (plies - 1) // 2
        if forcing_lines(opponent, own | played, budget):
            continue
        prefix = labels[:ply]
        board = replay_board(prefix)
        options = board_candidates(board)
        ctx = build_board_context(board, allowed_options=options, radius=2)
        if labels[ply] not in options or not ctx.focus_candidates:
            continue
        first = ctx.focus_candidates[0]
        if not forcing_lines(opponent, own | point(first), budget):
            continue
        if "urgent_defense" not in router.route(ctx).selected_ids:
            continue
        safe, counterexamples = [], {}
        for move in options:
            replies = forcing_lines(opponent, own | point(move), budget)
            if replies:
                counterexamples[move] = min(encode(replies).values(), key=lambda line: (len(line), line))
            else:
                safe.append(move)
                if len(safe) > 5:
                    break
        if not 1 <= len(safe) <= 5:
            continue
        position = canonical_position(moves[:ply])
        if position in excluded_positions:
            continue
        case = {
            "category": "urgent_defense",
            "difficulty": LEVEL[plies],
            "proof_plies": plies,
            "moves": prefix,
            "side_to_move": board.now_playing,
            "best_moves": sorted(safe),
            "acceptable_moves": [],
            "description": OBJECTIVES["urgent_defense"],
            "objective": f"Prevent all opponent forced wins by consecutive fours within {plies} plies.",
            "explanation": "Enumerated all legal model candidates; the recorded reply refutes each rejected move.",
            "heuristic_first": first,
            "first_answer_focus_rank": next((i for i, m in enumerate(ctx.focus_candidates, 1) if m in safe), None),
            "urgent_defense_loaded": True,
            "opponent_proofs_before_move": encode(threat),
            "counterexamples": counterexamples,
            "source": {**source, "played_ply": ply + 1, "played_move": labels[ply]},
        }
        yield case, position


def build():
    previous = json.loads((ROOT / "puzzles_v3.json").read_text(encoding="utf-8"))["puzzles"]
    regressions = [dict(case, split="regression", puzzle_id=case["puzzle_id"].replace("gp3_", "gp4_reg_"))
                   for case in previous if case.get("regression_group")]
    pool = []
    games_by_category = {category: set() for category in QUOTAS if category != "urgent_defense"}
    challenge_games = {category: set() for category in games_by_category}
    for case, position in new_candidates({case["source"]["game_id"] for case in previous}):
        pool.append((case, position))
        category, game = case["category"], case["source"]["game_id"]
        games_by_category[category].add(game)
        if case["first_answer_focus_rank"] != 1:
            challenge_games[category].add(game)
        if all(len(games_by_category[key]) >= 18 and len(challenge_games[key]) >= 8 for key in games_by_category):
            break
    router = SkillRouter(mode="dynamic")
    for case in previous:
        if case["category"] != "urgent_defense":
            continue
        board = replay_board(case["moves"])
        ctx = build_board_context(board, allowed_options=board_candidates(board), radius=2)
        if "urgent_defense" not in router.route(ctx).selected_ids:
            continue
        rank = next((i for i, move in enumerate(ctx.focus_candidates, 1) if move in case["best_moves"]), None)
        chosen = dict(case, objective=f"Prevent all opponent forced wins by consecutive fours within {case['proof_plies']} plies.",
                      heuristic_first=ctx.focus_candidates[0],
                      first_answer_focus_rank=rank)
        pool.append((chosen, matrix_key(case["moves"])))
    used_games = {case["source"]["game_id"] for case in regressions}
    used_positions = {matrix_key(case["moves"]) for case in regressions}
    result = list(regressions)
    for category, quota in QUOTAS.items():
        selected = []
        pool.sort(key=lambda entry: (entry[0]["first_answer_focus_rank"] == 1, selection_key(entry[0])))
        available_levels = Counter(x["difficulty"] for x, _ in pool if x["category"] == category)
        for preferred in ("easy", "medium", "hard", None):
            count = 0
            level_limit = quota // 4 if preferred else quota - len(selected)
            for case, position in pool:
                game = case["source"]["game_id"]
                if len(selected) == quota or count == level_limit:
                    break
                if case["category"] != category or preferred and case["difficulty"] != preferred:
                    continue
                if game in used_games or position in used_positions:
                    continue
                selected.append(case)
                used_games.add(game)
                used_positions.add(position)
                count += 1
        if len(selected) != quota:
            raise ValueError(f"{category}: {len(selected)}/{quota}; candidates by level {available_levels}")
        selected.sort(key=selection_key)
        for i, case in enumerate(selected, 1):
            case.update(puzzle_id=f"gp4_{category}_{i:02d}", split="dev" if i <= 4 else "holdout")
        result.extend(selected)
    strengthen_defense(result)
    return {"version": "4.0", "benchmark_id": "gomoku-party-skill-v4",
            "source_url": f"{SOURCE}/database/", "source_license": "CC0-1.0", "puzzles": result}


def strengthen_defense(cases):
    """Add real cases until at least two urgent defenses foil top-1 ranking."""
    defenses = [case for case in cases if case["category"] == "urgent_defense"]
    needs = 2 - sum(case["heuristic_first"] not in case["best_moves"] for case in defenses)
    if needs <= 0:
        return
    games = {case["source"]["game_id"] for case in cases}
    positions = {matrix_key(case["moves"]) for case in cases}
    replaceable = [case for case in defenses if case["heuristic_first"] in case["best_moves"]]
    for extra, position in challenging_defenses(games, positions):
        slot = next((case for case in replaceable if case["difficulty"] == extra["difficulty"]), replaceable[0])
        replaceable.remove(slot)
        cases[cases.index(slot)] = dict(extra, puzzle_id=slot["puzzle_id"], split=slot["split"])
        games.add(extra["source"]["game_id"])
        positions.add(position)
        needs -= 1
        if needs == 0:
            return
    raise ValueError("The public archives did not yield two challenging urgent-defense cases.")


if __name__ == "__main__":
    target = ROOT / "puzzles_v4.json"
    suite = build()
    target.write_text(json.dumps(suite, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(suite['puzzles'])} cases to {target}")
