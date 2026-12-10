"""Select disjoint real-game attack and defense cases for Skill evaluation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from benchmarks.puzzles.build_match_benchmark import (
    ROOT, SOURCE, canonical_position, source_positions,
)
from benchmarks.puzzles.puzzle_runner import board_candidates, replay_board
from src.core.forcing import BOARD, forcing_lines, label, line_gaps, point, points
from src.core.perception import build_board_context
from src.skills.loader import SkillLibrary
from src.skills.router import SkillRouter

LEVEL = {3: "easy", 5: "medium", 7: "hard"}
FAMILIES = ("competing_rush_four", "counterattack_under_threat", "edge_forcing_chain")
BASELINE = ROOT / "puzzles_v2.json"


def encode(lines):
    return {label(move): [label(step) for step in line] for move, line in sorted(lines.items())}


def selection_key(case):
    source = case["source"]
    return hashlib.sha256(f"{source['game_id']}:{source['played_ply']}".encode()).hexdigest()


def collect():
    previous = json.loads(BASELINE.read_text(encoding="utf-8"))["puzzles"]
    old_games = {case["source"]["game_id"] for case in previous}
    router = SkillRouter(SkillLibrary(), mode="dynamic")
    for moves, labels, source, ply, own, opponent, played in source_positions():
        if source["game_id"] in old_games:
            continue
        own_lines = forcing_lines(own, opponent, 3)
        opp_lines = forcing_lines(opponent, own, 3)
        if own_lines and played not in own_lines or not own_lines and not opp_lines:
            continue
        prefix = labels[:ply]
        board = replay_board(prefix)
        options = set(board_candidates(board))
        legal = {point(move) for move in options}
        proofs = encode({move: line for move, line in own_lines.items() if move in legal})
        adversary_proofs = encode(opp_lines)
        case = {
            "moves": prefix,
            "side_to_move": board.now_playing,
            "source": {**source, "played_ply": ply + 1, "played_move": labels[ply]},
            "urgent_defense_loaded": "urgent_defense" in router.route(
                build_board_context(board, allowed_options=sorted(options), radius=2)
            ).selected_ids,
            "opponent_proofs_before_move": adversary_proofs,
        }
        if own_lines:
            shortest = min(map(len, own_lines.values()))
            if len(own_lines[played]) != shortest or any(
                move not in legal for move, line in own_lines.items() if len(line) == shortest
            ):
                continue
            empty = BOARD ^ (own | opponent)
            decoys = [move for move in points(line_gaps(own, empty, 2))
                      if move in legal and move not in own_lines]
            families = []
            if shortest == 7 and decoys:
                families.append("competing_rush_four")
            if shortest == 7 and opp_lines and case["urgent_defense_loaded"]:
                families.append("counterattack_under_threat")
            if shortest == 7 and decoys and any(
                (step.bit_length() - 1) % 16 in (0, 1, 13, 14)
                or (step.bit_length() - 1) // 16 in (0, 1, 13, 14)
                for step in own_lines[played]
            ):
                families.append("edge_forcing_chain")
            case.update(
                category="forcing_four",
                best_moves=sorted(move for move, line in proofs.items() if len(line) == shortest),
                acceptable_moves=sorted(move for move, line in proofs.items() if len(line) > shortest),
                proofs=proofs,
                regression_families=families,
                description="找出最短连续四威胁的第一手。",
                explanation="以连续四威胁的最短完整证明作为严格答案。",
            )
        else:
            if not case["urgent_defense_loaded"]:
                continue
            shortest = min(map(len, opp_lines.values()))
            budget = (shortest - 1) // 2
            if forcing_lines(opponent, own | played, budget):
                continue
            safe_moves, rejected = [], {}
            for move in sorted(legal):
                threats = forcing_lines(opponent, own | move, budget)
                if not threats:
                    safe_moves.append(label(move))
                    if len(safe_moves) > 5:
                        break
                else:
                    rejected[label(move)] = [label(step) for step in min(threats.values(), key=lambda l: (len(l), l))]
            if not 1 <= len(safe_moves) <= 5 or not rejected:
                continue
            case.update(
                category="urgent_defense",
                best_moves=sorted(safe_moves),
                acceptable_moves=[],
                counterexamples=rejected,
                description=f"阻止对方在 {shortest} 手内用连续四威胁取胜。",
                explanation="答案为逐一枚举模型合法候选后，能解除限定手数内全部已验证连续四胜法的落点。",
            )
        case.update(difficulty=LEVEL[shortest], proof_plies=shortest)
        yield case, canonical_position(moves[:ply])


def build():
    pool = sorted(collect(), key=lambda item: selection_key(item[0]))
    picked, used_games, used_positions = [], set(), set()

    def take(count, predicate, required=True):
        matches = []
        for case, position in pool:
            game = case["source"]["game_id"]
            if game in used_games or position in used_positions or not predicate(case):
                continue
            picked.append(case)
            matches.append(case)
            used_games.add(game)
            used_positions.add(position)
            if len(matches) == count:
                break
        if required and len(matches) != count:
            raise ValueError(f"Insufficient diverse source positions: {len(matches)}/{count}")
        return matches

    for family in ("counterattack_under_threat", "edge_forcing_chain", "competing_rush_four"):
        for case in take(2, lambda x: family in x.get("regression_families", [])):
            case["regression_group"] = family

    quotas = {
        "urgent_defense": {"easy": 10, "medium": 9, "hard": 7},
        "forcing_four": {"easy": 8, "medium": 7, "hard": 9},
    }
    for category, levels in quotas.items():
        for difficulty, quota in levels.items():
            matches = [x for x in picked if (x["category"], x["difficulty"]) == (category, difficulty)]
            remaining = quota - len(matches)
            for side in (1, -1):
                already = sum(x["side_to_move"] == side for x in matches)
                target = max(0, quota // 2 - already)
                if target:
                    rows = take(min(target, remaining), lambda x: x["category"] == category
                                and x["difficulty"] == difficulty and x["side_to_move"] == side, required=False)
                    remaining -= len(rows)
                if remaining == 0:
                    break
            if remaining:
                take(remaining, lambda x: x["category"] == category and x["difficulty"] == difficulty)

    for category, levels in quotas.items():
        for difficulty in levels:
            block = [x for x in picked if (x["category"], x["difficulty"]) == (category, difficulty)]
            block.sort(key=lambda x: (not x.get("regression_group"), selection_key(x)))
            for index, case in enumerate(block, 1):
                case["puzzle_id"] = f"gp3_{'def' if category == 'urgent_defense' else 'atk'}_{difficulty}_{index:02d}"
                case["split"] = "dev" if case.get("regression_group") or index <= 2 else "holdout"

    return {
        "version": "3.0",
        "benchmark_id": "gomoku-party-freestyle-v3",
        "source_url": f"{SOURCE}/database/",
        "source_license": "CC0-1.0",
        "puzzles": sorted(picked, key=lambda case: case["puzzle_id"]),
    }


if __name__ == "__main__":
    target = Path(ROOT) / "puzzles_v3.json"
    suite = build()
    target.write_text(json.dumps(suite, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(suite['puzzles'])} cases to {target}")
